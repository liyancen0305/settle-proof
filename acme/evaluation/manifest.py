"""Freeze all inputs before the first adapter call."""

import json
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from acme.application.bootstrap import PROJECT
from acme.documents.readers import unique
from acme.evaluation.official import MANIFEST, ORIGINALS
from acme.evaluation.samples import attestations, check_root, verify

ROOT = PROJECT / "data/evaluation"
DEFAULT = ROOT / "manifest.json"
Name = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,40}$")]


def digest(b):
    return sha256(b).hexdigest()


def encode(d):
    return json.dumps(d, sort_keys=True, allow_nan=False, separators=(",", ":"))


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    case_id: Name
    family: Name
    fixture: str = Field(pattern=r"^[A-Za-z0-9_-]+\.json$")
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    split: Literal["regression", "holdout", "development"]
    version: Literal[1]
    trial: int = Field(ge=1)
    pilot: Literal["Limited", "Assisted"]
    draw: int = Field(ge=0, lt=10000)
    injection: Literal["preliminary", "fault"] | None


def freeze(path=DEFAULT):
    check_root(path)
    d = json.loads(path.read_bytes(), object_pairs_hook=unique)
    base = json.loads(DEFAULT.read_bytes())
    if (
        not isinstance(d, dict)
        or set(d) != set(base)
        or any(encode(d[k]) != encode(base[k]) for k in ("schema", "settings", "official"))
        or digest(MANIFEST.read_bytes()) != d["official"]
        or not isinstance(d["cases"], list)
    ):
        raise ValueError("invalid contract")
    raw = verify(ORIGINALS, attestations(MANIFEST))
    cases = []
    for n, row in enumerate(json.loads(MANIFEST.read_bytes())["files"]):
        cases.append(
            (
                dict(
                    case_id=f"o{n:02}",
                    family="o" + digest(row["business_number"].encode())[:12],
                    origin="Official",
                    digest=row["sha256"],
                    version=1,
                    trial=1,
                    split="regression",
                    pilot="Limited",
                    draw=800,
                    injection=None,
                ),
                raw[row["path"]],
                row["format"].lower(),
                row["expected_check"],
            )
        )
    if type(d["include_official"]) is not bool:
        raise ValueError
    if not d["include_official"]:
        cases = []
    identities = set()
    trials = set()
    families = {}
    for item in d["cases"]:
        c = Case.model_validate(item)
        key = (c.case_id, c.version, c.trial)
        if (
            key in identities
            or (c.digest, c.trial) in trials
            or c.case_id.startswith("o")
            or c.family.startswith("o")
            or type(item["version"]) is not int
        ):
            raise ValueError("duplicate or reserved identity")
        identities.add(key)
        trials.add((c.digest, c.trial))
        f = ROOT / "fixtures" / c.fixture
        check_root(f)
        b = f.read_bytes()
        if digest(b) != c.digest or (
            c.injection == "preliminary" and c.digest != base["cases"][-1]["digest"]
        ):
            raise ValueError("unverified source")
        for k, v in [
            (("family", c.family), c.split),
            (("digest", c.digest), (c.family, c.split)),
            (("id", c.case_id), (c.family, c.digest)),
        ]:
            if families.setdefault(k, v) != v:
                raise ValueError("family leakage")
        if any(x["digest"] == c.digest for x in base["cases"]) and c.split != "regression":
            raise ValueError("tuned family")
        cases.append(
            (dict(c.model_dump(exclude={"fixture"}), origin="Synthetic"), b, "json", None)
        )
    check_root(ROOT / "labels.json")
    truth = json.loads((ROOT / "labels.json").read_bytes(), object_pairs_hook=unique)
    labels = truth["answers"]
    if not cases or any(
        c["origin"] == "Synthetic" and c["digest"] not in labels for c, *_ in cases
    ):
        raise ValueError("unregistered experiment")
    if any(truth["canary"].encode() in b for _, b, *_ in cases):
        raise ValueError("contaminated source")
    cases.sort(key=lambda x: (x[0]["case_id"], x[0]["trial"]))
    frozen = dict(
        settings=d["settings"],
        schema=d["schema"],
        official=d["official"],
        cases=[x[0] for x in cases],
        labels=digest(encode(labels).encode()),
    )
    return digest(encode(frozen).encode()), frozen, cases, labels


def answer(case, labels):
    label = labels.get(case["digest"], {}).copy()
    manual = label.pop("manual", None)
    if manual and (case["pilot"] == "Assisted" or case["draw"] < 500):
        label.update(manual)
    return label
