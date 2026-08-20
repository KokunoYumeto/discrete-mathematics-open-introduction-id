#!/usr/bin/env python3
"""Deterministic reader-change evidence loader for the DMOI4 backend.

The normalized TSV is a lossless evidence surface.  It is deliberately kept
separate from the narrower core ``correction`` entity: each evidence row states
its intended backend disposition, and unresolved historical claims remain
unresolved instead of receiving invented source paths or segment identities.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path


BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", Path(__file__).resolve().parents[1])
).resolve()
MANIFEST_ROOT = BACKEND_ROOT / "manifests"
CORRECTION_MAP = MANIFEST_ROOT / "correction_normalization_map.tsv"
RIGHTS_RULES = MANIFEST_ROOT / "rights_assignment_rules.tsv"
RECEIPT = MANIFEST_ROOT / "correction_rights_receipt.json"
PAIR_MANIFEST = MANIFEST_ROOT / "authority_target_pairs.tsv"

CORRECTION_MAP_SHA256 = (
    "9a41217035214e6a519b409d36237f2561d911ba28b363ea27c59fba18e5860f"
)
RIGHTS_RULES_SHA256 = (
    "c0e9752e8cdb75c2a4f184ac1de99427ee160c43f54abc5e4b9ffa454a31819c"
)
RECEIPT_SHA256 = (
    "310a651e41a2ee57fe029442b4413ac220a89ea024a99a15cc640a91cdddde7a"
)

CORRECTION_COLUMNS = [
    "record_id", "checkpoint", "kind", "backend_disposition", "status",
    "target_path", "authority_path", "unit_locator", "segment_locator",
    "placeholder_candidate", "source_payload", "target_payload",
    "occurrence_count", "authority_file_sha256", "target_file_sha256",
    "evidence", "notes",
]

EXPECTED_DISPOSITIONS = {
    "correction_record": 72,
    "accessibility_record": 18,
    "localization_override": 15,
    "gap_only": 8,
    "qa_event_only": 1,
}

EXPECTED_STATUSES = {
    "bound_exact": 76,
    "bound_file_scope": 5,
    "target_addition_exact": 16,
    "target_addition_bound_file": 1,
    "partially_bound": 1,
    "unresolved_segment_binding": 3,
    "unresolved_file_binding": 12,
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _pair_rows() -> dict[str, dict[str, str]]:
    fields = [
        "target_relative_path", "parse_mode", "target_bytes", "target_sha256",
        "authority_locator", "authority_bytes", "authority_sha256",
        "component", "official_repo_path",
    ]
    rows: dict[str, dict[str, str]] = {}
    with PAIR_MANIFEST.open("r", encoding="utf-8", newline="") as handle:
        for values in csv.reader(handle, delimiter="\t"):
            if len(values) != len(fields):
                raise ValueError("malformed authority/target pair row")
            row = dict(zip(fields, values))
            target = row["target_relative_path"]
            if target in rows:
                raise ValueError(f"duplicate pair target: {target}")
            rows[target] = row
    return rows


def validate_change_manifests() -> dict:
    exact_hashes = {
        CORRECTION_MAP: CORRECTION_MAP_SHA256,
        RIGHTS_RULES: RIGHTS_RULES_SHA256,
        RECEIPT: RECEIPT_SHA256,
    }
    for path, expected in exact_hashes.items():
        actual = sha256_file(path)
        if actual != expected:
            raise ValueError(f"manifest drift: {path.name}: {actual}")

    rows = _read_tsv(CORRECTION_MAP)
    if len(rows) != 114:
        raise ValueError(f"correction row count is {len(rows)}, expected 114")
    if list(rows[0]) != CORRECTION_COLUMNS:
        raise ValueError("correction map column order drift")
    expected_ids = [f"DMD-ID-CORR-{number:04d}" for number in range(1, 115)]
    actual_ids = [row["record_id"] for row in rows]
    if actual_ids != expected_ids:
        raise ValueError("correction map IDs are not exact sequential identities")

    dispositions = Counter(row["backend_disposition"] for row in rows)
    statuses = Counter(row["status"] for row in rows)
    if dict(dispositions) != EXPECTED_DISPOSITIONS:
        raise ValueError(f"disposition count drift: {dict(dispositions)}")
    if dict(statuses) != EXPECTED_STATUSES:
        raise ValueError(f"binding-status count drift: {dict(statuses)}")

    pairs = _pair_rows()
    hash_bound = 0
    unresolved = 0
    for row in rows:
        authority_hash = row["authority_file_sha256"]
        target_hash = row["target_file_sha256"]
        if not authority_hash and not target_hash:
            unresolved += 1
            if row["status"] not in {"unresolved_file_binding", "partially_bound"}:
                raise ValueError(f"unexpected blank hashes: {row['record_id']}")
            continue
        if not authority_hash or not target_hash:
            raise ValueError(f"one-sided file hash: {row['record_id']}")
        pair = pairs.get(row["target_path"])
        if pair is None:
            raise ValueError(f"hash-bound target absent from pair manifest: {row['record_id']}")
        if pair["authority_sha256"] != authority_hash:
            raise ValueError(f"authority hash mismatch: {row['record_id']}")
        if pair["target_sha256"] != target_hash:
            raise ValueError(f"target hash mismatch: {row['record_id']}")
        hash_bound += 1
    if (hash_bound, unresolved) != (101, 13):
        raise ValueError(f"binding totals are {(hash_bound, unresolved)}, expected (101, 13)")

    rights_rows = _read_tsv(RIGHTS_RULES)
    if len(rights_rows) != 7 or len(set(row["rule_id"] for row in rights_rows)) != 7:
        raise ValueError("rights-rule count or identity drift")

    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    map_receipt = receipt["normalization_map"]
    rights_receipt = receipt["rights_rules"]
    if (
        map_receipt["rows"] != 114
        or map_receipt["sha256"] != CORRECTION_MAP_SHA256
        or map_receipt["backend_disposition_rows"] != EXPECTED_DISPOSITIONS
        or map_receipt["status_rows"] != EXPECTED_STATUSES
        or rights_receipt["rows"] != 7
        or rights_receipt["sha256"] != RIGHTS_RULES_SHA256
    ):
        raise ValueError("correction/rights receipt does not replay")

    return {
        "result": "pass",
        "correction_rows": rows,
        "rights_rows": rights_rows,
        "dispositions": dict(dispositions),
        "statuses": dict(statuses),
        "hash_bound_rows": hash_bound,
        "unresolved_or_partial_rows": unresolved,
        "correction_map_sha256": CORRECTION_MAP_SHA256,
        "rights_rules_sha256": RIGHTS_RULES_SHA256,
        "receipt_sha256": RECEIPT_SHA256,
    }


def change_evidence_fields(row: dict[str, str]) -> dict:
    """Return the lossless typed payload for one backend change-evidence row."""
    return {
        "source_record_id": row["record_id"],
        "checkpoint": row["checkpoint"],
        "change_kind": row["kind"],
        "backend_disposition": row["backend_disposition"],
        "binding_status": row["status"],
        "target_path": row["target_path"],
        "authority_path": row["authority_path"],
        "unit_locator": row["unit_locator"],
        "segment_locator": row["segment_locator"],
        "placeholder_candidate": row["placeholder_candidate"],
        "source_payload_evidence": row["source_payload"],
        "target_payload_evidence": row["target_payload"],
        "occurrence_count_evidence": row["occurrence_count"],
        "authority_file_sha256": row["authority_file_sha256"] or None,
        "target_file_sha256": row["target_file_sha256"] or None,
        "evidence_locator": row["evidence"],
        "notes": row["notes"],
    }


if __name__ == "__main__":
    result = validate_change_manifests()
    print(json.dumps({
        key: value for key, value in result.items()
        if key not in {"correction_rows", "rights_rows"}
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
