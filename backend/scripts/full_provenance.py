#!/usr/bin/env python3
"""Compile normalized correction and rights evidence into the full backend."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path

from lxml import etree

from correction_core import (
    CORRECTION_COLUMNS,
    CORRECTION_MAP_SHA256,
    RIGHTS_RULES_SHA256,
    change_evidence_fields,
    validate_change_manifests,
)


BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", Path(__file__).resolve().parents[1])
).resolve()
PROJECT_ROOT = Path(
    os.environ.get("DMOI_PROJECT_ROOT", BACKEND_ROOT.parent.parent)
).resolve()

PILOT_CORRECTION_BY_SOURCE_ID = {
    "DMD-ID-CORR-0038": "urn:uuid:3f90b4b5-2777-56f4-895e-5cb7bc29839f",
    "DMD-ID-CORR-0039": "urn:uuid:b3294911-4656-5e06-acfb-ced99bb3e69e",
    "DMD-ID-CORR-0040": "urn:uuid:7d78bbfc-e0a2-5bce-9c34-4a598354d8c6",
    "DMD-ID-CORR-0041": "urn:uuid:26a76830-7cac-5c12-8821-b81ebd883b25",
    "DMD-ID-CORR-0042": "urn:uuid:f7f78b70-8345-575b-90ea-78814ba2d980",
    "DMD-ID-CORR-0043": "urn:uuid:90cad3a1-8792-5599-8108-970e7b1135a8",
    "DMD-ID-CORR-0044": "urn:uuid:5bab9431-af4f-52d5-a898-197ca4bae1c6",
    "DMD-ID-CORR-0045": "urn:uuid:655a7605-f74c-556e-bce8-f7f77d1263d1",
}


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _xml_plain_text(value: str) -> str:
    try:
        root = etree.fromstring(value.encode("utf-8"))
    except (etree.XMLSyntaxError, ValueError):
        return _normalize_text(value)
    return _normalize_text(" ".join(root.itertext()))


def _append_unique(tables, table_name, row, index):
    existing = index.get(row["id"])
    if existing is not None:
        if existing[0] != table_name:
            raise ValueError(f"record ID crosses tables: {row['id']}")
        return existing[1]
    tables[table_name].append(row)
    index[row["id"]] = (table_name, row)
    return row


def _add_relation(record_factory, tables, index, relation_type, from_id, to_id,
                  ordinal, source_locator, assertion_method, confidence="exact"):
    stable = (
        f"{relation_type}|{from_id}|{to_id}|{ordinal}|{source_locator}|"
        f"{assertion_method}"
    )
    row = record_factory(
        "relation", stable, relation_type=relation_type, from_id=from_id,
        to_id=to_id, edition_id=None, ordinal=ordinal, strength="hard",
        source_locator=source_locator, assertion_method=assertion_method,
        confidence=confidence,
    )
    return _append_unique(tables, "relations", row, index)


def _segment_candidates(tables):
    unit_path = {row["id"]: row.get("source_path") for row in tables["units"]}
    segment_unit = {row["id"]: row["unit_id"] for row in tables["segments"]}
    variants_by_segment = defaultdict(dict)
    candidates = defaultdict(list)
    for variant in tables["segment_variants"]:
        variants_by_segment[variant["segment_id"]][variant["role"]] = variant
        if variant["locale"] != "id-ID":
            continue
        path = unit_path.get(segment_unit[variant["segment_id"]])
        if path:
            candidates[path].append((variant, _xml_plain_text(variant["payload"])))
    return candidates, variants_by_segment


def _unique_segment_binding(
    row, candidates, variants_by_segment, eligible_segment_ids=None,
    segment_anchors=None,
):
    target_evidence = _normalize_text(row["target_payload"])
    source_evidence = _normalize_text(row["source_payload"])
    matches = []
    for variant, plain in candidates.get(row["target_path"], []):
        if (
            eligible_segment_ids is not None
            and variant["segment_id"] not in eligible_segment_ids
        ):
            continue
        source_variant = variants_by_segment[variant["segment_id"]].get("source")
        source_plain = (
            _xml_plain_text(source_variant["payload"])
            if source_variant is not None else ""
        )
        target_match = (
            target_evidence not in {"", "<absent>"}
            and (
                target_evidence == plain
                or (len(target_evidence) >= 8 and target_evidence in plain)
            )
        )
        source_match = (
            source_evidence not in {"", "<absent>"}
            and (
                source_evidence == source_plain
                or (len(source_evidence) >= 8 and source_evidence in source_plain)
            )
        )
        if target_match or source_match:
            matches.append(variant)
    if len(matches) != 1 and eligible_segment_ids is not None:
        eligible = [
            variant for variant, _plain in candidates.get(row["target_path"], [])
            if variant["segment_id"] in eligible_segment_ids
        ]
        desired_anchor = None
        if row["segment_locator"].startswith("/"):
            desired_anchor = row["segment_locator"]
        elif row["unit_locator"].startswith("image#"):
            image_id = row["unit_locator"].split("#", 1)[1]
            target_path = PROJECT_ROOT / "repo" / row["target_path"]
            tree = etree.parse(str(target_path))
            descriptions = tree.xpath(
                "//*[@xml:id=$image_id]/description",
                namespaces={"xml": "http://www.w3.org/XML/1998/namespace"},
                image_id=image_id,
            )
            if len(descriptions) == 1:
                desired_anchor = tree.getpath(descriptions[0])
        if desired_anchor is not None and segment_anchors is not None:
            matches = [
                variant for variant in eligible
                if segment_anchors.get(variant["segment_id"]) == desired_anchor
            ]
        elif len(eligible) == 1:
            # A file containing exactly one indexed accessibility annotation
            # provides an exact fallback for a legacy descriptive locator.
            matches = eligible
    if len(matches) != 1:
        return None, None
    target = matches[0]
    source = variants_by_segment[target["segment_id"]].get("source")
    return source, target


def _opl_attribution(authority_actual_path: str) -> tuple[str, str | None]:
    path = PROJECT_ROOT / authority_actual_path
    if not path.is_file():
        return "", None
    lines = path.read_text(encoding="utf-8", errors="strict").splitlines()[:80]
    authors: list[str] = []
    institutions: list[str] = []
    explicit_notices: list[str] = []
    patterns = {
        "author": re.compile(r"^##?\s*Author(?:Text\d+)?\((.*)\)\s*$", re.I),
        "institution": re.compile(r"^##?\s*Institution\((.*)\)\s*$", re.I),
        "license": re.compile(r"^##?\s*(?:License|Copyright)\b(.*)$", re.I),
    }
    for line in lines:
        author = patterns["author"].match(line)
        institution = patterns["institution"].match(line)
        license_notice = patterns["license"].match(line)
        if author and author.group(1).strip() not in authors:
            authors.append(author.group(1).strip())
        if institution and institution.group(1).strip() not in institutions:
            institutions.append(institution.group(1).strip())
        if license_notice:
            explicit_notices.append(line.strip())
    notice = json.dumps(
        {
            "authors": authors,
            "institutions": institutions,
            "explicit_notice_lines": explicit_notices,
            "fallback": "OPL component notice controls; otherwise OPL repository default",
        },
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return notice, _sha256_text(notice)


def compile_full_provenance(
    tables,
    record_factory,
    source_revision_ids,
    target_revision_ids,
    source_edition_id,
    id_edition_id,
    file_component,
):
    """Mutate ``tables`` with lossless claims, bindings, and rights rules."""
    for table_name in (
        "correction_claims", "correction_bindings", "rights_rules",
        "rights_rule_members",
    ):
        tables.setdefault(table_name, [])
    index = {
        row["id"]: (table_name, row)
        for table_name, rows in tables.items()
        for row in rows
    }

    evidence = validate_change_manifests()
    candidates, variants_by_segment = _segment_candidates(tables)
    segment_anchors = {
        row["id"]: row["identity_anchor"] for row in tables["segments"]
    }
    accessibility_by_segment = defaultdict(list)
    for annotation in tables["accessibility"]:
        accessibility_by_segment[annotation["segment_id"]].append(annotation)
    accessibility_segment_ids = set(accessibility_by_segment)
    claims = {}
    operational = dict(PILOT_CORRECTION_BY_SOURCE_ID)
    binding_segments = {}

    # Lossless claims are the immutable normalization surface.
    for row in evidence["correction_rows"]:
        fields = change_evidence_fields(row)
        target_revision_id = target_revision_ids.get(row["target_path"])
        row_bytes = (
            "\t".join(row[column] for column in CORRECTION_COLUMNS) + "\n"
        )
        claim = record_factory(
            "correction_claim", f"R004|correction-claim|{row['record_id']}",
            **fields,
            manifest_path="repo/backend/manifests/correction_normalization_map.tsv",
            manifest_sha256=CORRECTION_MAP_SHA256,
            manifest_row_sha256=_sha256_text(row_bytes),
            affected_id=target_revision_id,
            operational_entity_id=operational.get(row["record_id"]),
        )
        claims[row["record_id"]] = _append_unique(
            tables, "correction_claims", claim, index
        )

    # Resolve the exact operational subset.  Unresolved correction claims stay
    # claims; no artificial affected node or replacement hash is created.
    operational_rows = [
        row for row in evidence["correction_rows"]
        if (
            row["backend_disposition"] == "correction_record"
            or row["record_id"] in PILOT_CORRECTION_BY_SOURCE_ID
        )
        and row["status"] not in {
            "unresolved_file_binding", "unresolved_segment_binding",
            "partially_bound",
        }
    ]
    for row in operational_rows:
        source_id = row["record_id"]
        if source_id in operational:
            correction_id = operational[source_id]
            correction = index[correction_id][1]
            correction.update({
                "source_claim_id": claims[source_id]["id"],
                "source_record_id": source_id,
                "binding_status": row["status"],
                "payload_hash_basis": "canonical PreTeXt segment variant",
            })
        else:
            target_revision_id = target_revision_ids[row["target_path"]]
            original_hash = (
                None if row["source_payload"] == "<absent>"
                else row["authority_file_sha256"]
            )
            correction = record_factory(
                "correction", f"R004|normalized-correction|{source_id}",
                source_edition_id=source_edition_id,
                affected_id=target_revision_id,
                category=row["kind"],
                original_payload_sha256=original_hash,
                replacement_payload_sha256=row["target_file_sha256"],
                rationale=row["notes"] or "Bounded normalized reader change.",
                evidence_locator=row["evidence"], local_state="published",
                upstream_disposition="retained_local_prior_reporting_cursor_closed",
                upstream_url=None, source_claim_id=claims[source_id]["id"],
                source_record_id=source_id, binding_status=row["status"],
                payload_hash_basis="authority/target file revision; exact fragments retained by claim",
            )
            correction = _append_unique(
                tables, "corrections", correction, index
            )
            correction_id = correction["id"]
            operational[source_id] = correction_id
        claims[source_id]["operational_entity_id"] = correction_id
        alias = record_factory(
            "alias", f"{correction_id}|dmoi-correction-record|{source_id}",
            entity_id=correction_id, scheme="dmoi-correction-record",
            value=source_id, scope="R004 correction normalization map",
            edition_id=id_edition_id, unique_in_scope=True,
        )
        _append_unique(tables, "aliases", alias, index)
        _add_relation(
            record_factory, tables, index, "realizes_correction_claim",
            claims[source_id]["id"], correction_id, 1,
            "repo/backend/manifests/correction_normalization_map.tsv",
            "normalized-disposition", "exact",
        )

    # Bind every hash-bound claim to exact source/target revisions; where a
    # unique bilingual segment match exists, also retain canonical variant IDs
    # and hashes.  Aggregate rows remain aggregate instead of being split by
    # guesswork.
    for row in evidence["correction_rows"]:
        if row["target_file_sha256"]:
            source_variant, target_variant = _unique_segment_binding(
                row, candidates, variants_by_segment,
                (
                    accessibility_segment_ids
                    if row["backend_disposition"] == "accessibility_record"
                    else None
                ),
                segment_anchors,
            )
            if target_variant is not None:
                scope = "segment"
                original_hash = (
                    source_variant["payload_sha256"] if source_variant else None
                )
                replacement_hash = target_variant["payload_sha256"]
                source_entity_id = source_variant["id"] if source_variant else None
                target_entity_id = target_variant["id"]
                hash_basis = "canonical PreTeXt segment variant"
                binding_segments[row["record_id"]] = target_variant["segment_id"]
            else:
                scope = (
                    "aggregate" if row["occurrence_count"] != "1" else "file"
                )
                original_hash = row["authority_file_sha256"]
                replacement_hash = row["target_file_sha256"]
                source_entity_id = None
                target_entity_id = None
                hash_basis = "authority and target file revision"
            authority_revision_id = source_revision_ids[row["target_path"]]
            target_revision_id = target_revision_ids[row["target_path"]]
        else:
            # The normalized manifest explicitly retains these historical rows
            # without an exact file binding.  Emit an unresolved binding record
            # rather than silently dropping the row or inventing an entity.
            scope = "unresolved"
            original_hash = None
            replacement_hash = None
            source_entity_id = None
            target_entity_id = None
            hash_basis = "unresolved historical evidence; no canonical payload hash"
            authority_revision_id = None
            target_revision_id = None
        binding = record_factory(
            "correction_binding", f"{claims[row['record_id']]['id']}|binding|1",
            claim_id=claims[row["record_id"]]["id"], ordinal=1,
            authority_file_revision_id=authority_revision_id,
            target_file_revision_id=target_revision_id,
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            operational_correction_id=operational.get(row["record_id"]),
            binding_scope=scope, binding_status=row["status"],
            source_locator=row["authority_path"],
            target_locator=f"{row['target_path']}#{row['segment_locator']}",
            original_payload_sha256=original_hash,
            replacement_payload_sha256=replacement_hash,
            payload_hash_basis=hash_basis,
            occurrence_qualifier=row["occurrence_count"],
        )
        _append_unique(tables, "correction_bindings", binding, index)

    # Attach accessibility claims to their exact segment annotations when the
    # normalized evidence has a unique canonical segment match.
    accessibility_links = 0
    for row in evidence["correction_rows"]:
        if row["backend_disposition"] != "accessibility_record":
            continue
        segment_id = binding_segments.get(row["record_id"])
        correction_id = operational.get(row["record_id"])
        matches = accessibility_by_segment.get(segment_id, [])
        if len(matches) == 1:
            if correction_id:
                matches[0]["correction_id"] = correction_id
            claims[row["record_id"]]["operational_entity_id"] = matches[0]["id"]
            _add_relation(
                record_factory, tables, index, "documents_accessibility_change",
                claims[row["record_id"]]["id"], matches[0]["id"], 1,
                row["evidence"], "normalized-accessibility-binding", "exact",
            )
            accessibility_links += 1

    # The one QA-only normalization row is routed to QA, not corrections.
    qa_row = next(
        row for row in evidence["correction_rows"]
        if row["backend_disposition"] == "qa_event_only"
    )
    qa = record_factory(
        "qa_event", f"R004|normalized-qa-event|{qa_row['record_id']}",
        qa_type=qa_row["kind"], method="bounded translation review history",
        input_hash=qa_row["target_file_sha256"], result="recorded",
        severity_p1=0, severity_p2=0, severity_p3=0,
        witness_locator=qa_row["evidence"], reviewer_kind="translation workflow",
        tool_name="normalized correction ledger", tool_version="1",
    )
    qa = _append_unique(tables, "qa_events", qa, index)
    claims[qa_row["record_id"]]["operational_entity_id"] = qa["id"]
    _add_relation(
        record_factory, tables, index, "documents_qa_event",
        claims[qa_row["record_id"]]["id"], qa["id"], 1,
        qa_row["evidence"], "normalized-qa-disposition", "exact",
    )

    # Rights rules remain queryable declarations, while members compile their
    # selectors against exact target revisions and selected artifact/runtime
    # entities.  Existing rights assignments remain the legal snapshot.
    rights_by_component = {
        row["source_component_id"]: row["id"] for row in tables["rights"]
    }
    rules = {}
    for row in evidence["rights_rows"]:
        rule = record_factory(
            "rights_rule", f"R004|rights-rule|{row['rule_id']}",
            source_rule_id=row["rule_id"], member_selector=row["member_selector"],
            member_count_evidence=row["member_count"],
            rights_basis=row["rights_basis"],
            effective_license_or_notice=row["effective_license_or_notice"],
            assignment_action=row["assignment_action"],
            exceptions_and_precedence=row["exceptions_and_precedence"],
            evidence_locator=row["evidence"],
            manifest_path="repo/backend/manifests/rights_assignment_rules.tsv",
            manifest_sha256=RIGHTS_RULES_SHA256,
        )
        rules[row["rule_id"]] = _append_unique(
            tables, "rights_rules", rule, index
        )

    revision_by_id = {row["id"]: row for row in tables["file_revisions"]}
    target_rows = sorted(target_revision_ids.items())
    rights_members = 0
    selectors = {
        "DMD-ID-RULE-RIGHTS-0001": lambda path: path.endswith(".ptx"),
        "DMD-ID-RULE-RIGHTS-0002": lambda path: path.endswith(".tex"),
        "DMD-ID-RULE-RIGHTS-0003": lambda path: (
            path.endswith(".pg") and "/wwpg/id-ID/OPL/" not in path
        ),
        "DMD-ID-RULE-RIGHTS-0004": lambda path: "/wwpg/id-ID/OPL/" in path,
    }
    controlling = {
        "DMD-ID-RULE-RIGHTS-0001": rights_by_component["DMD-RIGHTS-0002"],
        "DMD-ID-RULE-RIGHTS-0002": rights_by_component["DMD-RIGHTS-0002"],
        "DMD-ID-RULE-RIGHTS-0003": rights_by_component["DMD-RIGHTS-0002"],
        "DMD-ID-RULE-RIGHTS-0004": rights_by_component["DMD-RIGHTS-0003"],
    }
    for rule_id, selector in selectors.items():
        ordinal = 0
        for path, target_revision_id in target_rows:
            if not selector(path):
                continue
            ordinal += 1
            component_notice = ""
            notice_hash = None
            if rule_id == "DMD-ID-RULE-RIGHTS-0004":
                source_revision_id = source_revision_ids[path]
                component_notice, notice_hash = _opl_attribution(
                    revision_by_id[source_revision_id]["actual_path"]
                )
            member = record_factory(
                "rights_rule_member",
                f"{rules[rule_id]['id']}|{target_revision_id}",
                rights_rule_id=rules[rule_id]["id"], target_id=target_revision_id,
                controlling_rights_id=controlling[rule_id], ordinal=ordinal,
                membership_kind="compiled-target-file-revision",
                selector_match=path, component_attribution=component_notice,
                component_notice_sha256=notice_hash,
                license_resolution=(
                    "component notice controls; otherwise OPL default"
                    if rule_id == "DMD-ID-RULE-RIGHTS-0004"
                    else "book/derivative component assignment"
                ),
                evidence_locator="repo/backend/manifests/rights_assignment_rules.tsv",
            )
            _append_unique(tables, "rights_rule_members", member, index)
            rights_members += 1

    artifact_rights = {
        "dependency-closed-source-module": [
            "DMD-RIGHTS-0001", "DMD-RIGHTS-0002", "DMD-RIGHTS-0003"
        ],
        "complete-editable-source-closure": [
            "DMD-RIGHTS-0001", "DMD-RIGHTS-0002", "DMD-RIGHTS-0003"
        ],
        "pdf-reader": [
            "DMD-RIGHTS-0001", "DMD-RIGHTS-0002", "DMD-RIGHTS-0003",
            "DMD-RIGHTS-0004",
        ],
        "html-reader-tree": [
            "DMD-RIGHTS-0001", "DMD-RIGHTS-0002", "DMD-RIGHTS-0003",
            "DMD-RIGHTS-0004",
        ],
    }
    artifact_assignments = 0
    for artifact in tables["artifacts"]:
        for precedence, component in enumerate(
            artifact_rights.get(artifact["artifact_kind"], []), 1
        ):
            assignment = record_factory(
                "rights_assignment",
                f"{rights_by_component[component]}|{artifact['id']}|artifact",
                rights_id=rights_by_component[component], target_id=artifact["id"],
                scope_role="artifact", inheritance="composite-component",
                precedence=40 + precedence, assignment_status="active",
            )
            _append_unique(tables, "rights_assignments", assignment, index)
            artifact_assignments += 1

    # The PDF and HTML are opaque delivery artifacts, so their source files are
    # not physical members.  Record each of the exact 263 target revisions as a
    # *derived input* member instead.  This closes component provenance without
    # claiming that a PTX/PG file is literally embedded byte-for-byte inside a
    # PDF or rendered page tree.
    resources_by_key = {
        row["resource_key"]: row["id"] for row in tables["resources"]
    }
    resource_by_component = {
        "dmoi": resources_by_key["R004"],
        "opl": resources_by_key["R004-OPL"],
    }
    delivery_artifacts = sorted(
        (
            row for row in tables["artifacts"]
            if row["artifact_kind"] in {"pdf-reader", "html-reader-tree"}
        ),
        key=lambda row: row["id"],
    )
    derived_input_members = 0
    for artifact in delivery_artifacts:
        components_seen = set()
        for ordinal, (path, target_revision_id) in enumerate(target_rows, 1):
            revision = revision_by_id[target_revision_id]
            component = file_component[path]
            member = record_factory(
                "artifact_member",
                f"{artifact['id']}|derived-input|{path}",
                artifact_id=artifact["id"],
                member_path=f"derived-inputs/{path}",
                member_kind="derived-input-file-revision",
                bytes=revision["bytes"], sha256=revision["sha256"],
                source_entity_id=target_revision_id, ordinal=ordinal,
            )
            _append_unique(tables, "artifact_members", member, index)
            derived_input_members += 1
            components_seen.add(component)
        for ordinal, component in enumerate(sorted(components_seen), 1):
            _add_relation(
                record_factory, tables, index, "derives_from_component",
                artifact["id"], resource_by_component[component], ordinal,
                "repo/backend/manifests/rights_assignment_rules.tsv#DMD-ID-RULE-RIGHTS-0006",
                "exact-derived-input-membership", "exact",
            )

    # Compile the three dynamic selectors without pretending that remote
    # service code or generated runtime files belong to the 263-file source
    # closure.  Rule 0005 binds the HTML delivery container that actually
    # carries generated runtime files; Rule 0006 binds every composite
    # artifact; Rule 0007 binds only the 246 runtime-dependent interactive
    # records (243 WeBWorK, 2 Sage, 1 GeoGebra), never the six local Python
    # examples.
    runtime_rights_id = rights_by_component["DMD-RIGHTS-0004"]
    service_rights_id = rights_by_component["DMD-RIGHTS-0005"]
    dynamic_members = 0

    html_artifacts = sorted(
        (row for row in tables["artifacts"] if row["artifact_kind"] == "html-reader-tree"),
        key=lambda row: row["id"],
    )
    for ordinal, artifact in enumerate(html_artifacts, 1):
        member = record_factory(
            "rights_rule_member",
            f"{rules['DMD-ID-RULE-RIGHTS-0005']['id']}|{artifact['id']}",
            rights_rule_id=rules["DMD-ID-RULE-RIGHTS-0005"]["id"],
            target_id=artifact["id"], controlling_rights_id=runtime_rights_id,
            ordinal=ordinal, membership_kind="artifact-runtime-component-scope",
            selector_match=artifact["artifact_kind"], component_attribution="",
            component_notice_sha256=None,
            license_resolution="upstream runtime notices retained; reader content remains separately licensed",
            evidence_locator="qa/CHECKPOINT_0008_COMPLETE_READERS.md",
        )
        _append_unique(tables, "rights_rule_members", member, index)
        dynamic_members += 1

    for ordinal, artifact in enumerate(sorted(tables["artifacts"], key=lambda row: row["id"]), 1):
        member = record_factory(
            "rights_rule_member",
            f"{rules['DMD-ID-RULE-RIGHTS-0006']['id']}|{artifact['id']}",
            rights_rule_id=rules["DMD-ID-RULE-RIGHTS-0006"]["id"],
            target_id=artifact["id"], controlling_rights_id=None,
            ordinal=ordinal, membership_kind="composite-delivery-artifact",
            selector_match=artifact["artifact_kind"], component_attribution="",
            component_notice_sha256=None,
            license_resolution="composite assignments retained without license flattening",
            evidence_locator="repo/backend/manifests/rights_assignment_rules.tsv",
        )
        _append_unique(tables, "rights_rule_members", member, index)
        dynamic_members += 1

    service_interactives = sorted(
        (
            row for row in tables["interactives"]
            if row["engine"] in {"webwork", "sage", "geogebra"}
        ),
        key=lambda row: row["id"],
    )
    for ordinal, interactive in enumerate(service_interactives, 1):
        interactive["service_dependency_id"] = service_rights_id
        member = record_factory(
            "rights_rule_member",
            f"{rules['DMD-ID-RULE-RIGHTS-0007']['id']}|{interactive['id']}",
            rights_rule_id=rules["DMD-ID-RULE-RIGHTS-0007"]["id"],
            target_id=interactive["id"], controlling_rights_id=service_rights_id,
            ordinal=ordinal, membership_kind="external-runtime-dependency",
            selector_match=interactive["engine"], component_attribution="",
            component_notice_sha256=None,
            license_resolution="link/runtime dependency only; no service code bundled",
            evidence_locator="qa/CHECKPOINT_0008_COMPLETE_READERS.md",
        )
        _append_unique(tables, "rights_rule_members", member, index)
        _add_relation(
            record_factory, tables, index, "uses_external_service_context",
            interactive["id"], service_rights_id, ordinal,
            "00_control/COMPONENT_RIGHTS.csv DMD-RIGHTS-0005",
            "runtime-dependency-declaration", "exact",
        )
        dynamic_members += 1

    # CSV is a lossless projection of JSON.  Give every operational correction
    # the same optional full-envelope columns so a missing key is never
    # confused with an explicit JSON null during reconstruction.
    for correction in tables["corrections"]:
        correction.setdefault("source_claim_id", None)
        correction.setdefault("source_record_id", None)
        correction.setdefault("binding_status", None)
        correction.setdefault("payload_hash_basis", None)

    return {
        "correction_claims": len(tables["correction_claims"]),
        "correction_bindings": len(tables["correction_bindings"]),
        "operational_map_entities": len(operational),
        "accessibility_claim_links": accessibility_links,
        "rights_rules": len(tables["rights_rules"]),
        "rights_rule_members": rights_members + dynamic_members,
        "rights_rule_file_members": rights_members,
        "rights_rule_dynamic_members": dynamic_members,
        "artifact_rights_assignments": artifact_assignments,
        "delivery_artifact_derived_input_members": derived_input_members,
        "normalization_map_sha256": CORRECTION_MAP_SHA256,
        "rights_rules_sha256": RIGHTS_RULES_SHA256,
    }
