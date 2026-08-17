#!/usr/bin/env python3
"""Repair one bounded WeBWorK static-table defect for the Indonesian HTML.

The WeBWorK server emits an empty ``<p/>`` after image 4 in webwork-66.
PreTeXt 2.27 then treats that table cell as a paragraph cell and suppresses
the image.  Remove only that empty sibling, preserving the interactive PG,
the other 242 representations, and every generated image byte.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
REPRESENTATION = REPO / "generated-assets" / "web" / "webwork" / "webwork-representations.xml"
WW_ID = "webwork-66"
IMAGE_REF = "webwork/images/webwork-66-image-4.png"
PI_GENERATED = "{http://pretextbook.org/2020/pretext/internal}generated"


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def classify(data: bytes) -> str:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise RuntimeError(f"representation XML is not well formed: {exc}") from exc

    reps = [node for node in root.iter() if local_name(node.tag) == "webwork-reps" and node.get("ww-id") == WW_ID]
    if len(reps) != 1:
        raise RuntimeError(f"expected one {WW_ID} representation, found {len(reps)}")

    cells: list[ET.Element] = []
    mixed_cells: list[ET.Element] = []
    for cell in (node for node in root.iter() if local_name(node.tag) == "cell"):
        children = list(cell)
        images = [child for child in children if local_name(child.tag) == "image"]
        empty_paragraphs = [
            child
            for child in children
            if local_name(child.tag) == "p"
            and not child.attrib
            and not list(child)
            and not (child.text or "").strip()
        ]
        if images and empty_paragraphs:
            mixed_cells.append(cell)
        if any(image.get(PI_GENERATED) == IMAGE_REF for image in images):
            cells.append(cell)

    if len(cells) != 1:
        raise RuntimeError(f"expected one cell for {IMAGE_REF}, found {len(cells)}")
    if any(cell not in cells for cell in mixed_cells):
        raise RuntimeError("unexpected image-plus-empty-paragraph cell outside webwork-66")

    names = [local_name(child.tag) for child in list(cells[0])]
    if names == ["image", "p"] and mixed_cells == cells:
        return "raw"
    if names == ["image"] and not mixed_cells:
        return "final"
    raise RuntimeError(f"unexpected target-cell child profile: {names}")


def transform(data: bytes) -> bytes:
    marker = f'pi:generated="{IMAGE_REF}"'.encode("ascii")
    marker_at = data.find(marker)
    if marker_at < 0 or data.find(marker, marker_at + 1) >= 0:
        raise RuntimeError("target image marker is absent or duplicated")
    image_close = data.find(b"</image>", marker_at)
    cell_close = data.find(b"</cell>", image_close)
    if image_close < 0 or cell_close < 0:
        raise RuntimeError("target image/cell boundary is malformed")
    tail_start = image_close + len(b"</image>")
    tail = data[tail_start:cell_close]
    match = re.fullmatch(rb"(?P<before>\s*)<p\s*/>(?P<after>\s*)", tail)
    if match is None:
        raise RuntimeError(f"unexpected bytes after target image: {tail!r}")
    return data[:tail_start] + match.group("before") + match.group("after") + data[cell_close:]


def atomic_write(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    path = REPRESENTATION.resolve(strict=True)
    repo = REPO.resolve(strict=True)
    if path.is_symlink() or repo not in path.parents or not path.is_file():
        raise RuntimeError(f"unsafe representation path: {path}")

    original = path.read_bytes()
    state = classify(original)
    if state == "final":
        print("changed_files: 0; state: final")
        return 0
    if args.check_only:
        print("changed_files: 1; state: raw", file=sys.stderr)
        return 1

    final = transform(original)
    if classify(final) != "final":
        raise RuntimeError("in-memory final validation failed")
    atomic_write(path, final)
    if path.read_bytes() != final or classify(path.read_bytes()) != "final":
        raise RuntimeError("post-write replay failed")
    print("changed_files: 1; state: final")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
