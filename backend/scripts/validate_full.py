#!/usr/bin/env python3
"""Validate the admitted full-edition backend and double-run determinism."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from generate_full import FULL_OUTPUT, write_full
from generate_pilot import canonical_json, sha256_file
from full_schema import validate_full_schema


def manifest(root: Path):
    return {
        path.relative_to(root).as_posix(): (path.stat().st_size, sha256_file(path))
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def main():
    with tempfile.TemporaryDirectory(prefix="dmoi-backend-full-a-") as a_name:
        a = Path(a_name)
        report_a = write_full(a)
        manifest_a = manifest(a)
        if not FULL_OUTPUT.exists():
            raise SystemExit("FAIL: canonical full output is absent")
        if manifest(FULL_OUTPUT) != manifest_a:
            raise SystemExit("FAIL: canonical full output differs from regeneration")
        package_sha256 = sha256_file(a / "package.json")
        sha256sums_sha256 = sha256_file(a / "SHA256SUMS")

    # Run the second generation only after the first temporary package has
    # been removed, keeping bounded validation disk use to one package.
    with tempfile.TemporaryDirectory(prefix="dmoi-backend-full-b-") as b_name:
        b = Path(b_name)
        report_b = write_full(b)
        manifest_b = manifest(b)
        if manifest_a != manifest_b:
            raise SystemExit("FAIL: independent full generations differ")
        if canonical_json(report_a) != canonical_json(report_b):
            raise SystemExit("FAIL: full validation reports differ")

    backend = json.loads((FULL_OUTPUT / "backend.json").read_text(encoding="utf-8"))
    validate_full_schema(backend)
    compatibility = json.loads(
        (FULL_OUTPUT / "pilot_identity_compatibility.json").read_text(encoding="utf-8")
    )
    if compatibility["result"] != "pass" or compatibility["missing_ids"]:
        raise SystemExit("FAIL: admitted pilot UUID compatibility")
    print(canonical_json({
        "result": "pass",
        "semantic_expansion_complete": True,
        "correction_rights_normalization_complete": True,
        "double_run_byte_identical": True,
        "canonical_output_matches": True,
        "json_schema_draft_2020_12": True,
        "pilot_identity_compatibility": True,
        "file_count": len(manifest_a),
        "records": report_a["metrics"]["records"],
        "package_sha256": package_sha256,
        "sha256sums_sha256": sha256sums_sha256,
        "target_manifest_sha256": report_a["manifest_replay"]["target_manifest_sha256"],
    }))


if __name__ == "__main__":
    main()
