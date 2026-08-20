#!/usr/bin/env python3
"""Additive schema envelope for the complete DMOI4 backend.

The admitted pilot keeps its embedded v0.1 schema and bytes unchanged.  The
complete package extends that schema with lossless correction-claim/binding and
rights-rule/member records.  Core pilot record shapes remain valid.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", Path(__file__).resolve().parents[1])
).resolve()
BASE_SCHEMA_PATH = BACKEND_ROOT / "schema" / "backend.schema.json"
FULL_SCHEMA_ID = "urn:math-modular-backend:schema:dmoi4-full:0.1.0"

FULL_EXTRA_TABLES = [
    "correction_claims",
    "correction_bindings",
    "rights_rules",
    "rights_rule_members",
]

FULL_EXTRA_RECORD_TYPES = {
    "correction_claims": "correction_claim",
    "correction_bindings": "correction_binding",
    "rights_rules": "rights_rule",
    "rights_rule_members": "rights_rule_member",
}

UUID_PATTERN = (
    r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-"
    r"[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
SHA256_PATTERN = r"^[0-9a-f]{64}$"


def _nullable(schema: dict) -> dict:
    return {"oneOf": [schema, {"type": "null"}]}


def _common_properties(base: dict, record_type: str) -> dict:
    source = base["$defs"]["correction_record"]["properties"]
    common_names = [
        "id", "stable_key", "status", "recorded_at", "schema_name",
        "schema_version", "supersedes_id", "workflow_id",
    ]
    properties = {name: copy.deepcopy(source[name]) for name in common_names}
    properties["record_type"] = {"const": record_type}
    return properties


def _record_schema(base: dict, record_type: str, fields: dict) -> dict:
    properties = _common_properties(base, record_type)
    properties.update(fields)
    required = sorted(properties)
    return {
        "type": "object",
        "required": required,
        "properties": properties,
        "additionalProperties": False,
    }


def build_full_schema() -> dict:
    base = json.loads(BASE_SCHEMA_PATH.read_text(encoding="utf-8"))
    schema = copy.deepcopy(base)
    schema["$id"] = FULL_SCHEMA_ID
    schema["title"] = (
        "Locale-neutral modular mathematics backend package — DMOI4 full envelope"
    )
    schema["properties"]["$schema"] = {
        "const": "schema/backend-full.schema.json"
    }

    string = {"type": "string"}
    nonempty = {"type": "string", "minLength": 1}
    uuid = {"type": "string", "pattern": UUID_PATTERN}
    sha = {"type": "string", "pattern": SHA256_PATTERN}

    schema["$defs"]["correction_claim_record"] = _record_schema(
        base,
        "correction_claim",
        {
            "source_record_id": {
                "type": "string", "pattern": r"^DMD-ID-CORR-[0-9]{4}$"
            },
            "checkpoint": {"type": "string", "pattern": r"^CP000[1-7]$"},
            "change_kind": nonempty,
            "backend_disposition": {
                "enum": [
                    "correction_record", "accessibility_record",
                    "localization_override", "gap_only", "qa_event_only",
                ]
            },
            "binding_status": {
                "enum": [
                    "bound_exact", "bound_file_scope",
                    "target_addition_exact", "target_addition_bound_file",
                    "partially_bound", "unresolved_segment_binding",
                    "unresolved_file_binding",
                ]
            },
            "target_path": nonempty,
            "authority_path": nonempty,
            "unit_locator": string,
            "segment_locator": string,
            "placeholder_candidate": nonempty,
            "source_payload_evidence": string,
            "target_payload_evidence": string,
            "occurrence_count_evidence": nonempty,
            "authority_file_sha256": _nullable(sha),
            "target_file_sha256": _nullable(sha),
            "evidence_locator": nonempty,
            "notes": string,
            "manifest_path": {"const": "repo/backend/manifests/correction_normalization_map.tsv"},
            "manifest_sha256": {"const": "9a41217035214e6a519b409d36237f2561d911ba28b363ea27c59fba18e5860f"},
            "manifest_row_sha256": sha,
            "affected_id": _nullable(uuid),
            "operational_entity_id": _nullable(uuid),
        },
    )

    schema["$defs"]["correction_binding_record"] = _record_schema(
        base,
        "correction_binding",
        {
            "claim_id": uuid,
            "ordinal": {"type": "integer", "minimum": 1},
            "authority_file_revision_id": _nullable(uuid),
            "target_file_revision_id": _nullable(uuid),
            "source_entity_id": _nullable(uuid),
            "target_entity_id": _nullable(uuid),
            "operational_correction_id": _nullable(uuid),
            "binding_scope": {
                "enum": ["file", "segment", "aggregate", "unresolved"]
            },
            "binding_status": nonempty,
            "source_locator": string,
            "target_locator": string,
            "original_payload_sha256": _nullable(sha),
            "replacement_payload_sha256": _nullable(sha),
            "payload_hash_basis": nonempty,
            "occurrence_qualifier": nonempty,
        },
    )

    schema["$defs"]["rights_rule_record"] = _record_schema(
        base,
        "rights_rule",
        {
            "source_rule_id": {
                "type": "string", "pattern": r"^DMD-ID-RULE-RIGHTS-[0-9]{4}$"
            },
            "member_selector": nonempty,
            "member_count_evidence": nonempty,
            "rights_basis": nonempty,
            "effective_license_or_notice": nonempty,
            "assignment_action": nonempty,
            "exceptions_and_precedence": nonempty,
            "evidence_locator": nonempty,
            "manifest_path": {"const": "repo/backend/manifests/rights_assignment_rules.tsv"},
            "manifest_sha256": {"const": "c0e9752e8cdb75c2a4f184ac1de99427ee160c43f54abc5e4b9ffa454a31819c"},
        },
    )

    schema["$defs"]["rights_rule_member_record"] = _record_schema(
        base,
        "rights_rule_member",
        {
            "rights_rule_id": uuid,
            "target_id": uuid,
            "controlling_rights_id": _nullable(uuid),
            "ordinal": {"type": "integer", "minimum": 1},
            "membership_kind": nonempty,
            "selector_match": nonempty,
            "component_attribution": string,
            "component_notice_sha256": _nullable(sha),
            "license_resolution": nonempty,
            "evidence_locator": nonempty,
        },
    )

    tables = schema["properties"]["tables"]
    for table_name in FULL_EXTRA_TABLES:
        tables["required"].append(table_name)
        tables["properties"][table_name] = {
            "type": "array",
            "minItems": 1,
            "items": {"$ref": f"#/$defs/{FULL_EXTRA_RECORD_TYPES[table_name]}_record"},
        }
    tables["required"] = sorted(tables["required"])

    # Full-course context can carry the controlling curriculum facts while the
    # pilot's smaller course record remains valid.
    course = schema["$defs"]["course_record"]["properties"]
    course.update({
        "title": {"type": "string"},
        "stage": {"type": "string"},
        "prerequisite_course_keys": {
            "type": "array", "items": {"type": "string"}, "uniqueItems": True
        },
        "resource_keys": {
            "type": "array", "items": {"type": "string"}, "uniqueItems": True
        },
        "scope": {"type": "string"},
        "outcome": {"type": "string"},
        "curriculum_source_locator": {"type": "string"},
        "curriculum_source_sha256": _nullable(sha),
    })

    # Operational corrections in the complete package may point back to the
    # lossless normalized claim and must state whether their payload hashes bind
    # a canonical segment, protected fragment, or whole file revision.
    correction = schema["$defs"]["correction_record"]["properties"]
    correction.update({
        "source_claim_id": _nullable(uuid),
        "source_record_id": _nullable({
            "type": "string", "pattern": r"^DMD-ID-CORR-[0-9]{4}$"
        }),
        "binding_status": _nullable({"type": "string"}),
        "payload_hash_basis": _nullable({"type": "string"}),
    })
    return schema


def validate_full_schema(instance: dict) -> None:
    """Validate one full backend against the additive Draft 2020-12 schema."""

    schema = build_full_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(
        validator.iter_errors(instance), key=lambda error: list(error.absolute_path)
    )
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "<root>"
        raise ValueError(
            f"full JSON Schema validation failed at {location}: {first.message}"
        )


if __name__ == "__main__":
    print(json.dumps(build_full_schema(), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
