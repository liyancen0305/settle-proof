"""Anonymous staging has no path to reclaim, even on process death."""

import os
import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from tempfile import TemporaryFile
from typing import BinaryIO

from acme.adapters.storage import opaque
from acme.documents.readers import FILE_LIMIT, MIB

MAX_FILES = 50
MAX_BYTES = 50 * MIB


@dataclass(frozen=True)
class Upload:
    name: str
    stream: BinaryIO


@dataclass(frozen=True)
class Staged:
    name: str
    stream: BinaryIO
    digest: str
    size: int
    ordinal: int
    batch_id: str


class BatchLimit(ValueError):
    pass


@contextmanager
def stage(root, uploads):
    total = 0
    batch = opaque()
    files = []
    with ExitStack() as stack:
        for ordinal, upload in enumerate(uploads, 1):
            if ordinal > MAX_FILES:
                raise BatchLimit("FILE_COUNT", ordinal)
            target = stack.enter_context(TemporaryFile(dir=root))
            digest = sha256()
            size = 0
            while chunk := upload.stream.read(65536):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise BatchLimit("BATCH_BYTES", total)
                size += len(chunk)
                digest.update(chunk)
                if size <= FILE_LIMIT:
                    target.write(chunk)
            target.seek(0)
            files.append(Staged(upload.name, target, digest.hexdigest(), size, ordinal, batch))
        yield tuple(files)


def reconcile(root, db):
    folder = root / "originals"
    if folder.is_symlink():
        raise ValueError
    for path in folder.iterdir():
        if (
            re.fullmatch(r"source-[a-f0-9]{32}(?:\.part)?", path.name)
            and not db.execute(
                "select 1 from document where storage_key=?", (path.name,)
            ).fetchone()
        ):
            path.unlink()


def promote(root, data):
    folder = root / "originals"
    key = "source-" + opaque()
    temp = folder / (key + ".part")
    with temp.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temp.rename(folder / key)
    return key
