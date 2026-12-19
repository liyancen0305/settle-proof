"""Offline attestation. Never imported by workflow or agent code."""

import json
import re
from hashlib import sha256
from pathlib import Path, PureWindowsPath


def attestations(manifest: Path) -> dict[str, tuple[int, str]]:
    entries = {}
    seen = set()
    for row in json.loads(manifest.read_bytes())["files"]:
        name = row["path"]
        if (
            not name
            or "\0" in name
            or "\\" in name
            or ":" in name
            or PureWindowsPath(name).drive
            or any(part in ("", ".", "..") for part in name.split("/"))
        ):
            raise ValueError("unsafe sample path")
        if name.casefold() in seen:
            raise ValueError("duplicate destination")
        seen.add(name.casefold())
        if (
            not re.fullmatch("[a-f0-9]{64}", row["sha256"])
            or type(row["size_bytes"]) is not int
        ):
            raise ValueError("invalid attestation")
        entries[name] = (row["size_bytes"], row["sha256"])
    if not entries:
        raise ValueError("empty manifest")
    for name in entries:
        if any(parent.as_posix().casefold() in seen for parent in Path(name).parents):
            raise ValueError("file and directory collision")
    return entries


def check_root(root: Path):
    if ".." in root.parts or any(p.is_symlink() for p in (root, *root.absolute().parents)):
        raise ValueError("unsafe directory or symlink")


def verify(root: Path, expected: dict[str, tuple[int, str]]) -> dict[str, bytes]:
    check_root(root)
    found = {}

    def scan(directory):
        for item in sorted(directory.iterdir()):
            name = item.relative_to(root).as_posix()
            if item.is_symlink():
                raise ValueError(f"symlink: {name}")
            if item.is_dir():
                scan(item)
            elif item.is_file() and name in expected:
                size, digest = expected[name]
                if (
                    item.stat().st_size != size
                    or sha256(data := item.read_bytes()).hexdigest() != digest
                ):
                    raise ValueError(f"changed: {name}")
                found[name] = data
            else:
                raise ValueError(f"unexpected: {name}")

    if root.exists():
        scan(root)
    if missing := sorted(expected.keys() - found.keys()):
        raise ValueError("missing: " + ", ".join(missing))
    return found


def import_samples(source: Path, destination: Path, manifest: Path) -> int:
    expected = attestations(manifest)
    files = verify(source, expected)
    check_root(destination)
    if destination.exists() and any(destination.iterdir()):
        return len(verify(destination, expected))
    for name, data in files.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    return len(verify(destination, expected))
