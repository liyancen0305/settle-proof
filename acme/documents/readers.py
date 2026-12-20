"""Bounded readers. Positions always refer to the unnormalized source."""

import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Literal

from acme.domain.records import Box, Cell, Pointer, Record, Text

MIB = 1024**2
FILE_LIMIT = 10 * MIB
PAGE_LIMIT = 30
TYPES = {
    "txt": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
    "pdf": "application/pdf",
}


class Observation(Record):
    raw: str
    locator: Text | Cell | Pointer | Box
    field: str = ""
    status: Literal["UNTRUSTED"] = "UNTRUSTED"
    words: tuple[Box, ...] = ()
    word_text: tuple[str, ...] = ()
    crop: tuple[float, float, float, float] | None = None


class ParsedDocument(Record):
    format: str
    raw_text: str
    source_map: tuple[Observation, ...]
    status: str = "READABLE"
    conflicts: tuple[int, ...] = ()

    def resolve(self, locator):
        if isinstance(locator, Text) and self.format == "txt":
            for obs in self.source_map:
                if obs.locator.line == locator.line and locator.end <= len(obs.raw):
                    return obs.raw[locator.start : locator.end]
        else:
            for obs in self.source_map:
                if obs.locator == locator:
                    return obs.raw
        raise ValueError("unknown source")


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def reject(*_):
    raise ValueError("invalid document")


def leaves(value, path="", depth=0):
    if depth > 32:
        reject()
    if isinstance(value, (list, dict)):
        for k, v in value.items() if isinstance(value, dict) else enumerate(value):
            segment = str(k).replace("~", "~0").replace("/", "~1")
            yield from leaves(v, path + "/" + segment, depth + 1)
    else:
        raw = value if isinstance(value, str) else json.dumps(value)
        raw.encode()
        path.encode()
        yield Observation(raw=raw, field=path, locator=Pointer(kind="JSON", pointer=path))


def cells(text):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    names = next(reader)
    keys = [x.strip().lower() for x in names]
    if len(keys) < 2 or len(keys) > 256 or not all(keys) or len(set(keys)) != len(keys):
        reject()
    for record, row in enumerate(reader, 2):
        if len(row) != len(names):
            reject()
        for col, (name, value) in enumerate(zip(names, row, strict=True), 1):
            field = name
            if col == 2 and keys == ["field", "value"]:
                field = row[0]
            if col > 1 and row[col - 2].strip().endswith(":"):
                field = row[col - 2].strip()[:-1]
            yield Observation(
                raw=value,
                field=field,
                locator=Cell(kind="CSV", record=record, column=col, field=name),
            )


def pdf(data):
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect
    from pdfminer.pdfpage import PDFPage
    from pdfplumber.utils.exceptions import PdfminerException

    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        reject()

    def wait(code):
        return ParsedDocument(format="pdf", raw_text="", source_map=(), status=code)

    observations = []
    status = "READABLE"
    try:
        with pdfplumber.open(io.BytesIO(data)) as doc:
            if doc.doc.encryption:
                return wait("ENCRYPTED")
            count = 0
            for count, obj in enumerate(PDFPage.create_pages(doc.doc), 1):
                if count > PAGE_LIMIT:
                    return wait("PAGE_LIMIT")
                rotation = obj.rotate
                obj.rotate = obj.attrs["Rotate"] = 0
                page = pdfplumber.page.Page(doc, obj, count)
                x, y = page.mediabox[:2]

                def box(word, number=count, left=x, top=y, p=page, angle=rotation):
                    return Box(
                        kind="PDF",
                        page=number,
                        width=p.width,
                        height=p.height,
                        rotation=angle,
                        bounds=(
                            word["x0"] - left,
                            word["top"] - top,
                            word["x1"] - left,
                            word["bottom"] - top,
                        ),
                    )

                crop = page.cropbox
                visible = page.within_bbox(crop)
                lines = visible.extract_text_lines()
                if not lines:
                    status = "NO_TEXT"
                for line in lines:
                    words = pdfplumber.utils.extract_words(line["chars"])
                    observations.append(
                        Observation(
                            raw=line["text"],
                            locator=box(line),
                            words=tuple(box(w) for w in words),
                            word_text=tuple(w["text"] for w in words),
                            crop=(crop[0] - x, crop[1] - y, crop[2] - x, crop[3] - y),
                        )
                    )
                page.close()
            if not count:
                reject()
    except PdfminerException as exc:
        if isinstance(exc.__context__, PDFPasswordIncorrect):
            return wait("ENCRYPTED")
        raise
    except PDFPasswordIncorrect:
        return wait("ENCRYPTED")
    return ParsedDocument(
        format="pdf",
        raw_text="\n".join(o.raw for o in observations),
        source_map=tuple(observations),
        status=status,
    )


def decode(data, fmt):
    if fmt == "pdf":
        return pdf(data)
    text = data.decode("utf-8")
    if not text.strip() or re.search(r"[\x00-\x08\x0b\x0e-\x1f]|%PDF-", text):
        reject()
    if fmt == "json":
        value = json.loads(
            text,
            object_pairs_hook=unique,
            parse_float=str,
            parse_int=str,
            parse_constant=reject,
        )
        if not isinstance(value, (dict, list)):
            reject()
        rows = leaves(value)
    elif (
        text.lstrip()[:24]
        .lower()
        .startswith(("{", "[", "<html", "<!doctype", "<script", "<?xml"))
    ):
        reject()
    elif fmt == "csv":
        rows = cells(text)
    elif fmt == "txt":
        if re.match(r"(?i)^(?:field,value|invoice[ _](?:number|id|no),)", text.lstrip()):
            reject()
        rows = (
            Observation(raw=line, locator=Text(kind="TXT", line=i, start=0, end=len(line)))
            for i, line in enumerate(text.splitlines(), 1)
            if line
        )
    else:
        reject()
    observations = []
    for row in rows:
        if len(observations) >= 25000:
            reject()
        observations.append(row)
    if fmt == "csv" and not observations:
        reject()
    return ParsedDocument(format=fmt, raw_text=text, source_map=tuple(observations))


def parse(data: bytes, fmt: str):
    if len(data) > FILE_LIMIT or not data or fmt not in TYPES:
        raise ValueError("unsupported input")
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "acme.documents.worker", fmt],
            cwd=Path(__file__).resolve().parents[2],
            env={},
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("reader failed") from exc
    return ParsedDocument.model_validate_json(result.stdout)
