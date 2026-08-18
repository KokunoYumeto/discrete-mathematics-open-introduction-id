#!/usr/bin/env python3
"""Exhaustive, nonmutating QA for the finalized Indonesian DMOI HTML reader."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import posixpath
import re
import stat
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from lxml import etree, html


REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO / "output" / "web4"
WEBWORK_REPRESENTATION = REPO / "generated-assets" / "web" / "webwork" / "webwork-representations.xml"
GENERATED_LATEX_IMAGE = REPO / "generated-assets" / "web" / "latex-image"

EXPECTED_FILES = 1_228
EXPECTED_BYTES = 30_394_266
EXPECTED_HTML = 553
EXPECTED_TREE_DIGEST = "d5f9d49db1f026feebb56caf340d172e47338f7f8693e089c1a2f3631c2794ec"
EXPECTED_WEBWORK_REPRESENTATION_SHA256 = "c3c2f6b30028d0005421f8db42826e4cba902048025c508b1695cbe9dcb31b7b"
EXPECTED_WEBWORK_REPS = 243
EXPECTED_WEBWORK_IMAGE_FILES = 66
EXPECTED_WEBWORK_IMAGE_REFERENCES = 33
EXPECTED_LATEX_IMAGE_FILES = 204
EXPECTED_COMPONENTS = {
    "activecode": 6,
    "dragndrop": 6,
    "fillintheblank": 3,
    "multiplechoice": 60,
    "parsons": 12,
    "shortanswer": 65,
}
EXPECTED_COMPONENT_IDS = 134

SYNTHETIC_RUNTIME_PATH = "_static/249.7ec032cf0b3ede9a.js"
SYNTHETIC_RUNTIME_HASH = "ac2b662a74531c1d4d2a08cd2279f272e07e35f0d5e22d1198f70cadcc33007b"
SYNTHETIC_RUNTIME_VALUE = b"/home/web_user"

RUNESTONE_CLASSES = tuple(EXPECTED_COMPONENTS)
LOCAL_ATTRS = {"href", "src", "poster", "data-knowl", "data-knowl-url"}
TEXT_EXTENSIONS = {".html", ".css", ".js", ".json", ".xml", ".txt", ".pg", ".pl", ".def", ".tex", ".svg"}
SKIP_TEXT_ANCESTORS = {"script", "style", "code", "pre", "textarea", "math", "svg"}

FORBIDDEN_UI = (
    "Search Book",
    "Search book",
    "Close search",
    "Close Search",
    "Dark Mode",
    "Light Mode",
    "Search term",
    "Logo image",
    "No correct answer specified",
    "True or False?",
    "Either:",
    "Incorrect:",
    "Correct:",
    'placeholder="Number"',
)

BUNDLE_UI_INVARIANTS = {
    "139.d758ae6538902b45.js": (
        ('e.setAttribute("aria-label","input area")', 0),
        ('e.setAttribute("aria-label","Kolom jawaban")', 1),
    ),
    "349.229775734b8c2564.js": (
        ('a.innerHTML="Incorrect drop zone for "+s.innerHTML', 0),
        ('a.innerHTML="Tempat penempatan yang salah untuk "+s.innerHTML', 1),
    ),
    "420.6e23e25f2afb52d8.js": (
        ('>or</span>{', 0),
        ('>atau</span>{', 2),
        ('`${i} blocks are missing here`', 0),
        ('`${i} block is missing here`', 0),
        ('`${i} blok belum ditempatkan di sini`', 1),
        ('`Satu blok belum ditempatkan di sini`', 1),
    ),
    "717.c3fd6d1dff2bb1f3.js": (
        ('this.timestamps=["Original"]', 0),
        ('this.timestamps=["Asli"]', 1),
        ('screenReaderLabel:"ActiveCode Editor"', 0),
        ('screenReaderLabel:"Editor ActiveCode"', 1),
        ('n.setAttribute("aria-label","History slider")', 0),
        ('n.setAttribute("aria-label","Penggeser riwayat")', 1),
        ('this.timestampP.textContent=`${s} - ${t+1} of ${o}`', 0),
        ('this.timestampP.textContent=`${s} - ${t+1} dari ${o}`', 1),
        ('this.timestampP.textContent=`${s} - ${i+1} of ${r}`', 0),
        ('this.timestampP.textContent=`${s} - ${i+1} dari ${r}`', 1),
        ('n.setAttribute("aria-label","CodeMirror Editor")', 0),
        ('n.setAttribute("aria-label","Editor CodeMirror")', 1),
        ('this.output.setAttribute("aria-label","Output")', 0),
        ('this.output.setAttribute("aria-label","Keluaran")', 1),
    ),
}

PRIVACY_PATTERNS = {
    "windows_user_path": re.compile(rb"(?i)[a-z]:(?:\\+|/+)+users(?:\\+|/+)+"),
    "local_file_uri": re.compile(rb"(?i)(?:file|vscode):///(?:[a-z]:|/home/|/users/)"),
    "github_token": re.compile(rb"(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,})"),
    "openai_token": re.compile(rb"\bsk-[A-Za-z0-9_-]{24,}"),
    "aws_access_key": re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "slack_token": re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{20,}"),
    "private_key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "bearer_token": re.compile(rb"(?i)\bauthorization\s*[:=]\s*[\"']?bearer\s+[A-Za-z0-9._~+/=-]{20,}"),
}
_operator_name = (os.environ.get("USERNAME") or os.environ.get("USER") or "").encode("utf-8")
if _operator_name:
    PRIVACY_PATTERNS["operator_name"] = re.compile(
        rb"(?i)\b" + re.escape(_operator_name) + rb"\b"
    )


class QAError(RuntimeError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def is_reparse(stat_result: os.stat_result) -> bool:
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(stat_result, "st_file_attributes", 0) & flag)


def regular_tree(root: Path) -> list[Path]:
    root = root.resolve(strict=True)
    root_stat = os.lstat(root)
    if is_reparse(root_stat):
        raise QAError(f"reader root is a reparse point: {root}")
    files: list[Path] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(directory)
        for name in list(dirnames):
            path = base / name
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or is_reparse(info):
                raise QAError(f"linked/reparse directory in reader: {rel(root, path)}")
            if not stat.S_ISDIR(info.st_mode):
                raise QAError(f"non-directory in directory set: {rel(root, path)}")
        for name in filenames:
            path = base / name
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or is_reparse(info) or not stat.S_ISREG(info.st_mode):
                raise QAError(f"nonregular file in reader: {rel(root, path)}")
            files.append(path)
    return sorted(files, key=lambda item: rel(root, item))


def finalizer_tree_digest(root: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    # Match the finalizer's native WindowsPath ordering exactly.
    for path in sorted(files):
        name = rel(root, path).encode("utf-8")
        data = path.read_bytes()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def canonical_manifest(root: Path, files: list[Path]) -> tuple[bytes, str]:
    rows = []
    for path in files:
        data = path.read_bytes()
        rows.append(f"{rel(root, path)}\t{len(data)}\t{sha256_bytes(data)}\n")
    payload = "".join(rows).encode("utf-8")
    return payload, sha256_bytes(payload)


def parse_html_files(
    root: Path, paths: list[Path]
) -> tuple[dict[str, etree._Element], dict[str, set[str]], dict[str, dict[str, int]]]:
    documents: dict[str, etree._Element] = {}
    ids: dict[str, set[str]] = {}
    duplicates: dict[str, dict[str, int]] = {}
    # libxml2's HTML4 vocabulary reports valid HTML5 elements (header, main,
    # article, etc.) as errors when recover=False.  Decode strictly, then use
    # its tolerant HTML tree builder for semantic closure checks.
    parser = html.HTMLParser(encoding="utf-8", recover=True)
    for path in paths:
        relative = rel(root, path)
        data = path.read_bytes()
        try:
            data.decode("utf-8", errors="strict")
            document = html.document_fromstring(data, parser=parser)
        except (UnicodeDecodeError, etree.ParserError) as exc:
            raise QAError(f"HTML parse failure in {relative}: {exc}") from exc
        values = [value for value in document.xpath("//*[@id]/@id") if value]
        duplicate = {value: count for value, count in Counter(values).items() if count > 1}
        if duplicate:
            duplicates[relative] = dict(sorted(duplicate.items()))
        documents[relative] = document
        ids[relative] = set(values) | set(document.xpath("//a[@name]/@name"))
    return documents, ids, duplicates


def normalize_local(source: str, raw_url: str) -> tuple[str | None, str | None]:
    raw_url = raw_url.strip()
    if not raw_url or raw_url.startswith("#"):
        return source, unquote(raw_url[1:]) if raw_url.startswith("#") else None
    parts = urlsplit(raw_url)
    if parts.scheme or parts.netloc:
        return None, None
    path = unquote(parts.path)
    if not path:
        return source, unquote(parts.fragment) if parts.fragment else None
    if "\\" in path or path.startswith("/"):
        raise QAError(f"nonportable local URL in {source}: {raw_url!r}")
    target = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
    if target == ".." or target.startswith("../"):
        raise QAError(f"local URL escapes reader root in {source}: {raw_url!r}")
    if target.endswith("/"):
        target += "index.html"
    return target, unquote(parts.fragment) if parts.fragment else None


def check_local_links(
    root: Path,
    files: list[Path],
    documents: dict[str, etree._Element],
    ids: dict[str, set[str]],
) -> dict[str, int]:
    file_set = {rel(root, path) for path in files}
    checked = 0
    fragments = 0
    externals = 0
    missing: list[str] = []

    def inspect(source: str, raw_url: str) -> None:
        nonlocal checked, fragments, externals
        if raw_url.startswith(("data:", "javascript:", "mailto:", "tel:", "blob:")):
            externals += 1
            return
        target, fragment = normalize_local(source, raw_url)
        if target is None:
            externals += 1
            return
        # PreTeXt knowls are fragments fetched from knowl/* and injected into
        # a root reader page.  Their links are deliberately written relative
        # to that host page rather than to the standalone knowl file URL.
        if target not in file_set and source.startswith("knowl/"):
            raw_path = unquote(urlsplit(raw_url).path)
            root_target = posixpath.normpath(raw_path)
            if root_target in file_set:
                target = root_target
        checked += 1
        if target not in file_set:
            missing.append(f"{source} -> {raw_url} (resolved {target})")
            return
        if fragment and target.endswith((".html", ".htm")):
            fragments += 1
            if fragment not in ids.get(target, set()):
                missing.append(f"{source} -> {raw_url} (missing fragment in {target})")

    for source, document in documents.items():
        for element in document.iter():
            for attribute in LOCAL_ATTRS:
                value = element.get(attribute)
                if value:
                    inspect(source, value)
            srcset = element.get("srcset")
            if srcset:
                for candidate in srcset.split(","):
                    value = candidate.strip().split()[0]
                    if value:
                        inspect(source, value)
            if element.tag == "object" and element.get("data"):
                inspect(source, element.get("data"))

    css_url = re.compile(r"url\(\s*([\"']?)(.*?)\1\s*\)", re.IGNORECASE)
    for path in files:
        if path.suffix.lower() != ".css":
            continue
        source = rel(root, path)
        text = path.read_text(encoding="utf-8", errors="strict")
        for match in css_url.finditer(text):
            value = match.group(2).strip()
            if value and not value.startswith("#"):
                inspect(source, value)

    if missing:
        raise QAError(f"broken local references ({len(missing)}): {missing[:8]}")
    return {"checked": checked, "fragments": fragments, "external_or_data": externals}


def check_document_metadata(documents: dict[str, etree._Element]) -> dict[str, int]:
    blank_titles: list[str] = []
    wrong_language: list[str] = []
    blank_alt: list[str] = []
    missing_alt: list[str] = []
    unlabeled_iframe: list[str] = []
    duplicate_aria_targets: list[str] = []
    knowl_blank_titles = 0
    image_count = 0
    iframe_count = 0
    buttons = 0
    for source, document in documents.items():
        roots = document.xpath("/html")
        if len(roots) != 1 or roots[0].get("lang") != "id-ID":
            wrong_language.append(source)
        titles = [" ".join(value.split()) for value in document.xpath("/html/head/title//text()")]
        if not " ".join(titles).strip():
            if source.startswith("knowl/"):
                knowl_blank_titles += 1
            else:
                blank_titles.append(source)
        id_set = {value for value in document.xpath("//*[@id]/@id") if value}
        for image in document.xpath("//img"):
            image_count += 1
            if image.get("alt") is None:
                missing_alt.append(f"{source}:{image.get('src', '')}")
            elif not image.get("alt", "").strip() and image.get("role") not in {"presentation", "none"}:
                blank_alt.append(f"{source}:{image.get('src', '')}")
        for iframe in document.xpath("//iframe"):
            if any(ancestor.tag == "textarea" for ancestor in iframe.iterancestors()):
                continue
            iframe_count += 1
            if not (iframe.get("title", "").strip() or iframe.get("aria-label", "").strip()):
                unlabeled_iframe.append(f"{source}:{iframe.get('src', '')}")
        for element in document.xpath("//*[@aria-labelledby or @aria-describedby or @aria-controls or @for]"):
            for attribute in ("aria-labelledby", "aria-describedby", "aria-controls", "for"):
                value = element.get(attribute)
                if not value:
                    continue
                for target in value.split():
                    if target not in id_set:
                        duplicate_aria_targets.append(f"{source}:{attribute}={target}")
        for button in document.xpath("//button"):
            buttons += 1
            accessible = " ".join(button.itertext()).strip() or button.get("aria-label", "").strip() or button.get("title", "").strip()
            if not accessible:
                duplicate_aria_targets.append(f"{source}:unlabelled-button")
    failures = {
        "wrong_language": wrong_language,
        "blank_titles": blank_titles,
        "missing_alt": missing_alt,
        "blank_alt": blank_alt,
        "unlabeled_iframe": unlabeled_iframe,
        "unresolved_aria_or_for": duplicate_aria_targets,
    }
    populated = {key: value for key, value in failures.items() if value}
    if populated:
        first_key = next(iter(populated))
        raise QAError(f"HTML metadata/accessibility failure {first_key}: {populated[first_key][:8]}")
    return {
        "images": image_count,
        "iframes": iframe_count,
        "buttons": buttons,
        "auxiliary_knowl_documents_without_titles": knowl_blank_titles,
    }


def check_runestone_components(documents: dict[str, etree._Element]) -> dict[str, object]:
    counts: Counter[str] = Counter()
    ids: set[str] = set()
    for document in documents.values():
        for element in document.xpath("//*[@data-component]"):
            component = element.get("data-component")
            if component in RUNESTONE_CLASSES:
                counts[component] += 1
                if element.get("id"):
                    ids.add(element.get("id"))
        for component in RUNESTONE_CLASSES:
            for element in document.xpath(
                f"//*[contains(concat(' ', normalize-space(@class), ' '), ' {component} ')]"
            ):
                if element.get("data-component") == component:
                    continue
                counts[component] += 1
                if element.get("id"):
                    ids.add(element.get("id"))
    if dict(counts) != EXPECTED_COMPONENTS or len(ids) != EXPECTED_COMPONENT_IDS:
        raise QAError(f"Runestone component drift: counts={dict(counts)}, ids={len(ids)}")
    return {"counts": dict(sorted(counts.items())), "unique_ids": len(ids)}


def check_webwork(root: Path, documents: dict[str, etree._Element]) -> dict[str, object]:
    representation = WEBWORK_REPRESENTATION
    if not representation.is_file():
        representation = root / "generated" / "webwork" / "webwork-representations.xml"
    rep_data = representation.read_bytes()
    rep_sha = sha256_bytes(rep_data)
    if rep_sha != EXPECTED_WEBWORK_REPRESENTATION_SHA256:
        raise QAError(f"WebWork representation hash drift: {rep_sha}")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
    tree = etree.fromstring(rep_data, parser=parser)
    reps = tree.xpath("./webwork-reps")
    if len(reps) != EXPECTED_WEBWORK_REPS:
        raise QAError(f"WebWork representation count drift: {len(reps)}")
    expected_by_id: dict[str, list[str]] = {}
    expected_files: set[str] = set()
    for rep in reps:
        ww_id = rep.get("ww-id")
        if not ww_id:
            raise QAError("WebWork representation without ww-id")
        sources = []
        for image in rep.xpath(".//*[local-name()='image']"):
            source = image.get("source")
            if source is None:
                source = next(
                    (value for name, value in image.attrib.items() if etree.QName(name).localname == "generated"),
                    None,
                )
            if not source:
                continue
            if source.startswith("webwork/images/"):
                source = source.split("webwork/images/", 1)[1]
            if not source.startswith("webwork-"):
                continue
            rendered = source if PurePosixPath(source).suffix else source + ".svg"
            sources.append(rendered)
            expected_files.add(rendered)
        if sources:
            expected_by_id[ww_id] = sources
    if sum(map(len, expected_by_id.values())) != EXPECTED_WEBWORK_IMAGE_REFERENCES:
        raise QAError(f"WebWork image-reference drift: {sum(map(len, expected_by_id.values()))}")

    actual_by_id: dict[str, list[list[str]]] = defaultdict(list)
    for document in documents.values():
        for wrapper in document.xpath("//*[@id and starts-with(@id, 'webwork-')]"):
            ww_id = wrapper.get("id")
            wrapper_sources = []
            for source in wrapper.xpath(".//img/@src"):
                marker = "generated/webwork/images/"
                if marker in source:
                    wrapper_sources.append(source.split(marker, 1)[1])
            if wrapper_sources:
                actual_by_id[ww_id].append(wrapper_sources)
    mismatches = {}
    for ww_id in sorted(set(expected_by_id) | set(actual_by_id)):
        expected = Counter(expected_by_id.get(ww_id, []))
        profiles = actual_by_id.get(ww_id, [])
        if not profiles or any(Counter(profile) != expected for profile in profiles):
            mismatches[ww_id] = {"expected": expected_by_id.get(ww_id, []), "actual": profiles}
    if mismatches:
        first = next(iter(mismatches.items()))
        raise QAError(f"WebWork HTML image mismatch: {first}")
    expected_66 = [
        "webwork-66-image-1.png",
        "webwork-66-image-2.png",
        "webwork-66-image-3.png",
        "webwork-66-image-4.png",
    ]
    if not actual_by_id.get("webwork-66") or any(
        profile != expected_66 for profile in actual_by_id["webwork-66"]
    ):
        raise QAError(f"WebWork 66 four-image closure failed: {actual_by_id.get('webwork-66')}")

    image_root = root / "generated" / "webwork" / "images"
    image_files = sorted(path for path in image_root.iterdir() if path.is_file())
    if len(image_files) != EXPECTED_WEBWORK_IMAGE_FILES:
        raise QAError(f"WebWork image-file count drift: {len(image_files)}")
    names = {path.name for path in image_files}
    required = set(expected_files)
    for source in expected_files:
        base = PurePosixPath(source)
        if base.suffix == ".svg":
            stem = base.name[:-4]
            required.update(f"{stem}.{suffix}" for suffix in ("tex", "pdf", "svg", "png"))
    if names != required:
        raise QAError(f"WebWork image-file set mismatch: missing={sorted(required-names)}, extra={sorted(names-required)}")
    for path in image_files:
        data = path.read_bytes()
        suffix = path.suffix.lower()
        if suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise QAError(f"invalid PNG signature: {path.name}")
        if suffix == ".pdf" and not data.startswith(b"%PDF-"):
            raise QAError(f"invalid PDF signature: {path.name}")
        if suffix == ".svg":
            etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    return {
        "representation_sha256": rep_sha,
        "representations": len(reps),
        "image_bearing_representations": len(expected_by_id),
        "image_references": sum(map(len, expected_by_id.values())),
        "image_files": len(image_files),
    }


def check_latex_images(root: Path, documents: dict[str, etree._Element]) -> dict[str, object]:
    output_root = root / "generated" / "latex-image"
    output_files = sorted(output_root.glob("*.svg"), key=lambda path: path.name)
    generated_root = GENERATED_LATEX_IMAGE if GENERATED_LATEX_IMAGE.is_dir() else output_root
    generated_files = sorted(generated_root.glob("*.svg"), key=lambda path: path.name)
    if len(output_files) != EXPECTED_LATEX_IMAGE_FILES or len(generated_files) != EXPECTED_LATEX_IMAGE_FILES:
        raise QAError(f"LaTeX-image count drift: output={len(output_files)}, generated={len(generated_files)}")
    output_names = {path.name for path in output_files}
    generated_names = {path.name for path in generated_files}
    references = {
        source.split("generated/latex-image/", 1)[1]
        for document in documents.values()
        for source in document.xpath("//img/@src")
        if "generated/latex-image/" in source
    }
    if output_names != generated_names or output_names != references:
        raise QAError(
            "LaTeX-image closure mismatch: "
            f"missing_output={sorted(references-output_names)[:5]}, "
            f"unreferenced_output={sorted(output_names-references)[:5]}, "
            f"generated_delta={sorted(output_names ^ generated_names)[:5]}"
        )
    byte_mismatch = []
    for output in output_files:
        generated = generated_root / output.name
        if output.read_bytes() != generated.read_bytes():
            byte_mismatch.append(output.name)
        etree.fromstring(output.read_bytes(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if byte_mismatch:
        raise QAError(f"LaTeX-image byte mismatch: {byte_mismatch[:5]}")
    manifest = b"".join(
        f"{path.name}\t{path.stat().st_size}\t{sha256_bytes(path.read_bytes())}\n".encode("utf-8")
        for path in output_files
    )
    return {"files": len(output_files), "manifest_sha256": sha256_bytes(manifest)}


def check_privacy_and_integrity(root: Path, files: list[Path]) -> dict[str, object]:
    privacy: list[tuple[str, str, int]] = []
    strong_secret: list[tuple[str, str, int]] = []
    gzip_files = []
    map_files = []
    appledouble = []
    for path in files:
        relative = rel(root, path)
        if path.suffix.lower() == ".gz":
            gzip_files.append(relative)
            try:
                gzip.decompress(path.read_bytes())
            except OSError as exc:
                raise QAError(f"invalid gzip file {relative}: {exc}") from exc
        if path.suffix.lower() == ".map" or relative.lower().endswith(".map.gz"):
            map_files.append(relative)
        if path.name.startswith("._"):
            appledouble.append(relative)
        data = path.read_bytes()
        for label, pattern in PRIVACY_PATTERNS.items():
            for match in pattern.finditer(data):
                if (
                    label == "windows_user_path"
                    or label == "local_file_uri"
                    or label == "operator_name"
                    or label == "workspace_name"
                ):
                    privacy.append((relative, label, match.start()))
                else:
                    strong_secret.append((relative, label, match.start()))
        if b"/home/" in data.lower() or b"/users/" in data.lower():
            if relative == SYNTHETIC_RUNTIME_PATH:
                if sha256_bytes(data) != SYNTHETIC_RUNTIME_HASH or data.lower().count(SYNTHETIC_RUNTIME_VALUE) != 2:
                    raise QAError("synthetic Emscripten path allowlist drift")
                remainder = data.lower().replace(SYNTHETIC_RUNTIME_VALUE, b"")
                if b"/home/" in remainder:
                    privacy.append((relative, "other_posix_home", 0))
            elif path.suffix.lower() in TEXT_EXTENSIONS:
                # GitHub API URLs containing /users/ are public web URLs, not local profiles.
                for match in re.finditer(rb"(?i)/home/[^/\s\"']+", data):
                    privacy.append((relative, "posix_home", match.start()))
    if gzip_files or map_files or appledouble or privacy or strong_secret:
        raise QAError(
            "public-artifact hygiene failure: "
            f"gzip={gzip_files[:3]}, maps={map_files[:3]}, appledouble={appledouble[:3]}, "
            f"privacy={privacy[:3]}, secrets={strong_secret[:3]}"
        )
    return {"gzip": 0, "source_maps": 0, "appledouble": 0, "privacy_findings": 0, "strong_secret_findings": 0}


def check_reader_language(documents: dict[str, etree._Element], files: list[Path]) -> dict[str, object]:
    forbidden: list[tuple[str, str]] = []
    candidates: list[tuple[str, str]] = []
    localized_number_placeholders = 0
    common_english = re.compile(
        r"\b(?:the|and|either|correct|incorrect|search|close|copy|embed|answer|solution|hint|submit|reset|feedback)\b",
        re.IGNORECASE,
    )
    for source, document in documents.items():
        raw = etree.tostring(document, encoding="unicode", method="html")
        localized_number_placeholders += raw.count('placeholder="Bilangan"')
        for phrase in FORBIDDEN_UI:
            if phrase in raw:
                forbidden.append((source, phrase))
        for text_node in document.xpath("//text()[normalize-space()]"):
            parent = text_node.getparent()
            if parent is None:
                continue
            if any(ancestor.tag in SKIP_TEXT_ANCESTORS for ancestor in [parent, *parent.iterancestors()] if isinstance(ancestor.tag, str)):
                continue
            if any(ancestor.get("aria-hidden") == "true" for ancestor in [parent, *parent.iterancestors()]):
                continue
            value = " ".join(str(text_node).split())
            if common_english.search(value):
                candidates.append((source, value[:240]))
    if forbidden:
        raise QAError(f"forbidden generated English UI remains: {forbidden[:8]}")
    if localized_number_placeholders != 5:
        raise QAError(
            "localized numeric-placeholder profile drift: "
            f"{localized_number_placeholders}"
        )

    # Runtime catalogue markers and localized hard-coded bundle strings are exact
    # release invariants; Node execution is performed separately during release QA.
    for name in (
        "49.ec404219b760dc60.js",
        "114.43a5d8dc2986fa22.js",
        "250.4dbd59dcd5d9b850.js",
        "497.ac2a38d7494b576a.js",
        "717.c3fd6d1dff2bb1f3.js",
    ):
        data = next(path for path in files if path.name == name).read_text(encoding="utf-8")
        if data.count("/*dmoi-id-catalog*/") != 1 or '"msg_activecode_run_code":"Jalankan"' not in data:
            raise QAError(f"Indonesian Runestone catalogue missing/drifted in {name}")
    for name, invariants in BUNDLE_UI_INVARIANTS.items():
        data = next(path for path in files if path.name == name).read_text(encoding="utf-8")
        for literal, expected in invariants:
            actual = data.count(literal)
            if actual != expected:
                raise QAError(
                    f"localized Runestone bundle invariant drift in {name}: "
                    f"expected {expected}, found {actual}: {literal!r}"
                )
    candidate_values = Counter(value for _, value in candidates)
    return {
        "forbidden_generated_ui": 0,
        "localized_number_placeholders": localized_number_placeholders,
        "localized_bundle_invariants": sum(map(len, BUNDLE_UI_INVARIANTS.values())),
        "english_candidate_nodes": candidates[:50],
        "english_candidate_count": len(candidates),
        "english_candidate_values": dict(candidate_values.most_common()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    files = regular_tree(root)
    total_bytes = sum(path.stat().st_size for path in files)
    if len(files) != EXPECTED_FILES or total_bytes != EXPECTED_BYTES:
        raise QAError(f"reader file/byte drift: files={len(files)}, bytes={total_bytes}")
    digest = finalizer_tree_digest(root, files)
    if digest != EXPECTED_TREE_DIGEST:
        raise QAError(f"reader tree digest drift: {digest}")
    manifest, manifest_sha = canonical_manifest(root, files)
    html_paths = [path for path in files if path.suffix.lower() == ".html"]
    if len(html_paths) != EXPECTED_HTML:
        raise QAError(f"HTML file-count drift: {len(html_paths)}")
    documents, ids, duplicate_ids = parse_html_files(root, html_paths)
    report = {
        "root": str(root),
        "files": len(files),
        "bytes": total_bytes,
        "html_files": len(html_paths),
        "tree_sha256": digest,
        "manifest_bytes": len(manifest),
        "manifest_sha256": manifest_sha,
        "duplicate_id_documents": len(duplicate_ids),
        "duplicate_id_values": sum(len(values) for values in duplicate_ids.values()),
        "local_links": check_local_links(root, files, documents, ids),
        "metadata_accessibility": check_document_metadata(documents),
        "runestone": check_runestone_components(documents),
        "webwork": check_webwork(root, documents),
        "latex_images": check_latex_images(root, documents),
        "public_hygiene": check_privacy_and_integrity(root, files),
        "language": check_reader_language(documents, files),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, QAError, UnicodeError, etree.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
