import json
from secrets import compare_digest

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException, MultiPartParser

from acme.adapters.storage import opaque
from acme.adapters.uploads import MAX_BYTES, MAX_FILES, Upload
from acme.application.batches import Batch
from acme.application.intake import Classify
from acme.application.matches import Resolve, Side
from acme.application.operations import Read, TaskEvent
from acme.entrypoints.web import Problem, checked, mutation, templates


class Parts(MultiPartParser):
    spool_max_size = 1
    total = 0
    completed = False
    excess = None

    def on_end(self):
        self.completed = True

    def on_headers_finished(self):
        super().on_headers_finished()
        if self._current_files > MAX_FILES:
            self.excess = ("FILE_COUNT", self._current_files)
            raise MultiPartException("File count")

    def on_part_data(self, data, start, end):
        if self._current_part.file:
            self.total += end - start
            if self.total > MAX_BYTES:
                self.excess = ("BATCH_BYTES", self.total)
                raise MultiPartException("Byte count")
        super().on_part_data(data, start, end)


class Payload:
    @staticmethod
    def model_validate(value):
        if not isinstance(value, dict):
            raise Problem(422)
        return value


async def chunks(request, parser):
    size = 0
    async for chunk in request.stream():
        for start in range(0, len(chunk), 65536):
            piece = chunk[start : start + 65536]
            size += len(piece)
            yield piece
            if size - parser.total > 128 * 1024:
                raise MultiPartException("Metadata")


def install(app, service, describe, actors):
    session = app.state.session
    templates.env.globals["new_key"] = opaque

    @app.post("/api/v1/uploads")
    @app.post("/uploads")
    async def upload(request: Request):
        current = session(request)
        plain = request.url.path == "/uploads"
        h = request.headers
        if h.getlist("origin") != [str(request.base_url).rstrip("/")] or any(
            len(h.getlist(k)) > 1 for k in ("x-csrf-token", "idempotency-key", "content-type")
        ):
            raise Problem(403)
        if (
            not h.get("content-type", "").startswith("multipart/form-data")
            or len(h["content-type"]) > 512
        ):
            raise Problem(422)
        parser = Parts(h, request.stream(), max_files=51, max_fields=4, max_part_size=4096)
        parser.stream = chunks(request, parser)
        try:
            try:
                await parser.parse()
                if not parser.completed:
                    raise Problem(422)
            except MultiPartException:
                if not parser.excess:
                    raise Problem(422) from None
            fields = {}
            files = []
            for k, v in parser.items:
                if k == "files" and not isinstance(v, str):
                    files.append(Upload(v.filename, v.file))
                elif (
                    k in ("csrf", "command_id", "email", "parent")
                    and k not in fields
                    and isinstance(v, str)
                ):
                    fields[k] = v
                else:
                    raise Problem(422)
            csrf = fields.get("csrf") if plain else h.get("x-csrf-token")
            key = fields.get("command_id") if plain else h.get("idempotency-key")
            if (
                not csrf
                or not csrf.isascii()
                or not compare_digest(csrf, current.csrf)
                or session(request) != current
            ):
                raise Problem(403)
            if not key:
                raise Problem(400)
            cmd = Batch(
                tuple(files),
                fields.get("email") or None,
                fields.get("parent") or None,
                parser.excess,
            )
            result = checked(
                await run_in_threadpool(service.execute, current.principal, cmd, 0, key)
            )
            if result.get("rejected"):
                if plain:
                    return templates.TemplateResponse(
                        request=request,
                        name="error.html",
                        context=dict(
                            explanation="Batch too large", next_action=result["explanation"]
                        ),
                        status_code=422,
                    )
                return JSONResponse(result, status_code=422)
            return (
                RedirectResponse(result["url"], 303)
                if plain
                else JSONResponse(result, status_code=202)
            )
        finally:
            for file in parser._files_to_close_on_error:
                file.close()

    @app.post("/api/v1/upload-items/{object_id}/classify")
    @app.post("/api/v1/matches/{object_id}/resolve")
    @app.post("/api/v1/tasks/{object_id}/events")
    @app.post("/api/v1/notifications/{object_id}/read")
    async def action(request: Request, object_id: str):
        current = session(request)
        body, key, form = await mutation(request, current, Payload)
        kind = request.url.path.split("/")[-1]
        try:
            if kind == "classify":
                evidence = body.pop("evidence")
                if form:
                    evidence = json.loads(evidence)
                if not isinstance(evidence, list):
                    raise ValueError
                cmd = Classify(item_id=object_id, evidence=tuple(evidence), **body)
                dest = "/upload-items/" + object_id
            elif kind == "resolve":
                sides = body.pop("sides")
                if form:
                    sides = json.loads(sides)
                cmd = Resolve(
                    case_id=object_id,
                    sides=tuple(Side.model_validate(v) for v in sides),
                    **body,
                )
                dest = "/tasks"
            elif kind == "events":
                cmd = TaskEvent(task_id=object_id, **body)
                dest = "/tasks/" + object_id
            else:
                cmd = Read(notice_id=object_id, **body)
                dest = "/notifications"
        except (KeyError, ValueError, TypeError):
            raise Problem(422) from None
        if current != session(request):
            raise Problem(401)
        result = checked(
            service.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        return RedirectResponse(dest, 303) if form else result

    @app.get("/api/v1/batches/{object_id}")
    @app.get("/api/v1/upload-items/{object_id}")
    @app.get("/api/v1/matches/{object_id}")
    @app.get("/api/v1/tasks")
    @app.get("/api/v1/tasks/{object_id}")
    @app.get("/api/v1/notifications")
    @app.get("/batches/{object_id}")
    @app.get("/upload-items/{object_id}")
    @app.get("/matches/{object_id}")
    @app.get("/tasks")
    @app.get("/tasks/{object_id}")
    @app.get("/notifications")
    def page(request: Request, object_id: str | None = None):
        current = session(request)
        section = request.url.path.removeprefix("/api/v1").split("/")[1]
        kind = {"batches": "batch", "upload-items": "upload_item", "matches": "match"}.get(
            section, section
        )
        params = dict(request.query_params)
        if section == "tasks" and "step" in params:
            if params["step"] not in ("AP", "VP") or len(params) != 1:
                raise Problem(422)
            rows = checked(
                service.query(current.principal, "workspace", dict(kind="approvals"))
            )
            selected = [r for r in rows["items"] if r["step"] == params["step"]]
            return dict(items=selected, total=len(selected))
        if len(params) != len(request.query_params.multi_items()) or set(params) - {
            "search",
            "priority",
            "warning",
            "sort",
            "limit",
            "cursor",
            "owner",
            "status",
        }:
            raise Problem(422)
        data = checked(
            service.query(
                current.principal, object_id or "workspace", dict(kind=kind, **params)
            )
        )
        if request.url.path.startswith("/api/"):
            return data
        return templates.TemplateResponse(
            request=request,
            name="operations.html",
            context=dict(
                user=describe(current),
                actors=actors,
                command_id=opaque(),
                kind=kind,
                data=data,
                object_id=object_id,
                filters=params,
                views=[
                    checked(
                        service.query(
                            current.principal,
                            side["invoice_id"],
                            dict(kind="verification", version=side["version"]),
                        )
                    )
                    for side in data["sides"]
                ]
                if kind == "match"
                else [],
            ),
        )
