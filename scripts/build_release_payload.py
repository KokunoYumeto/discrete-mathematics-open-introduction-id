#!/usr/bin/env python3
"""Build the deterministic public release for the Indonesian DMOI fourth edition.

This builder performs no Git or network operation.  It refuses existing output,
rejects links/reparse points and unsafe archive paths, scans every public member
for local-profile and strong credential material, sanitizes only the provenance
copy, and replays every ZIP before committing the release directory.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence

from pypdf import PdfReader


REPO = Path(__file__).resolve().parents[1]
PROJECT = REPO.parent
VERSION = "2026.08.17"
TAG = f"v{VERSION}"
DOI = "10.5281/zenodo.21973438"
TITLE = "Matematika Diskret: Sebuah Pengantar Terbuka — Edisi Keempat, Bahasa Indonesia"
UPSTREAM_COMMIT = "82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
UPSTREAM_TREE = "5b8209e92286e967a18114eea99c11ba68b8a162"
OPL_COMMIT = "521448225da9a2dc4ebf1ed6258f7afe2f1b5eac"
PDF = REPO / "output" / "print" / "dmoi.pdf"
HTML = REPO / "output" / "web4"
EXPECTED_PDF_SHA256 = "13d977bcd23ade780379e385499a2afa7d344900efdcbdd0eb56401120594bc0"
EXPECTED_PDF_BYTES = 3_766_386
EXPECTED_PDF_PAGES = 613
EXPECTED_HTML_FILES = 1_228
EXPECTED_HTML_BYTES = 30_393_585
EXPECTED_HTML_TREE_SHA256 = "62b91c7a314342fab5e1cb3123dbf08c8f971a4fc3ce18ec89964a2be83b574c"
EXPECTED_HTML_MANIFEST_SHA256 = "2caa42a40dce5f16d13b03c76006fdfa81a09f480733c44b724d28f6b3f7e5a9"
ZIP_TIME = (2026, 8, 17, 0, 0, 0)
RELEASE_BASENAME = f"matematika-diskret-id-{VERSION}"
RELEASES = PROJECT / "releases"
PDF_NAME = "00_MATEMATIKA_DISKRET_EDISI_KEEMPAT_BAHASA_INDONESIA_READER.pdf"
HTML_NAME = "MATEMATIKA_DISKRET_EDISI_KEEMPAT_ID_HTML.zip"
SOURCE_NAME = "MATEMATIKA_DISKRET_EDISI_KEEMPAT_ID_EDITABLE_SOURCE.zip"
PROVENANCE_NAME = "MATEMATIKA_DISKRET_EDISI_KEEMPAT_ID_PROVENANCE.zip"
SOURCE_PREFIX = "matematika-diskret-id-editable-source"
HTML_PREFIX = "matematika-diskret-id-html"
PROVENANCE_PREFIX = "matematika-diskret-id-provenance"

SOURCE_DIRS = (
    ".devcontainer",
    ".github",
    "assets",
    "cover",
    "generated-assets",
    "publication",
    "scripts",
    "source",
    "webwork",
    "xsl",
)
SOURCE_FILES = (
    ".devcontainer.json",
    ".gitignore",
    ".zenodo.json",
    "CITATION.cff",
    "Discrete_Mathematics.pl",
    "LICENSE",
    "README.md",
    "THIRD_PARTY_NOTICES.md",
    "errata.pdf",
    "errata2.md",
    "errata3.md",
    "project.ptx",
    "requirements.txt",
)
TEXT_SUFFIXES = {
    "",
    ".cff",
    ".csv",
    ".css",
    ".ent",
    ".gitignore",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsonl",
    ".log",
    ".md",
    ".pg",
    ".pl",
    ".ps1",
    ".ptx",
    ".py",
    ".rng",
    ".tex",
    ".toml",
    ".txt",
    ".xml",
    ".xsl",
    ".yaml",
    ".yml",
}


class ReleaseError(RuntimeError):
    pass


@dataclass(frozen=True)
class Entry:
    arcname: str
    data: bytes


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_reparse(result: os.stat_result) -> bool:
    attrs = getattr(result, "st_file_attributes", 0)
    return stat.S_ISLNK(result.st_mode) or bool(attrs & 0x400)


def require_regular_file(path: Path, owner: Path = PROJECT) -> Path:
    try:
        result = path.lstat()
    except FileNotFoundError as exc:
        raise ReleaseError(f"Missing required file: {path}") from exc
    if is_reparse(result) or not stat.S_ISREG(result.st_mode):
        raise ReleaseError(f"Expected ordinary regular file: {path}")
    resolved = path.resolve(strict=True)
    try:
        resolved.relative_to(owner.resolve(strict=True))
    except ValueError as exc:
        raise ReleaseError(f"Path escapes owner {owner}: {path}") from exc
    return path


def require_regular_tree(root: Path, owner: Path = PROJECT) -> list[Path]:
    root_result = root.lstat()
    if is_reparse(root_result) or not stat.S_ISDIR(root_result.st_mode):
        raise ReleaseError(f"Expected ordinary directory: {root}")
    resolved_root = root.resolve(strict=True)
    try:
        resolved_root.relative_to(owner.resolve(strict=True))
    except ValueError as exc:
        raise ReleaseError(f"Tree escapes owner {owner}: {root}") from exc
    found: list[Path] = []
    for base, directory_names, file_names in os.walk(root, followlinks=False):
        base_path = Path(base)
        for name in list(directory_names):
            if name == "__pycache__":
                directory_names.remove(name)
                continue
            child = base_path / name
            result = child.lstat()
            if is_reparse(result) or not stat.S_ISDIR(result.st_mode):
                raise ReleaseError(f"Linked/reparse/non-directory entry: {child}")
        for name in file_names:
            if name.endswith(".pyc"):
                continue
            child = base_path / name
            result = child.lstat()
            if is_reparse(result) or not stat.S_ISREG(result.st_mode):
                raise ReleaseError(f"Linked/reparse/non-file entry: {child}")
            found.append(child)
    return sorted(found, key=lambda path: path.relative_to(root).as_posix())


def validate_arcname(name: str) -> str:
    if "\\" in name or name.startswith("/") or "\x00" in name:
        raise ReleaseError(f"Unsafe archive path: {name!r}")
    path = PurePosixPath(name)
    if not name or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ReleaseError(f"Unsafe archive path: {name!r}")
    if path.as_posix() != name:
        raise ReleaseError(f"Noncanonical archive path: {name!r}")
    return name


def entries_from_tree(root: Path, prefix: str) -> list[Entry]:
    entries = []
    for path in require_regular_tree(root):
        relative = path.relative_to(root).as_posix()
        entries.append(Entry(validate_arcname(f"{prefix}/{relative}"), path.read_bytes()))
    return entries


def manifest_bytes(entries: Iterable[Entry]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["relative_path", "bytes", "sha256"])
    for entry in sorted(entries, key=lambda item: item.arcname):
        writer.writerow([entry.arcname, len(entry.data), sha256_bytes(entry.data)])
    return output.getvalue().encode("utf-8")


def entry_fingerprint(entries: Sequence[Entry]) -> str:
    return sha256_bytes(manifest_bytes(entries))


def add_package_manifest(entries: list[Entry], prefix: str) -> list[Entry]:
    result = list(entries)
    result.append(Entry(f"{prefix}/PACKAGE_MANIFEST.csv", manifest_bytes(entries)))
    return sorted(result, key=lambda item: item.arcname)


def write_zip(path: Path, entries: Sequence[Entry]) -> None:
    names = [entry.arcname for entry in entries]
    if len(names) != len(set(names)) or len(names) != len({name.casefold() for name in names}):
        raise ReleaseError(f"Duplicate/case-colliding ZIP member in {path.name}")
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for entry in sorted(entries, key=lambda item: item.arcname):
            info = zipfile.ZipInfo(validate_arcname(entry.arcname), ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.create_system = 3
            info.flag_bits |= 0x800
            archive.writestr(info, entry.data)


def verify_zip(path: Path, expected: Sequence[Entry]) -> None:
    expected_sorted = sorted(expected, key=lambda item: item.arcname)
    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        expected_names = [entry.arcname for entry in expected_sorted]
        if names != expected_names:
            raise ReleaseError(f"ZIP member/order mismatch: {path.name}")
        for info, entry in zip(infos, expected_sorted, strict=True):
            if info.flag_bits & 0x1:
                raise ReleaseError(f"Encrypted ZIP member: {path.name}:{info.filename}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ReleaseError(f"Symlink ZIP member: {path.name}:{info.filename}")
            if archive.read(info) != entry.data:
                raise ReleaseError(f"ZIP replay mismatch: {path.name}:{info.filename}")


def dynamic_private_terms() -> list[bytes]:
    terms = []
    for value in (Path.home().name, PROJECT.parents[2].name):
        encoded = value.encode("utf-8", errors="ignore")
        if encoded:
            terms.append(encoded)
    return terms


STRONG_PATTERNS = (
    ("Windows user path", re.compile(rb"(?i)[a-z]:(?:\\+|/+)+users(?:\\+|/+)+")),
    ("local file URI", re.compile(rb"(?i)(?:file|vscode):///")),
    ("GitHub token", re.compile(rb"(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,})")),
    ("OpenAI token", re.compile(rb"\bsk-[A-Za-z0-9_-]{24,}")),
    ("AWS access key", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{20,}")),
    ("private key", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("bearer credential", re.compile(rb"(?i)authorization\s*[:=]\s*[\"']?bearer\s+[A-Za-z0-9._~+/=-]{20,}")),
)


def check_public_bytes(data: bytes, label: str) -> None:
    lowered = data.lower()
    for term in dynamic_private_terms():
        if term.lower() in lowered:
            raise ReleaseError(f"Private workspace/operator term in public member: {label}")
    for kind, pattern in STRONG_PATTERNS:
        if pattern.search(data):
            raise ReleaseError(f"{kind} in public member: {label}")


def scan_nested_zip(data: bytes, label: str, depth: int = 0) -> None:
    if depth > 3 or not data.startswith(b"PK"):
        return
    stream = io.BytesIO(data)
    if not zipfile.is_zipfile(stream):
        return
    stream.seek(0)
    total = 0
    with zipfile.ZipFile(stream, "r") as archive:
        infos = archive.infolist()
        if len(infos) > 10_000:
            raise ReleaseError(f"Nested archive member limit exceeded: {label}")
        seen: set[str] = set()
        for info in infos:
            name = validate_arcname(info.filename.rstrip("/")) if not info.is_dir() else info.filename.rstrip("/")
            if not name or name.casefold() in seen:
                raise ReleaseError(f"Duplicate/empty nested archive member: {label}:{info.filename}")
            seen.add(name.casefold())
            if info.flag_bits & 0x1:
                raise ReleaseError(f"Encrypted nested archive member: {label}:{name}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ReleaseError(f"Symlink nested archive member: {label}:{name}")
            if info.is_dir():
                continue
            total += info.file_size
            if total > 500_000_000:
                raise ReleaseError(f"Nested archive byte limit exceeded: {label}")
            member = archive.read(info)
            check_public_bytes(name.encode("utf-8"), f"{label}:member-name")
            check_public_bytes(member, f"{label}:{name}")
            scan_nested_zip(member, f"{label}:{name}", depth + 1)


def scan_entries(entries: Sequence[Entry], context: str) -> None:
    for entry in entries:
        check_public_bytes(entry.arcname.encode("utf-8"), f"{context}:member-name")
        check_public_bytes(entry.data, f"{context}:{entry.arcname}")
        scan_nested_zip(entry.data, f"{context}:{entry.arcname}")


def sanitize_text(data: bytes) -> tuple[bytes, int]:
    text = data.decode("utf-8")
    substitutions = 0

    def replace(pattern: re.Pattern[str], replacement: str, value: str) -> str:
        nonlocal substitutions
        value, count = pattern.subn(replacement, value)
        substitutions += count
        return value

    separator = r"(?:\\+|/+)"
    text = replace(
        re.compile(rf"(?i)[a-z]:{separator}users{separator}[^\\/\s\"']+"),
        "<LOCAL_USER_PROFILE>",
        text,
    )
    text = replace(
        re.compile(r"(?i)/(?:home|users)/[^/\s\"']+"),
        "<LOCAL_USER_PROFILE>",
        text,
    )
    text = replace(re.compile(r"(?i)(?:file|vscode):///"), "<LOCAL_FILE_URI>/", text)
    for term in dynamic_private_terms():
        decoded = term.decode("utf-8")
        text = replace(re.compile(rf"(?i)\b{re.escape(decoded)}\b"), "<LOCAL_CONTEXT>", text)
    text = replace(
        re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b"),
        "<TASK_ID>",
        text,
    )
    return text.encode("utf-8"), substitutions


def source_entries() -> list[Entry]:
    entries: list[Entry] = []
    for name in SOURCE_FILES:
        path = require_regular_file(REPO / name, REPO)
        entries.append(Entry(f"{SOURCE_PREFIX}/{name}", path.read_bytes()))
    for name in SOURCE_DIRS:
        entries.extend(entries_from_tree(REPO / name, f"{SOURCE_PREFIX}/{name}"))
    entries = sorted(entries, key=lambda item: item.arcname)
    scan_entries(entries, "editable-source")
    return entries


def html_entries() -> list[Entry]:
    entries = entries_from_tree(HTML, HTML_PREFIX)
    files = len(entries)
    total = sum(len(entry.data) for entry in entries)
    if files != EXPECTED_HTML_FILES or total != EXPECTED_HTML_BYTES:
        raise ReleaseError(f"HTML profile drift: files={files}, bytes={total}")
    scan_entries(entries, "html")
    return entries


def provenance_specs() -> list[tuple[Path, str]]:
    specs: list[tuple[Path, str]] = []
    for directory in ("00_control", "qa", "authority", "scripts"):
        root = PROJECT / directory
        for path in require_regular_tree(root):
            specs.append((path, f"{PROVENANCE_PREFIX}/{directory}/{path.relative_to(root).as_posix()}"))
    for path in require_regular_tree(REPO / "logs"):
        specs.append((path, f"{PROVENANCE_PREFIX}/repo-logs/{path.name}"))
    for name in (
        "pretext-print-console.log",
        "pretext-web4-console.log",
        "pretext-web4-nogen-console.log",
        "pretext-web4-shim-console.log",
    ):
        path = require_regular_file(PROJECT / "baseline" / name)
        specs.append((path, f"{PROVENANCE_PREFIX}/baseline/{name}"))
    schema_log = REPO / ".error_schema.log"
    if schema_log.exists():
        specs.append((require_regular_file(schema_log, REPO), f"{PROVENANCE_PREFIX}/repo-logs/.error_schema.log"))
    arcnames = [arcname for _, arcname in specs]
    if len(arcnames) != len(set(arcnames)):
        raise ReleaseError("Duplicate provenance input archive path")
    return sorted(specs, key=lambda item: item[1])


def provenance_entries(generated_reports: dict[str, bytes]) -> list[Entry]:
    entries: list[Entry] = []
    sanitation_rows: list[list[object]] = []
    for path, arcname in provenance_specs():
        raw = path.read_bytes()
        public = raw
        transform = "exact-binary"
        substitutions = 0
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {"LICENSE", "OPL_LICENSE"}:
            try:
                public, substitutions = sanitize_text(raw)
                transform = "exact-text" if substitutions == 0 else "sanitized-text"
            except UnicodeDecodeError:
                transform = "exact-binary"
        entries.append(Entry(arcname, public))
        sanitation_rows.append(
            [arcname, len(raw), sha256_bytes(raw), len(public), sha256_bytes(public), transform, substitutions]
        )
    for name, data in sorted(generated_reports.items()):
        arcname = f"{PROVENANCE_PREFIX}/release-evidence/{name}"
        public, substitutions = sanitize_text(data)
        entries.append(Entry(arcname, public))
        sanitation_rows.append(
            [
                arcname,
                len(data),
                sha256_bytes(data),
                len(public),
                sha256_bytes(public),
                "generated" if substitutions == 0 else "generated-sanitized",
                substitutions,
            ]
        )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        [
            "relative_path",
            "source_bytes",
            "source_sha256",
            "public_bytes",
            "public_sha256",
            "transform",
            "substitution_count",
        ]
    )
    writer.writerows(sanitation_rows)
    entries.append(
        Entry(
            f"{PROVENANCE_PREFIX}/PUBLIC_SANITIZATION_MANIFEST.csv",
            output.getvalue().encode("utf-8"),
        )
    )
    entries = sorted(entries, key=lambda item: item.arcname)
    scan_entries(entries, "provenance")
    return entries


def run_json_command(command: list[str], cwd: Path) -> tuple[dict[str, object], bytes]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        command,
        cwd=cwd,
        check=True,
        capture_output=True,
        env=environment,
    )
    try:
        parsed = json.loads(result.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"Command did not return JSON: {command}") from exc
    return parsed, result.stdout


def validate_readers() -> dict[str, bytes]:
    python = PROJECT / ".venv" / "Scripts" / "python.exe"
    require_regular_file(python, PROJECT)
    finalizer, finalizer_bytes = run_json_command(
        [str(python), "scripts/finalize_html_id.py", "output/web4"], REPO
    )
    if finalizer.get("result") != "already-final" or finalizer.get("tree_sha256") != EXPECTED_HTML_TREE_SHA256:
        raise ReleaseError("Finalizer replay does not match the admitted HTML tree")
    qa, qa_bytes = run_json_command(
        [str(python), "scripts/qa_html_reader_id.py", "output/web4"], REPO
    )
    if (
        qa.get("tree_sha256") != EXPECTED_HTML_TREE_SHA256
        or qa.get("manifest_sha256") != EXPECTED_HTML_MANIFEST_SHA256
        or qa.get("files") != EXPECTED_HTML_FILES
        or qa.get("bytes") != EXPECTED_HTML_BYTES
    ):
        raise ReleaseError("HTML QA replay does not match admitted constants")

    require_regular_file(PDF, REPO)
    pdf_sha = sha256_file(PDF)
    if PDF.stat().st_size != EXPECTED_PDF_BYTES or pdf_sha != EXPECTED_PDF_SHA256:
        raise ReleaseError("PDF byte/hash drift")
    reader = PdfReader(str(PDF), strict=True)
    if reader.is_encrypted or len(reader.pages) != EXPECTED_PDF_PAGES:
        raise ReleaseError("PDF page/encryption drift")
    if reader.trailer["/Root"].get("/Lang") != "id-ID":
        raise ReleaseError("PDF language metadata drift")
    doi_pages = []
    for index, page in enumerate(reader.pages):
        if DOI in (page.extract_text() or ""):
            doi_pages.append(index + 1)
    if doi_pages != [3]:
        raise ReleaseError(f"Expected DOI on PDF page 3 only, found {doi_pages}")
    pdf_report = json.dumps(
        {
            "path": "repo/output/print/dmoi.pdf",
            "bytes": EXPECTED_PDF_BYTES,
            "sha256": pdf_sha,
            "pages": EXPECTED_PDF_PAGES,
            "encrypted": False,
            "lang": "id-ID",
            "doi": DOI,
            "doi_pages": doi_pages,
        },
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8") + b"\n"
    return {
        "HTML_FINALIZER_REPLAY.json": finalizer_bytes,
        "HTML_READER_QA.json": qa_bytes,
        "PDF_RELEASE_QA.json": pdf_report,
    }


def validate_metadata() -> None:
    zenodo_path = require_regular_file(REPO / ".zenodo.json", REPO)
    zenodo = json.loads(zenodo_path.read_text(encoding="utf-8"))
    if zenodo.get("title") != TITLE or zenodo.get("version") != VERSION:
        raise ReleaseError("Zenodo title/version drift")
    if zenodo.get("license") != "cc-by-nc-sa-4.0" or zenodo.get("language") != "ind":
        raise ReleaseError("Zenodo license/language drift")
    if zenodo_path.read_text(encoding="utf-8").count("TTP") != 1:
        raise ReleaseError("TTP must appear exactly once in Zenodo organization metadata")
    for path in (
        REPO / "README.md",
        REPO / "CITATION.cff",
        REPO / "LICENSE",
        REPO / "THIRD_PARTY_NOTICES.md",
    ):
        if "TTP" in require_regular_file(path, REPO).read_text(encoding="utf-8"):
            raise ReleaseError(f"Unexpected TTP prose in {path.name}")
    citation = (REPO / "CITATION.cff").read_text(encoding="utf-8")
    for value in (TITLE, VERSION, DOI, UPSTREAM_COMMIT):
        if value not in citation:
            raise ReleaseError(f"CITATION.cff does not bind {value}")


def file_record(path: Path, role: str) -> dict[str, object]:
    return {
        "name": path.name,
        "role": role,
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def write_exclusive(path: Path, data: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(data)


def build() -> dict[str, object]:
    validate_metadata()
    reports = validate_readers()
    source_before = source_entries()
    html_before = html_entries()
    provenance_before = provenance_entries(reports)
    snapshot = {
        "pdf_sha256": sha256_file(PDF),
        "source_manifest_sha256": entry_fingerprint(source_before),
        "html_manifest_sha256": entry_fingerprint(html_before),
        "provenance_manifest_sha256": entry_fingerprint(provenance_before),
    }

    RELEASES.mkdir(parents=True, exist_ok=True)
    if is_reparse(RELEASES.lstat()):
        raise ReleaseError("Release root is a link/reparse point")
    final = RELEASES / RELEASE_BASENAME
    stage = RELEASES / f".{RELEASE_BASENAME}.stage-{os.getpid()}"
    if final.exists() or stage.exists():
        raise ReleaseError(f"Release output already exists: {final if final.exists() else stage}")
    stage.mkdir()

    pdf_target = stage / PDF_NAME
    html_target = stage / HTML_NAME
    source_target = stage / SOURCE_NAME
    provenance_target = stage / PROVENANCE_NAME
    shutil.copyfile(PDF, pdf_target)

    html_archive_entries = add_package_manifest(html_before, HTML_PREFIX)
    source_archive_entries = add_package_manifest(source_before, SOURCE_PREFIX)
    provenance_archive_entries = add_package_manifest(provenance_before, PROVENANCE_PREFIX)
    write_zip(html_target, html_archive_entries)
    write_zip(source_target, source_archive_entries)
    write_zip(provenance_target, provenance_archive_entries)
    verify_zip(html_target, html_archive_entries)
    verify_zip(source_target, source_archive_entries)
    verify_zip(provenance_target, provenance_archive_entries)

    file_roles = {
        pdf_target: "front reader PDF",
        html_target: "interactive accessible HTML reader",
        source_target: "editable PreTeXt source and frozen generated dependencies",
        provenance_target: "public-safe authority, decisions, logs, QA, and visual evidence",
    }
    records = [file_record(path, role) for path, role in file_roles.items()]
    readme = f"""# {TITLE}

Version `{VERSION}` — DOI <https://doi.org/{DOI}>

The PDF is the front reader. The HTML archive is the primary accessible and
interactive surface. The editable source and public-safe provenance archives
are supplemental audit and reuse materials.

This is an independent Indonesian translation of Oscar Levin's fourth edition,
frozen from commit `{UPSTREAM_COMMIT}` (tree `{UPSTREAM_TREE}`). It is not an
official edition and implies no endorsement by Oscar Levin or the University
of Northern Colorado.

The book text and translation are CC BY-NC-SA 4.0. Adapted Open Problem Library
components retain their component notices, generally CC BY-NC-SA 3.0 unless
otherwise indicated. Exact notices and source identities are in the source and
provenance archives.

Known boundary: the PDF is not structurally tagged; use the HTML reader with
assistive technology. External computation/scoring services were not activated
in release QA and their continuing availability is not guaranteed.

Public repository and HTML reader:
<https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id>
""".encode("utf-8")
    readme_target = stage / "README_RELEASE.md"
    write_exclusive(readme_target, readme)
    records.append(file_record(readme_target, "release guide and caveats"))

    release_manifest = {
        "schema": "matematika-diskret-id-release-v1",
        "title": TITLE,
        "language": "id-ID",
        "version": VERSION,
        "tag": TAG,
        "doi": DOI,
        "publication_date": "2026-08-17",
        "license": "CC BY-NC-SA 4.0; OPL components retain their component notices",
        "upstream": {
            "repository": "https://github.com/oscarlevin/discrete-book",
            "commit": UPSTREAM_COMMIT,
            "tree": UPSTREAM_TREE,
            "opl_commit": OPL_COMMIT,
        },
        "reader": {
            "pdf_pages": EXPECTED_PDF_PAGES,
            "pdf_sha256": EXPECTED_PDF_SHA256,
            "html_files": EXPECTED_HTML_FILES,
            "html_bytes": EXPECTED_HTML_BYTES,
            "html_tree_sha256": EXPECTED_HTML_TREE_SHA256,
            "html_manifest_sha256": EXPECTED_HTML_MANIFEST_SHA256,
        },
        "input_snapshot": snapshot,
        "files": sorted(records, key=lambda item: str(item["name"])),
        "caveats": [
            "independent translation; no author or institutional endorsement",
            "PDF is untagged; HTML is the primary accessibility surface",
            "external computation and scoring services were not exercised in release QA",
        ],
    }
    manifest_target = stage / "release-manifest.json"
    write_exclusive(
        manifest_target,
        json.dumps(release_manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n",
    )

    checksum_targets = [pdf_target, html_target, source_target, provenance_target, readme_target, manifest_target]
    sums = "".join(
        f"{sha256_file(path)}  {path.name}\n"
        for path in sorted(checksum_targets, key=lambda item: item.name)
    ).encode("ascii")
    sums_target = stage / "SHA256SUMS"
    write_exclusive(sums_target, sums)

    # Recompute all mutable inputs immediately before the directory commit.
    validate_metadata()
    reports_after = validate_readers()
    source_after = source_entries()
    html_after = html_entries()
    provenance_after = provenance_entries(reports_after)
    snapshot_after = {
        "pdf_sha256": sha256_file(PDF),
        "source_manifest_sha256": entry_fingerprint(source_after),
        "html_manifest_sha256": entry_fingerprint(html_after),
        "provenance_manifest_sha256": entry_fingerprint(provenance_after),
    }
    if snapshot_after != snapshot:
        raise ReleaseError("Release inputs changed during packaging; retained stage is not admitted")
    if sha256_file(pdf_target) != EXPECTED_PDF_SHA256:
        raise ReleaseError("Copied PDF drifted")

    expected_names = {
        PDF_NAME,
        HTML_NAME,
        SOURCE_NAME,
        PROVENANCE_NAME,
        "README_RELEASE.md",
        "release-manifest.json",
        "SHA256SUMS",
    }
    actual_names = {path.name for path in require_regular_tree(stage, RELEASES)}
    if actual_names != expected_names:
        raise ReleaseError(f"Outer release file set mismatch: {sorted(actual_names)}")
    for path in require_regular_tree(stage, RELEASES):
        if path.suffix.lower() != ".zip":
            check_public_bytes(path.read_bytes(), f"outer:{path.name}")

    stage.rename(final)
    return {
        "release_directory": str(final),
        "version": VERSION,
        "doi": DOI,
        "files": [file_record(path, "release file") for path in require_regular_tree(final, RELEASES)],
        "input_snapshot": snapshot,
    }


def main() -> int:
    try:
        report = build()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
