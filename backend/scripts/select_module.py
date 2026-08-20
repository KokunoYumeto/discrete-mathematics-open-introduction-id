#!/usr/bin/env python3
"""Select a deterministic dependency-closed module from the admitted backend.

This sidecar reads only ``full/dmoi4-id``.  It never parses reader source,
invokes a build, uses Git/network access, or mutates the admitted package.
Selections may be written only below this backend's ``selections`` directory;
``--check`` performs two in-memory representative selections and exact byte
comparison.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from collections import defaultdict, deque
from pathlib import Path

from full_schema import validate_full_schema
from generate_full import (
    FULL_OUTPUT,
    FULL_RECORD_TYPE,
    FULL_REFERENCE_FIELDS,
    FULL_TABLE_ORDER,
)
from generate_pilot import canonical_json, make_urn, sha256_bytes, sha256_file


SELECTION_ROOT = FULL_OUTPUT.parents[1] / "selections"
SELECTION_SCHEMA = "dmoi4-module-selection-v1"
MANIFEST_SCHEMA = "dmoi4-module-selection-manifest-v1"
APPARATUS_RELATIONS = {
    "has_hint", "has_answer", "has_solution", "interactive_for",
}
CORRECTION_RELATIONS = {
    "corrects", "realizes_correction_claim",
    "documents_accessibility_change", "documents_qa_event",
}
OUTGOING_DEPENDENCIES = {
    "uses_asset", "uses_external_service_context", "expresses_concept",
}


def _load_backend() -> tuple[dict, dict]:
    backend_path = FULL_OUTPUT / "backend.json"
    report_path = FULL_OUTPUT / "validation_report.json"
    if not backend_path.is_file() or not report_path.is_file():
        raise ValueError("admitted full backend/report is absent")
    backend = json.loads(backend_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("result") != "pass":
        raise ValueError("full backend validation report is not admitted PASS")
    if report.get("completion", {}).get("full_backend_admission") != "complete":
        raise ValueError("full backend admission is not complete")
    validate_full_schema(backend)
    expected_tables = set(FULL_TABLE_ORDER)
    actual_tables = set(backend.get("tables", {}))
    if actual_tables != expected_tables:
        raise ValueError(
            f"full table set drift: missing={sorted(expected_tables - actual_tables)}, "
            f"extra={sorted(actual_tables - expected_tables)}"
        )
    return backend, report


def _verify_admitted_files() -> dict:
    sums_path = FULL_OUTPUT / "SHA256SUMS"
    if not sums_path.is_file():
        raise ValueError("admitted SHA256SUMS is absent")
    listed = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        digest, relative = line.split("  ", 1)
        if relative in listed:
            raise ValueError(f"duplicate SHA256SUMS member: {relative}")
        path = FULL_OUTPUT / relative
        if not path.is_file() or sha256_file(path) != digest:
            raise ValueError(f"admitted package member mismatch: {relative}")
        listed[relative] = digest
    required = {
        "backend.json", "records.jsonl", "validation_report.json",
        "package.json", "schema/backend-full.schema.json",
    }
    if not required.issubset(listed):
        raise ValueError(f"admitted checksums omit {sorted(required - set(listed))}")
    return {
        "backend_sha256": listed["backend.json"],
        "package_sha256": listed["package.json"],
        "validation_report_sha256": listed["validation_report.json"],
        "sha256sums_sha256": sha256_file(sums_path),
        "verified_members": len(listed),
    }


def _indexes(backend: dict) -> dict:
    tables = backend["tables"]
    id_to_record = {}
    for table_name in FULL_TABLE_ORDER:
        for row in tables[table_name]:
            if row["id"] in id_to_record:
                raise ValueError(f"duplicate admitted ID: {row['id']}")
            if row["record_type"] != FULL_RECORD_TYPE[table_name]:
                raise ValueError(f"record/table mismatch in {table_name}")
            id_to_record[row["id"]] = (table_name, row)

    def by(field, table_name):
        result = defaultdict(list)
        for row in tables[table_name]:
            value = row.get(field)
            if value is not None:
                result[value].append(row["id"])
        return result

    return {
        "id": id_to_record,
        "alias_value": by("value", "aliases"),
        "aliases_by_entity": by("entity_id", "aliases"),
        "occurrences_by_unit": by("unit_id", "occurrences"),
        "segments_by_unit": by("unit_id", "segments"),
        "variants_by_segment": by("segment_id", "segment_variants"),
        "placeholders_by_segment": by("segment_id", "placeholders"),
        "terms_by_concept": by("concept_id", "terms"),
        "term_variants_by_term": by("term_id", "term_variants"),
        "asset_revisions_by_asset": by("asset_id", "asset_revisions"),
        "accessibility_by_target": by("target_id", "accessibility"),
        "revisions_by_file": by("file_id", "file_revisions"),
        "bindings_by_claim": by("claim_id", "correction_bindings"),
        "members_by_artifact": by("artifact_id", "artifact_members"),
        "relations": tables["relations"],
    }


def _resolve_unit(query: str, alias_scheme: str | None, indexes: dict) -> dict:
    id_index = indexes["id"]
    direct = id_index.get(query)
    if direct:
        table_name, row = direct
        if table_name == "units":
            return row
        if table_name == "aliases":
            target = id_index.get(row["entity_id"])
            if target and target[0] == "units":
                return target[1]
        raise ValueError(f"ID resolves to {table_name}, not a unit or unit alias")

    aliases = []
    for alias_id in indexes["alias_value"].get(query, []):
        alias = id_index[alias_id][1]
        if alias_scheme is None or alias["scheme"] == alias_scheme:
            target = id_index.get(alias["entity_id"])
            if target and target[0] == "units":
                aliases.append((alias, target[1]))
    entity_ids = sorted({unit["id"] for _, unit in aliases})
    if not entity_ids:
        qualifier = f" with scheme {alias_scheme!r}" if alias_scheme else ""
        raise ValueError(f"no unit or alias {query!r}{qualifier}")
    if len(entity_ids) != 1:
        evidence = sorted(
            (alias["scheme"], alias["scope"], unit["id"])
            for alias, unit in aliases
        )
        raise ValueError(f"ambiguous alias {query!r}: {evidence}")
    return indexes["id"][entity_ids[0]][1]


def _unit_expansion(
    root_unit_id: str,
    tables: dict,
    ancestors: str,
    descendants: str,
    xrefs: str,
) -> tuple[set[str], set[str]]:
    contains_parent = defaultdict(set)
    contains_children = defaultdict(set)
    apparatus = []
    xref_rows = []
    for relation in tables["relations"]:
        relation_type = relation["relation_type"]
        if relation_type == "contains":
            contains_children[relation["from_id"]].add(relation["to_id"])
            contains_parent[relation["to_id"]].add(relation["from_id"])
        elif relation_type in APPARATUS_RELATIONS:
            apparatus.append(relation)
        elif relation_type == "xref":
            xref_rows.append(relation)

    primary = {root_unit_id}
    if descendants == "all":
        queue = deque([root_unit_id])
        while queue:
            current = queue.popleft()
            for child in sorted(contains_children[current]):
                if child not in primary:
                    primary.add(child)
                    queue.append(child)

    # Apparatus is inseparable from its owner in either selection direction.
    changed = True
    while changed:
        changed = False
        for relation in apparatus:
            if relation["from_id"] in primary or relation["to_id"] in primary:
                before = len(primary)
                primary.update((relation["from_id"], relation["to_id"]))
                changed |= len(primary) != before

    if xrefs == "include":
        # Include transitive xref targets, but do not expand their descendants;
        # this avoids turning an ancestor root into an accidental whole-book request.
        changed = True
        while changed:
            changed = False
            for relation in xref_rows:
                if relation["from_id"] in primary and relation["to_id"] not in primary:
                    primary.add(relation["to_id"])
                    changed = True
            for relation in apparatus:
                if relation["from_id"] in primary or relation["to_id"] in primary:
                    before = len(primary)
                    primary.update((relation["from_id"], relation["to_id"]))
                    changed |= len(primary) != before

    content_units = set(primary)
    ancestor_units = set()
    if ancestors == "all":
        queue = deque(sorted(primary))
        while queue:
            current = queue.popleft()
            for parent in sorted(contains_parent[current]):
                if parent not in content_units:
                    content_units.add(parent)
                    ancestor_units.add(parent)
                    queue.append(parent)
    return content_units, ancestor_units


def _external_stub(stubs: dict, record_id: str, id_index: dict,
                   reason: str, witness_id: str, reference_field: str) -> None:
    target = id_index.get(record_id)
    if target is None:
        raise ValueError(f"stub target is absent from admitted backend: {record_id}")
    table_name, row = target
    entry = stubs.setdefault(record_id, {
        "id": record_id,
        "record_type": row["record_type"],
        "source_table": table_name,
        "stable_key": row["stable_key"],
        "reason": reason,
        "references": set(),
    })
    if entry["reason"] != reason:
        entry["reason"] = ";".join(sorted({entry["reason"], reason}))
    entry["references"].add((witness_id, reference_field))


def _selected_paths(selected: set[str], id_index: dict) -> set[str]:
    paths = set()
    for record_id in selected:
        table_name, row = id_index[record_id]
        if table_name == "files":
            paths.add(row["canonical_path"])
        elif table_name == "file_revisions":
            actual = row["actual_path"]
            paths.add(actual)
            paths.add(actual.removeprefix("repo/"))
    return paths


def build_selection(
    backend: dict,
    report: dict,
    source_receipt: dict,
    query: str,
    alias_scheme: str | None,
    ancestors: str,
    descendants: str,
    xrefs: str,
) -> dict:
    tables = backend["tables"]
    indexes = _indexes(backend)
    id_index = indexes["id"]
    root_unit = _resolve_unit(query, alias_scheme, indexes)
    content_units, ancestor_units = _unit_expansion(
        root_unit["id"], tables, ancestors, descendants, xrefs
    )
    if any(id_index[unit_id][0] != "units" for unit_id in content_units):
        raise ValueError("semantic expansion reached a non-unit")

    selected = set(content_units)
    dependency_unit_ids = set(content_units) - set(ancestor_units)
    dependency_unit_ids.add(root_unit["id"])
    hard_dependency_files = set()
    stubs = {}

    # A selected DMOI unit belongs to curriculum course B10. Its exact A30
    # prerequisite and program are admitted records and are pulled below by
    # the typed prerequisite/course rules; no in-book prerequisites are made.
    b10_courses = [
        row for row in tables["courses"] if row["course_key"] == "B10"
    ]
    if len(b10_courses) != 1:
        raise ValueError("admitted backend must contain exactly one B10 course")
    selected.add(b10_courses[0]["id"])

    def add(*record_ids) -> bool:
        before = len(selected)
        for record_id in record_ids:
            if record_id is None:
                continue
            if record_id not in id_index:
                raise ValueError(f"referenced ID absent from admitted backend: {record_id}")
            selected.add(record_id)
        return len(selected) != before

    # Repeatedly apply typed dependency rules. All additions are admitted rows;
    # the selector never rewrites a record to make closure appear valid.
    changed = True
    while changed:
        changed = False
        snapshot = sorted(selected)
        for record_id in snapshot:
            table_name, row = id_index[record_id]
            if table_name == "units":
                changed |= add(*indexes["aliases_by_entity"].get(record_id, []))
                changed |= add(*indexes["occurrences_by_unit"].get(record_id, []))
                if record_id in content_units:
                    changed |= add(*indexes["segments_by_unit"].get(record_id, []))
                    changed |= add(*[
                        candidate["id"] for candidate in tables["interactives"]
                        if candidate["unit_id"] == record_id
                    ])
            elif table_name == "occurrences":
                changed |= add(row["file_revision_id"], row["source_occurrence_id"])
                if row["unit_id"] in dependency_unit_ids:
                    file_revision = id_index[row["file_revision_id"]][1]
                    before = len(hard_dependency_files)
                    hard_dependency_files.add(file_revision["file_id"])
                    changed |= len(hard_dependency_files) != before
                parent_id = row["parent_occurrence_id"]
                if parent_id is not None:
                    if ancestors == "all":
                        changed |= add(parent_id)
                    elif parent_id not in selected:
                        _external_stub(
                            stubs, parent_id, id_index, "ancestor-not-expanded",
                            record_id, "parent_occurrence_id",
                        )
            elif table_name == "segments":
                changed |= add(row["unit_id"])
                changed |= add(*indexes["variants_by_segment"].get(record_id, []))
                changed |= add(*indexes["placeholders_by_segment"].get(record_id, []))
            elif table_name == "segment_variants":
                changed |= add(
                    row["segment_id"], row["source_variant_id"], row["rights_id"]
                )
            elif table_name == "placeholders":
                changed |= add(row["segment_id"])
                referenced_id = row["referenced_entity_id"]
                if (
                    referenced_id is not None and row["kind"] == "xref"
                    and xrefs == "stub" and referenced_id not in selected
                ):
                    _external_stub(
                        stubs, referenced_id, id_index,
                        "xref-target-not-expanded", record_id,
                        "referenced_entity_id",
                    )
                else:
                    changed |= add(referenced_id)
            elif table_name == "interactives":
                changed |= add(
                    row["unit_id"], row["source_asset_id"],
                    row["generated_alias_id"], row["fallback_unit_id"],
                    row["service_dependency_id"],
                )
            elif table_name == "assets":
                changed |= add(
                    row["resource_id"], row["rights_default_id"],
                    *indexes["asset_revisions_by_asset"].get(record_id, []),
                    *indexes["accessibility_by_target"].get(record_id, []),
                )
            elif table_name == "asset_revisions":
                changed |= add(
                    row["asset_id"], row["edition_id"], row["file_revision_id"],
                    row["source_asset_revision_id"],
                )
                if row["file_revision_id"] is not None:
                    file_revision = id_index[row["file_revision_id"]][1]
                    before = len(hard_dependency_files)
                    hard_dependency_files.add(file_revision["file_id"])
                    changed |= len(hard_dependency_files) != before
            elif table_name == "accessibility":
                changed |= add(
                    row["target_id"], row["segment_id"], row["correction_id"]
                )
            elif table_name == "concepts":
                changed |= add(
                    row["parent_concept_id"], row["definition_segment_id"],
                    *indexes["terms_by_concept"].get(record_id, []),
                )
            elif table_name == "terms":
                changed |= add(
                    row["concept_id"], row["scope_unit_id"],
                    *indexes["term_variants_by_term"].get(record_id, []),
                )
            elif table_name == "term_variants":
                changed |= add(row["term_id"])
            elif table_name == "files":
                changed |= add(
                    row["resource_id"],
                    *indexes["revisions_by_file"].get(record_id, []),
                )
            elif table_name == "file_revisions":
                changed |= add(
                    row["file_id"], row["edition_id"], row["source_revision_id"]
                )
            elif table_name == "editions":
                changed |= add(
                    row["resource_id"], row["source_edition_id"], row["rights_id"]
                )
            elif table_name == "courses":
                changed |= add(row["program_id"])
            elif table_name == "programs":
                changed |= add(row.get("rights_id"))
            elif table_name == "corrections":
                changed |= add(
                    row["source_edition_id"], row["affected_id"],
                    row.get("source_claim_id"),
                )
            elif table_name == "correction_claims":
                changed |= add(
                    row["affected_id"], row["operational_entity_id"],
                    *indexes["bindings_by_claim"].get(record_id, []),
                )
            elif table_name == "correction_bindings":
                changed |= add(
                    row["claim_id"], row["authority_file_revision_id"],
                    row["target_file_revision_id"], row["source_entity_id"],
                    row["target_entity_id"], row["operational_correction_id"],
                )
            elif table_name == "rights_assignments":
                changed |= add(row["rights_id"], row["target_id"])
            elif table_name == "rights_rules":
                pass
            elif table_name == "rights_rule_members":
                changed |= add(
                    row["rights_rule_id"], row["target_id"],
                    row["controlling_rights_id"],
                )
            elif table_name == "artifact_members":
                changed |= add(row["artifact_id"], row["source_entity_id"])
            elif table_name == "artifacts":
                changed |= add(row["edition_id"])
            elif table_name == "qa_events":
                pass
            elif table_name in {
                "aliases", "resources", "rights", "module_members", "modules",
            }:
                pass

        # Relation-specific closure avoids following pedagogically irrelevant
        # ordering edges while retaining every hard dependency of selected content.
        for relation in indexes["relations"]:
            relation_type = relation["relation_type"]
            from_id = relation["from_id"]
            to_id = relation["to_id"]
            include_relation = False
            if relation_type == "includes" and from_id in hard_dependency_files:
                changed |= add(to_id)
                before = len(hard_dependency_files)
                hard_dependency_files.add(to_id)
                changed |= len(hard_dependency_files) != before
                include_relation = True
            elif relation_type in OUTGOING_DEPENDENCIES and from_id in selected:
                changed |= add(to_id)
                include_relation = True
            elif relation_type in APPARATUS_RELATIONS:
                include_relation = from_id in content_units and to_id in content_units
            elif relation_type == "xref" and from_id in content_units:
                include_relation = True
                if xrefs == "include":
                    changed |= add(to_id)
                elif to_id not in selected:
                    _external_stub(
                        stubs, to_id, id_index, "xref-target-not-expanded",
                        relation["id"], "to_id",
                    )
            elif relation_type == "contains":
                include_relation = from_id in selected and to_id in selected
                if (
                    ancestors == "stub" and to_id in content_units
                    and from_id not in selected
                ):
                    include_relation = True
                    _external_stub(
                        stubs, from_id, id_index, "ancestor-not-expanded",
                        relation["id"], "from_id",
                    )
            elif relation_type == "precedes":
                include_relation = from_id in content_units and to_id in content_units
            elif relation_type == "translates":
                include_relation = from_id in selected and to_id in selected
            elif relation_type in CORRECTION_RELATIONS:
                if from_id in selected or to_id in selected:
                    changed |= add(from_id, to_id)
                    include_relation = True
            elif relation_type == "prerequisite_for":
                if from_id in selected or to_id in selected:
                    changed |= add(from_id, to_id)
                    include_relation = True
            elif from_id in selected and to_id in selected:
                include_relation = True
            if include_relation:
                changed |= add(relation["id"])

        # Lossless correction claims are selected by bound entities or by the
        # exact selected target-file path, including unresolved binding rows.
        paths = _selected_paths(selected, id_index)
        for claim in tables["correction_claims"]:
            if (
                claim["affected_id"] in selected
                or claim["operational_entity_id"] in selected
                or claim["target_path"] in paths
            ):
                changed |= add(
                    claim["id"],
                    *indexes["bindings_by_claim"].get(claim["id"], []),
                )

        for assignment in tables["rights_assignments"]:
            if assignment["target_id"] in selected:
                changed |= add(assignment["id"], assignment["rights_id"])
        for member in tables["rights_rule_members"]:
            if member["target_id"] in selected:
                changed |= add(
                    member["id"], member["rights_rule_id"],
                    member["controlling_rights_id"],
                )

        # Artifact descriptors retain publication/build identity; only members
        # whose source entity is selected are copied into the module.
        for artifact in tables["artifacts"]:
            if (
                artifact["edition_id"] in selected
                and artifact["artifact_kind"] in {"pdf-reader", "html-reader-tree"}
            ):
                changed |= add(artifact["id"])
        for member in tables["artifact_members"]:
            if member["source_entity_id"] in selected:
                changed |= add(member["id"], member["artifact_id"])

        # Generic foreign-key closure is the final guard. The only permitted
        # omissions are explicitly serialized ancestor/xref stubs.
        for record_id in sorted(selected):
            table_name, row = id_index[record_id]
            for field in FULL_REFERENCE_FIELDS:
                value = row.get(field)
                if value is None or value in selected:
                    continue
                if (
                    table_name == "relations" and row["relation_type"] == "xref"
                    and field == "to_id" and xrefs == "stub"
                ):
                    _external_stub(
                        stubs, value, id_index, "xref-target-not-expanded",
                        record_id, field,
                    )
                elif (
                    table_name == "placeholders" and row["kind"] == "xref"
                    and field == "referenced_entity_id" and xrefs == "stub"
                ):
                    _external_stub(
                        stubs, value, id_index, "xref-target-not-expanded",
                        record_id, field,
                    )
                elif (
                    table_name == "relations" and row["relation_type"] == "contains"
                    and field == "from_id" and ancestors == "stub"
                ):
                    _external_stub(
                        stubs, value, id_index, "ancestor-not-expanded",
                        record_id, field,
                    )
                elif (
                    table_name == "occurrences" and field == "parent_occurrence_id"
                    and ancestors == "stub"
                ):
                    _external_stub(
                        stubs, value, id_index, "ancestor-not-expanded",
                        record_id, field,
                    )
                else:
                    changed |= add(value)

    # Existing global modules/members are intentionally not copied: the output
    # selection manifest is the authoritative module boundary. No selected row
    # may therefore retain a reference to an omitted source module record.
    selected = {
        record_id for record_id in selected
        if id_index[record_id][0] not in {"modules", "module_members"}
    }

    selected_tables = {name: [] for name in FULL_TABLE_ORDER}
    for record_id in selected:
        table_name, row = id_index[record_id]
        selected_tables[table_name].append(row)
    for table_name in FULL_TABLE_ORDER:
        selected_tables[table_name].sort(key=lambda row: row["id"])

    serialized_stubs = []
    for record_id in sorted(stubs):
        if record_id in selected:
            continue
        entry = dict(stubs[record_id])
        entry["references"] = [
            {"record_id": witness_id, "field": field}
            for witness_id, field in sorted(entry["references"])
        ]
        serialized_stubs.append(entry)

    selection_key = "|".join((
        backend["dataset_id"], root_unit["id"], ancestors, descendants,
        xrefs, source_receipt["backend_sha256"],
    ))
    selection = {
        "schema_name": SELECTION_SCHEMA,
        "schema_version": "1.0.0",
        "selection_id": make_urn("module-selection", selection_key),
        "source_dataset_id": backend["dataset_id"],
        "source_dataset_version": backend["dataset_version"],
        "source_backend_sha256": source_receipt["backend_sha256"],
        "root_unit_id": root_unit["id"],
        "root_identity_anchor": root_unit["identity_anchor"],
        "query": query,
        "alias_scheme": alias_scheme,
        "policy": {
            "ancestors": ancestors,
            "descendants": descendants,
            "xrefs": xrefs,
            "apparatus": "dependency-closed",
            "files": "hard-dependency-recursive-includes-with-ancestor-context",
            "corrections": "claims-bindings-operational-entities",
            "rights": "assignments-rules-relevant-members",
            "source_scraping": "forbidden-and-not-used",
        },
        "content_unit_ids": sorted(content_units),
        "ancestor_context_unit_ids": sorted(ancestor_units),
        "external_stubs": serialized_stubs,
        "tables": selected_tables,
    }
    validation = validate_selection(selection, backend, source_receipt)
    return {"selection": selection, "validation": validation}


def validate_selection(selection: dict, backend: dict, source_receipt: dict) -> dict:
    source_index = {
        row["id"]: (table_name, row)
        for table_name in FULL_TABLE_ORDER
        for row in backend["tables"][table_name]
    }
    selected_index = {}
    for table_name in FULL_TABLE_ORDER:
        for row in selection["tables"][table_name]:
            if row["id"] in selected_index:
                raise ValueError(f"duplicate selected ID {row['id']}")
            if source_index.get(row["id"]) != (table_name, row):
                raise ValueError(f"selected row is not byte-semantic source copy: {row['id']}")
            selected_index[row["id"]] = (table_name, row)
    stub_ids = {row["id"] for row in selection["external_stubs"]}
    if stub_ids & set(selected_index):
        raise ValueError("external stub is also selected")

    dangling = []
    for record_id, (table_name, row) in selected_index.items():
        for field in FULL_REFERENCE_FIELDS:
            value = row.get(field)
            if value is not None and value not in selected_index and value not in stub_ids:
                dangling.append((record_id, field, value))
    if dangling:
        raise ValueError(f"unresolved selected references: {dangling[:5]}")

    content_units = set(selection["content_unit_ids"])
    occurrences = selection["tables"]["occurrences"]
    variants = selection["tables"]["segment_variants"]
    variant_locales = defaultdict(set)
    for variant in variants:
        variant_locales[variant["segment_id"]].add(variant["locale"])
    for unit_id in content_units:
        unit_occurrences = [row for row in occurrences if row["unit_id"] == unit_id]
        if {row["locale"] for row in unit_occurrences} != {"en-US", "id-ID"}:
            raise ValueError(f"unit lacks bilingual occurrences: {unit_id}")
    for segment in selection["tables"]["segments"]:
        locales = variant_locales[segment["id"]]
        if "id-ID" not in locales:
            raise ValueError(f"selected segment lacks Indonesian variant: {segment['id']}")

    claims = {row["id"] for row in selection["tables"]["correction_claims"]}
    binding_claims = defaultdict(int)
    for binding in selection["tables"]["correction_bindings"]:
        binding_claims[binding["claim_id"]] += 1
    if any(binding_claims[claim_id] == 0 for claim_id in claims):
        raise ValueError("selected correction claim lacks its binding record")

    counts = {
        table_name: len(selection["tables"][table_name])
        for table_name in FULL_TABLE_ORDER
    }
    total_records = sum(counts.values())
    if total_records != len(selected_index):
        raise ValueError("selected table counts do not reconcile")
    if selection["source_backend_sha256"] != source_receipt["backend_sha256"]:
        raise ValueError("selection source hash drift")
    return {
        "result": "pass",
        "record_count": total_records,
        "table_counts": counts,
        "content_units": len(content_units),
        "external_stubs": len(stub_ids),
        "foreign_keys_or_explicit_stubs": "pass",
        "source_record_fidelity": "pass",
        "bilingual_occurrences_and_target_variants": "pass",
        "correction_claim_binding_closure": "pass",
    }


def _selection_bytes(result: dict) -> dict[str, bytes]:
    selection = result["selection"]
    validation = result["validation"]
    selection_bytes = (canonical_json(selection) + "\n").encode("utf-8")
    all_rows = [
        row for table_name in FULL_TABLE_ORDER
        for row in selection["tables"][table_name]
    ]
    records_bytes = "".join(
        canonical_json(row) + "\n" for row in all_rows
    ).encode("utf-8")
    manifest = {
        "schema_name": MANIFEST_SCHEMA,
        "schema_version": "1.0.0",
        "selection_id": selection["selection_id"],
        "source_dataset_id": selection["source_dataset_id"],
        "source_backend_sha256": selection["source_backend_sha256"],
        "root_unit_id": selection["root_unit_id"],
        "policy": selection["policy"],
        "record_count": validation["record_count"],
        "table_counts": validation["table_counts"],
        "external_stub_count": validation["external_stubs"],
        "validation": validation,
        "files": [
            {
                "path": "selection.json", "bytes": len(selection_bytes),
                "sha256": sha256_bytes(selection_bytes),
            },
            {
                "path": "records.jsonl", "bytes": len(records_bytes),
                "sha256": sha256_bytes(records_bytes),
            },
        ],
    }
    manifest_bytes = (canonical_json(manifest) + "\n").encode("utf-8")
    sums = "".join(
        f"{sha256_bytes(payload)}  {name}\n"
        for name, payload in sorted({
            "records.jsonl": records_bytes,
            "selection.json": selection_bytes,
            "selection_manifest.json": manifest_bytes,
        }.items())
    ).encode("utf-8")
    return {
        "selection.json": selection_bytes,
        "records.jsonl": records_bytes,
        "selection_manifest.json": manifest_bytes,
        "SHA256SUMS": sums,
    }


def write_selection(output: Path, payloads: dict[str, bytes]) -> None:
    output = output.resolve()
    safe_root = SELECTION_ROOT.resolve()
    if safe_root not in output.parents or output == safe_root:
        raise ValueError(f"unsafe selection output path: {output}")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"selection output must be absent or empty: {output}")
    if output.exists():
        output.rmdir()
    output.mkdir(parents=True)
    for name, payload in payloads.items():
        (output / name).write_bytes(payload)
    for name, payload in payloads.items():
        if (output / name).read_bytes() != payload:
            raise ValueError(f"selection write verification failed: {name}")


def check_representative() -> dict:
    backend_before = sha256_file(FULL_OUTPUT / "backend.json")
    backend, report = _load_backend()
    receipt = _verify_admitted_files()
    options = {
        "query": "sec_gt-intro", "alias_scheme": "pretext-xml-id",
        "ancestors": "all", "descendants": "all", "xrefs": "stub",
    }
    first = build_selection(backend, report, receipt, **options)
    second = build_selection(backend, report, receipt, **options)
    first_bytes = _selection_bytes(first)
    second_bytes = _selection_bytes(second)
    if first_bytes != second_bytes:
        raise ValueError("representative selection is not byte-deterministic")
    by_stable_id = build_selection(
        backend, report, receipt,
        query=first["selection"]["root_unit_id"], alias_scheme=None,
        ancestors=options["ancestors"], descendants=options["descendants"],
        xrefs=options["xrefs"],
    )
    if (
        by_stable_id["selection"]["root_unit_id"]
        != first["selection"]["root_unit_id"]
        or by_stable_id["selection"]["tables"] != first["selection"]["tables"]
        or by_stable_id["selection"]["external_stubs"]
        != first["selection"]["external_stubs"]
    ):
        raise ValueError("stable unit ID and alias did not select equivalent records")
    if sha256_file(FULL_OUTPUT / "backend.json") != backend_before:
        raise ValueError("admitted backend changed during read-only selection")
    with tempfile.TemporaryDirectory(prefix="dmoi-backend-selection-check-") as name:
        root = Path(name)
        for filename, payload in first_bytes.items():
            (root / filename).write_bytes(payload)
        for filename, payload in first_bytes.items():
            if (root / filename).read_bytes() != payload:
                raise ValueError(f"representative temp replay failed: {filename}")
    manifest = json.loads(first_bytes["selection_manifest.json"])
    return {
        "result": "pass",
        "representative_query": options["query"],
        "selection_id": first["selection"]["selection_id"],
        "record_count": first["validation"]["record_count"],
        "table_counts": first["validation"]["table_counts"],
        "external_stubs": first["validation"]["external_stubs"],
        "double_build_byte_identical": True,
        "stable_id_resolution_equivalent": True,
        "admitted_backend_unchanged": True,
        "selection_sha256": sha256_bytes(first_bytes["selection.json"]),
        "records_sha256": sha256_bytes(first_bytes["records.jsonl"]),
        "manifest_sha256": sha256_bytes(first_bytes["selection_manifest.json"]),
        "sha256sums_sha256": sha256_bytes(first_bytes["SHA256SUMS"]),
        "manifest_record_count": manifest["record_count"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Select a dependency-closed module from admitted DMOI4 backend records."
    )
    parser.add_argument("--unit", help="stable unit UUID, alias UUID, or alias value")
    parser.add_argument("--alias-scheme", help="optional scheme when resolving alias values")
    parser.add_argument(
        "--ancestors", choices=("all", "stub"), default="all",
        help="include complete ancestor records or serialize explicit boundary stubs",
    )
    parser.add_argument(
        "--descendants", choices=("none", "all"), default="none",
        help="include no descendants or the complete contains-subtree of the requested unit",
    )
    parser.add_argument(
        "--xrefs", choices=("include", "stub"), default="stub",
        help="include transitive xref targets or serialize exact external stubs",
    )
    parser.add_argument(
        "--output", type=Path,
        help="new/empty child of this backend's selections directory",
    )
    parser.add_argument(
        "--check", action="store_true",
        help="run exact deterministic sec_gt-intro representative validation",
    )
    args = parser.parse_args()
    if args.check:
        if args.unit or args.output:
            parser.error("--check is exclusive with --unit/--output")
        print(canonical_json(check_representative()))
        return
    if not args.unit or args.output is None:
        parser.error("normal selection requires --unit and --output")
    backend, report = _load_backend()
    receipt = _verify_admitted_files()
    result = build_selection(
        backend, report, receipt, args.unit, args.alias_scheme,
        args.ancestors, args.descendants, args.xrefs,
    )
    payloads = _selection_bytes(result)
    write_selection(args.output, payloads)
    print(canonical_json({
        "result": "pass",
        "output": args.output.resolve().as_posix(),
        "selection_id": result["selection"]["selection_id"],
        "root_unit_id": result["selection"]["root_unit_id"],
        "record_count": result["validation"]["record_count"],
        "external_stubs": result["validation"]["external_stubs"],
        "selection_sha256": sha256_bytes(payloads["selection.json"]),
        "manifest_sha256": sha256_bytes(payloads["selection_manifest.json"]),
        "sha256sums_sha256": sha256_bytes(payloads["SHA256SUMS"]),
    }))


if __name__ == "__main__":
    main()
