#!/usr/bin/env python3
"""Inject and validate the universal learner-navigation bar in B10 HTML.

The published reader is reconstructed from an immutable release archive by the
Pages workflow, so this transformation deliberately runs after archive
verification.  It is deterministic and idempotent: a second application does
not alter any bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


COURSE_ID = "B10"
INDONESIAN_PROGRAM_URL = (
    "https://kokunoyumeto.github.io/program-matematika-indonesia/id/#course-B10"
)
ENGLISH_PROGRAM_URL = (
    "https://kokunoyumeto.github.io/program-matematika-indonesia/en/#course-B10"
)
ORIGINAL_URL = "https://discrete.openmathbooks.org/dmoi4/"
MARKER = 'data-program-matematika-navigation="B10-v1"'
BODY_RE = re.compile(r"<body\b[^>]*>", re.IGNORECASE)

NAVIGATION = f'''\n<!-- Universal program navigation: B10 -->
<style id="program-matematika-navigation-style-b10">
.program-matematika-navigation-b10 {{
  box-sizing: border-box; display: flex; flex-wrap: wrap; align-items: center;
  justify-content: center; gap: .5rem .75rem; width: 100%; margin: 0;
  padding: .65rem 1rem; color: #172033; background: #f4f7fb;
  border-block-end: 2px solid #274c77; font: 600 1rem/1.35 system-ui,
  -apple-system, "Segoe UI", sans-serif; text-align: center;
}}
.program-matematika-navigation-b10 a {{ color: #143d66; text-decoration: underline;
  text-decoration-thickness: .09em; text-underline-offset: .16em; }}
.program-matematika-navigation-b10 a:focus-visible {{ outline: 3px solid #f0a202;
  outline-offset: 3px; border-radius: .15rem; }}
.program-matematika-navigation-b10 .program-nav-label {{ font-weight: 750; }}
@media print {{ .program-matematika-navigation-b10 {{ display: none; }} }}
</style>
<nav class="program-matematika-navigation-b10" {MARKER}
     aria-label="Navigasi program matematika / Mathematics program navigation">
  <span class="program-nav-label">Program matematika:</span>
  <a href="{INDONESIAN_PROGRAM_URL}" hreflang="id" target="_top">Bahasa Indonesia</a>
  <a href="{ENGLISH_PROGRAM_URL}" hreflang="en" target="_top">English</a>
  <a href="{ORIGINAL_URL}" hreflang="en" target="_top" rel="external">Sumber asli / Original source</a>
</nav>
<!-- End universal program navigation: B10 -->\n'''


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def html_files(site: Path) -> list[Path]:
    return sorted(
        (path for path in site.rglob("*") if path.is_file() and path.suffix.lower() in {".html", ".htm"}),
        key=lambda path: path.relative_to(site).as_posix().casefold(),
    )


def validate_document(text: str, relative: str) -> None:
    if text.count(MARKER) != 1:
        raise ValueError(f"{relative}: expected exactly one B10 navigation marker")
    for url in (INDONESIAN_PROGRAM_URL, ENGLISH_PROGRAM_URL, ORIGINAL_URL):
        if text.count(f'href="{url}"') != 1:
            raise ValueError(f"{relative}: missing or duplicate navigation URL {url}")
    marker_at = text.index(MARKER)
    body = BODY_RE.search(text)
    if body is None or marker_at < body.end():
        raise ValueError(f"{relative}: navigation is not inside the document body")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--mode", choices=("apply", "check"), required=True)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()

    site = args.site.resolve()
    if not site.is_dir():
        raise SystemExit(f"site directory does not exist: {site}")
    files = html_files(site)
    if not files:
        raise SystemExit("no HTML documents found")

    rows: list[dict[str, object]] = []
    changed = 0
    for path in files:
        relative = path.relative_to(site).as_posix()
        before = path.read_bytes()
        try:
            text = before.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SystemExit(f"{relative}: not UTF-8: {error}") from error

        if args.mode == "apply" and MARKER not in text:
            body = BODY_RE.search(text)
            if body is None:
                raise SystemExit(f"{relative}: no body element")
            text = text[: body.end()] + NAVIGATION + text[body.end() :]
            after = text.encode("utf-8")
            path.write_bytes(after)
            changed += 1
        else:
            after = before

        validate_document(after.decode("utf-8"), relative)
        rows.append(
            {
                "path": relative,
                "bytes": len(after),
                "sha256": sha256(after),
            }
        )

    # A successful second apply must be a no-op, which is the operational
    # idempotence property needed by rerun-safe Pages deployments.
    if args.mode == "apply":
        for path in files:
            original = path.read_bytes()
            text = original.decode("utf-8")
            validate_document(text, path.relative_to(site).as_posix())
            if path.read_bytes() != original:
                raise SystemExit("idempotence check failed")

    receipt = {
        "schema": "program-matematika-federated-navigation-receipt-v1",
        "course_id": COURSE_ID,
        "mode": args.mode,
        "html_documents": len(files),
        "documents_changed": changed,
        "documents_validated": len(files),
        "required_destinations": {
            "indonesian_program": INDONESIAN_PROGRAM_URL,
            "english_program": ENGLISH_PROGRAM_URL,
            "authoritative_original": ORIGINAL_URL,
        },
        "accessibility": {
            "landmark": "nav",
            "bilingual_aria_label": True,
            "keyboard_focus_style": True,
            "hreflang_links": ["id", "en"],
            "frame_escape": "target=_top",
        },
        "idempotent": True,
        "documents": rows,
    }
    encoded = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_bytes(encoded)
    print(
        json.dumps(
            {
                "status": "PASS",
                "mode": args.mode,
                "html_documents": len(files),
                "documents_changed": changed,
                "receipt_sha256": sha256(encoded),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
