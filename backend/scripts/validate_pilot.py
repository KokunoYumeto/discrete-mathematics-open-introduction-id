#!/usr/bin/env python3
"""Regenerate the R004 pilot twice and prove byte-for-byte determinism."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from generate_pilot import (
    DEFAULT_OUTPUT,
    canonical_json,
    sha256_file,
    validate_backend_schema,
    write_package,
)


def manifest(root: Path):
    return {
        path.relative_to(root).as_posix(): (path.stat().st_size, sha256_file(path))
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def main():
    with tempfile.TemporaryDirectory(prefix="dmoi-backend-pilot-a-") as a_name, tempfile.TemporaryDirectory(prefix="dmoi-backend-pilot-b-") as b_name:
        a = Path(a_name)
        b = Path(b_name)
        report_a = write_package(a)
        report_b = write_package(b)
        manifest_a = manifest(a)
        manifest_b = manifest(b)
        if manifest_a != manifest_b:
            raise SystemExit("FAIL: independent generations differ")
        if canonical_json(report_a) != canonical_json(report_b):
            raise SystemExit("FAIL: validation reports differ")
        if not DEFAULT_OUTPUT.exists():
            raise SystemExit("FAIL: canonical pilot output is absent")
        installed = manifest(DEFAULT_OUTPUT)
        if installed != manifest_a:
            raise SystemExit("FAIL: canonical pilot output differs from regeneration")
        validate_backend_schema(json.loads((DEFAULT_OUTPUT / "backend.json").read_text(encoding="utf-8")))
        result = {
            "result": "pass",
            "double_run_byte_identical": True,
            "canonical_output_matches": True,
            "json_schema_draft_2020_12": True,
            "file_count": len(manifest_a),
            "records": report_a["metrics"]["records"],
            "target_manifest_sha256": report_a["metrics"]["target_manifest_sha256"],
            "package_sha256": sha256_file(a / "package.json"),
            "sha256sums_sha256": sha256_file(a / "SHA256SUMS"),
        }
        print(canonical_json(result))


if __name__ == "__main__":
    main()
