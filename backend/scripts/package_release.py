#!/usr/bin/env python3
"""Build and verify the deterministic DMOI4 id-ID backend release bundle."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path


BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", Path(__file__).resolve().parents[1])
).resolve()
FULL_ROOT = BACKEND_ROOT / "full" / "dmoi4-id"
SELECTION_ROOT = BACKEND_ROOT / "selections" / "sec_gt-intro-descendants"
RELEASE_ROOT = BACKEND_ROOT / "releases" / "r004-dmoi4-id-backend-v1"
ARCHIVE_PATH = RELEASE_ROOT / "DMD_ID_MODULAR_BACKEND_V1.zip"
RECEIPT_PATH = RELEASE_ROOT / "release_receipt.json"
CHECKSUMS_PATH = RELEASE_ROOT / "SHA256SUMS"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def source_members() -> list[tuple[str, Path]]:
    groups = [
        ("backend/full/dmoi4-id", FULL_ROOT),
        ("backend", BACKEND_ROOT),
        (
            "backend/selections/sec_gt-intro-descendants",
            SELECTION_ROOT,
        ),
    ]
    allowed_toolkit_roots = {
        BACKEND_ROOT / "README.md",
        BACKEND_ROOT / "manifests",
        BACKEND_ROOT / "schema",
        BACKEND_ROOT / "scripts",
    }
    members: list[tuple[str, Path]] = []
    for archive_root, disk_root in groups:
        if not disk_root.exists():
            raise FileNotFoundError(disk_root)
        if disk_root == BACKEND_ROOT:
            candidates: list[Path] = []
            for allowed in sorted(allowed_toolkit_roots, key=lambda p: p.as_posix().casefold()):
                if allowed.is_file():
                    candidates.append(allowed)
                elif allowed.is_dir():
                    candidates.extend(path for path in allowed.rglob("*") if path.is_file())
        else:
            candidates = [path for path in disk_root.rglob("*") if path.is_file()]
        for path in candidates:
            if path.name.endswith((".pyc", ".tmp")) or "__pycache__" in path.parts:
                continue
            relative = path.relative_to(disk_root).as_posix()
            members.append((f"{archive_root}/{relative}", path))
    members.sort(key=lambda item: item[0].casefold())
    names = [name for name, _ in members]
    if len(names) != len(set(names)):
        raise ValueError("duplicate archive member")
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("case-fold archive member collision")
    return members


def manifest_bytes(rows: list[dict[str, object]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=["path", "bytes", "sha256"],
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def write_member(archive: zipfile.ZipFile, name: str, source: Path | bytes) -> None:
    info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    with archive.open(info, "w", force_zip64=True) as target:
        if isinstance(source, bytes):
            target.write(source)
        else:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, target, length=1024 * 1024)


def build_archive(replace: bool) -> dict[str, object]:
    RELEASE_ROOT.mkdir(parents=True, exist_ok=True)
    if ARCHIVE_PATH.exists() and not replace:
        raise FileExistsError(f"refusing existing archive without --replace: {ARCHIVE_PATH}")

    members = source_members()
    rows = [
        {"path": name, "bytes": path.stat().st_size, "sha256": sha256_file(path)}
        for name, path in members
    ]
    manifest = manifest_bytes(rows)
    all_members: list[tuple[str, Path | bytes]] = [
        ("PACKAGE_MANIFEST.csv", manifest),
        *members,
    ]
    all_members.sort(key=lambda item: item[0].casefold())

    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{ARCHIVE_PATH.name}.", suffix=".tmp", dir=RELEASE_ROOT
    )
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_DEFLATED,
            compresslevel=9, allowZip64=True,
        ) as archive:
            for name, source in all_members:
                write_member(archive, name, source)
        with zipfile.ZipFile(temporary, "r") as archive:
            expected_names = [name for name, _ in all_members]
            if archive.namelist() != expected_names:
                raise ValueError("archive member order/set mismatch")
            if archive.testzip() is not None:
                raise ValueError("archive CRC validation failed")
            expected = {row["path"]: row for row in rows}
            for info in archive.infolist():
                if info.filename == "PACKAGE_MANIFEST.csv":
                    if archive.read(info) != manifest:
                        raise ValueError("archive manifest bytes mismatch")
                    continue
                row = expected[info.filename]
                if info.file_size != row["bytes"]:
                    raise ValueError(f"archive size mismatch: {info.filename}")
                digest = hashlib.sha256()
                with archive.open(info, "r") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != row["sha256"]:
                    raise ValueError(f"archive hash mismatch: {info.filename}")
        os.replace(temporary, ARCHIVE_PATH)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    full_package = json.loads((FULL_ROOT / "package.json").read_text("utf-8"))
    selection_manifest = json.loads(
        (SELECTION_ROOT / "selection_manifest.json").read_text("utf-8")
    )
    receipt = {
        "archive": ARCHIVE_PATH.name,
        "archive_bytes": ARCHIVE_PATH.stat().st_size,
        "archive_sha256": sha256_file(ARCHIVE_PATH),
        "dataset_id": full_package["dataset_id"],
        "dataset_version": full_package["dataset_version"],
        "full_package_sha256": sha256_file(FULL_ROOT / "package.json"),
        "full_record_count": full_package["record_count"],
        "member_count_excluding_manifest": len(rows),
        "member_uncompressed_bytes_excluding_manifest": sum(
            int(row["bytes"]) for row in rows
        ),
        "package_manifest_bytes": len(manifest),
        "package_manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "release_id": "r004-dmoi4-id-backend-v1",
        "schema_name": "math-modular-backend-release",
        "schema_version": "0.1.0",
        "selection_manifest_sha256": sha256_file(
            SELECTION_ROOT / "selection_manifest.json"
        ),
        "selection_record_count": selection_manifest["record_count"],
        "status": "local-validated-unpublished",
    }
    RECEIPT_PATH.write_bytes(canonical_json(receipt))
    CHECKSUMS_PATH.write_text(
        f"{receipt['archive_sha256']}  {ARCHIVE_PATH.name}\n"
        f"{sha256_file(RECEIPT_PATH)}  {RECEIPT_PATH.name}\n",
        encoding="utf-8", newline="\n",
    )
    return receipt


def verify_release() -> dict[str, object]:
    receipt = json.loads(RECEIPT_PATH.read_text("utf-8"))
    if ARCHIVE_PATH.stat().st_size != receipt["archive_bytes"]:
        raise ValueError("release archive byte count mismatch")
    if sha256_file(ARCHIVE_PATH) != receipt["archive_sha256"]:
        raise ValueError("release archive SHA-256 mismatch")
    checksum_rows = CHECKSUMS_PATH.read_text("utf-8").splitlines()
    expected = {
        ARCHIVE_PATH.name: sha256_file(ARCHIVE_PATH),
        RECEIPT_PATH.name: sha256_file(RECEIPT_PATH),
    }
    parsed = {}
    for row in checksum_rows:
        digest, name = row.split("  ", 1)
        parsed[name] = digest
    if parsed != expected:
        raise ValueError("release SHA256SUMS mismatch")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    receipt = verify_release() if args.check else build_archive(args.replace)
    print(json.dumps({"result": "pass", **receipt}, sort_keys=True))


if __name__ == "__main__":
    main()
