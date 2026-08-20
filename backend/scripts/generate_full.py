#!/usr/bin/env python3
"""Generate the deterministic full-edition semantic backend.

The generator preserves every admitted pilot UUID, expands the exact current
263-file closure, and indexes the complete reader-facing PreTeXt edition:
structural and semantic units, source/translation occurrences and segments,
protected subtrees, images and accessibility, interactive/code components,
curated terminology, pedagogical relations, component rights, and artifacts.
The final package also compiles the lossless historical correction and rights
manifests without inventing bindings for unresolved evidence.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import posixpath
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path

from lxml import etree

from backend_core import (
    AUTHORITY_INPUTS,
    MANIFEST_ROOT,
    PAIR_MANIFEST,
    TARGET_EDGES,
    TARGET_MANIFEST,
    collect_manifest_state,
    replay_manifests,
)
from generate_pilot import (
    BACKEND_ROOT,
    RECORD_TYPE,
    RECORDED_AT,
    REFERENCE_FIELDS,
    RFC3339_PATTERN,
    SCHEMA_NAME,
    SCHEMA_VERSION,
    SEGMENT_TAGS,
    SEMANTIC_TAGS,
    TABLE_ORDER,
    PROTECTED_TAGS,
    PROJECT_ROOT,
    REPO_ROOT,
    XML_ID,
    XI_NS,
    c14n,
    canonical_json,
    local_name,
    make_urn,
    nearest_mapped_ancestor,
    normalize,
    plain_text,
    reconstruct_csv,
    sha256_bytes,
    sha256_file,
)
from full_provenance import compile_full_provenance
from full_schema import (
    FULL_EXTRA_RECORD_TYPES,
    FULL_EXTRA_TABLES,
    build_full_schema,
    validate_full_schema,
)


DATASET_VERSION = "r004-dmoi4-id-full-v1"
WORKFLOW_ID = "DMD-ID-MB-0004"
PILOT_ROOT = BACKEND_ROOT / "pilot" / "graph-intro"
FULL_OUTPUT = BACKEND_ROOT / "full" / "dmoi4-id"
NAMESPACE_FILE = BACKEND_ROOT / "schema" / "namespace.json"

FULL_TABLE_ORDER = TABLE_ORDER[:-1] + FULL_EXTRA_TABLES + ["module_members"]
FULL_RECORD_TYPE = {**RECORD_TYPE, **FULL_EXTRA_RECORD_TYPES}
FULL_REFERENCE_FIELDS = REFERENCE_FIELDS | {
    "claim_id", "authority_file_revision_id", "target_file_revision_id",
    "target_entity_id", "operational_correction_id", "rights_rule_id",
    "controlling_rights_id", "operational_entity_id", "source_claim_id",
}

FULL_SEMANTIC_TAGS = set(SEMANTIC_TAGS) | {
    "book", "frontmatter", "preface", "chapter", "appendix", "backmatter",
    "idx",
}
STRUCTURAL_TAGS = {
    "book", "frontmatter", "preface", "chapter", "appendix", "backmatter",
}
INDEX_SURFACE_TAGS = {"h", "see"}
EXPECTED_WEBWORK_ALIASES = {f"webwork-{ordinal}" for ordinal in range(1, 244)}


def full_record(record_type: str, stable_key: str, status: str = "active", **fields):
    row = {
        "schema_name": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "record_type": record_type,
        "id": make_urn(record_type, stable_key),
        "stable_key": stable_key,
        "status": status,
        "recorded_at": RECORDED_AT,
        "workflow_id": WORKFLOW_ID,
        "supersedes_id": None,
    }
    row.update(fields)
    return normalize(row)


def table_index(tables):
    return {
        row["id"]: (table_name, row)
        for table_name in FULL_TABLE_ORDER
        for row in tables[table_name]
    }


def append_unique(tables, table_name, row, index):
    existing = index.get(row["id"])
    if existing is not None:
        if existing[0] != table_name:
            raise ValueError(f"record ID crosses tables: {row['id']}")
        return existing[1]
    tables[table_name].append(row)
    index[row["id"]] = (table_name, row)
    return row


def media_profile(relative: str):
    suffix = Path(relative).suffix.lower()
    if suffix == ".ptx":
        return "application/xml", "xml", "authored-source"
    if suffix == ".tex":
        return "text/x-tex", "text", "authored-asset"
    if suffix == ".pg":
        return "text/x-webwork-pg", "text", "interactive-source"
    raise ValueError(f"unexpected full-closure suffix: {relative}")


def replace_or_append(tables, table_name, row, index):
    """Upsert a full-edition view while retaining its stable pilot UUID."""

    existing = index.get(row["id"])
    if existing is None:
        return append_unique(tables, table_name, row, index)
    if existing[0] != table_name:
        raise ValueError(f"record ID crosses tables: {row['id']}")
    existing[1].clear()
    existing[1].update(row)
    return existing[1]


def add_semantic_relation(
    tables,
    index,
    relation_pairs,
    relation_type,
    from_id,
    to_id,
    ordinal,
    source_locator,
    assertion_method="source_topology",
    confidence="exact",
    strength="hard",
    edition_id=None,
    unique_pair=False,
):
    natural = (relation_type, from_id, to_id)
    if unique_pair and natural in relation_pairs:
        return next(
            row for row in tables["relations"]
            if (row["relation_type"], row["from_id"], row["to_id"]) == natural
        )
    stable = f"{relation_type}|{from_id}|{to_id}|{ordinal}|{source_locator}"
    row = full_record(
        "relation", stable, relation_type=relation_type, from_id=from_id,
        to_id=to_id, edition_id=edition_id, ordinal=ordinal,
        strength=strength, source_locator=source_locator,
        assertion_method=assertion_method, confidence=confidence,
    )
    row = append_unique(tables, "relations", row, index)
    relation_pairs.add(natural)
    return row


def close_module_foreign_keys(tables, index, module_id, role_by_table):
    """Add the minimal recursive FK closure for one preserved module.

    Full-record promotion may add a new reference to a UUID that did not exist
    in the pilot package.  The entity identity remains stable, but the module
    must gain that dependency before it can still call itself closed.
    """

    included = {
        row["entity_id"] for row in tables["module_members"]
        if row["module_id"] == module_id
    }
    initial = set(included)
    frontier = list(included)
    while frontier:
        entity_id = frontier.pop()
        table_name, entity = index[entity_id]
        for field in FULL_REFERENCE_FIELDS:
            value = entity.get(field)
            if value is None or value in included:
                continue
            if value not in index:
                raise ValueError(
                    f"module {module_id} entity {entity_id} has unresolved {field}={value}"
                )
            included.add(value)
            frontier.append(value)

    missing = sorted(
        included - initial,
        key=lambda entity_id: (
            FULL_TABLE_ORDER.index(index[entity_id][0]), entity_id
        ),
    )
    for ordinal, entity_id in enumerate(missing, 1):
        table_name = index[entity_id][0]
        member = full_record(
            "module_member", f"{module_id}|{entity_id}",
            module_id=module_id, entity_id=entity_id,
            role=role_by_table[table_name], required=True,
            order_path=f"998.{ordinal:08d}",
            inclusion_reason="recursive foreign-key closure after full-record promotion",
        )
        append_unique(tables, "module_members", member, index)
    return len(missing)


def _resolved_include(source_relative: str, href: str) -> str:
    resolved = posixpath.normpath(
        posixpath.join(posixpath.dirname(source_relative), href)
    )
    if resolved.startswith("../") or resolved.startswith("/"):
        raise ValueError(f"include leaves source root: {source_relative} -> {href}")
    return resolved


def _semantic_identity(element, tree, relative, source_edition_id, label_counts=None):
    source_xpath = tree.getpath(element)
    xml_id = element.get(XML_ID)
    label = element.get("label")
    if xml_id:
        basis = "pretext-xml-id"
        anchor = xml_id
        stable = f"unit|R004|xml-id|{xml_id}"
    elif label and (label_counts is None or label_counts[label] == 1):
        basis = "pretext-label-qualified"
        anchor = f"{relative}#{label}"
        stable = f"unit|R004|label|{relative}|{label}"
    elif label:
        basis = "pretext-duplicate-label-plus-xpath-v1"
        anchor = f"{relative}#{label}@{source_xpath}"
        stable = f"unit|R004|duplicate-label|{relative}|{label}|{source_xpath}"
    else:
        basis = "authority-xpath-fallback-v1"
        anchor = f"{relative}#{source_xpath}"
        stable = (
            f"unit|R004|fallback-v1|{source_edition_id}|"
            f"{relative}|{source_xpath}"
        )
    return stable, basis, anchor, xml_id, label, source_xpath


def _asset_revision(
    tables, index, asset, edition_id, file_revision_id, payload,
    source_asset_revision_id,
):
    digest = sha256_bytes(payload)
    row = full_record(
        "asset_revision", f"{asset['id']}|{edition_id}|{digest}",
        asset_id=asset["id"], edition_id=edition_id,
        file_revision_id=file_revision_id, bytes=len(payload), sha256=digest,
        source_asset_revision_id=source_asset_revision_id,
    )
    return replace_or_append(tables, "asset_revisions", row, index)


def expand_full_semantics(
    tables,
    index,
    state,
    resources,
    rights,
    editions,
    file_ids,
    source_revision_ids,
    target_revision_ids,
):
    """Expand the exact paired book into a deterministic semantic graph."""

    source_edition_id = editions["source"]
    target_edition_id = editions["translation"]
    opl_edition_id = editions["component-source"]
    dmoi_resource_id = resources["R004"]
    opl_resource_id = resources["R004-OPL"]
    source_rights_id = rights["DMD-RIGHTS-0001"]
    target_rights_id = rights["DMD-RIGHTS-0002"]
    opl_rights_id = rights["DMD-RIGHTS-0003"]
    relation_pairs = {
        (row["relation_type"], row["from_id"], row["to_id"])
        for row in tables["relations"]
    }

    # The curriculum registry makes A30 an external prerequisite of this B10 lane.
    program_id = tables["programs"][0]["id"]
    b10_course = next(row for row in tables["courses"] if row["course_key"] == "B10")
    a30_course = full_record(
        "course", "A30|external-prerequisite|2026-08-20", status="stub",
        program_id=program_id, course_key="A30",
        role="precalculus-and-trigonometry-external-prerequisite",
        order_key="A30",
    )
    a30_course = replace_or_append(tables, "courses", a30_course, index)
    add_semantic_relation(
        tables, index, relation_pairs, "prerequisite_for",
        a30_course["id"], b10_course["id"], 1,
        "C:/Users/Floris/Downloads/curriculum.json#dependencies:A30->B10",
        "curriculum-registry-1.0.0", "exact", "hard",
        unique_pair=True,
    )

    parser = etree.XMLParser(
        remove_blank_text=False, resolve_entities=False, no_network=True
    )
    models = []
    for manifest_ordinal, pair in enumerate(state["pairs"], 1):
        relative = pair["target_relative_path"]
        if pair["component"] != "dmoi" or not relative.endswith(".ptx"):
            continue
        source_path = PROJECT_ROOT / pair["authority_locator"]
        target_path = REPO_ROOT / relative
        models.append({
            "manifest_ordinal": manifest_ordinal,
            "relative": relative,
            "pair": pair,
            "source_tree": etree.parse(str(source_path), parser),
            "target_tree": etree.parse(str(target_path), parser),
        })
    if len(models) != 109:
        raise ValueError(f"semantic PTX model count is {len(models)}, expected 109")
    model_by_relative = {model["relative"]: model for model in models}

    source_unit_by_elem = {}
    target_unit_by_elem = {}
    unit_info = []
    unit_by_xml_id = {}
    reader_unit_count = 0
    index_entry_count = 0
    for model in models:
        source_elements = [
            element for element in model["source_tree"].getroot().iter()
            if isinstance(element.tag, str)
            and local_name(element) in FULL_SEMANTIC_TAGS
        ]
        target_elements = [
            element for element in model["target_tree"].getroot().iter()
            if isinstance(element.tag, str)
            and local_name(element) in FULL_SEMANTIC_TAGS
        ]
        if [local_name(element) for element in source_elements] != [
            local_name(element) for element in target_elements
        ]:
            raise ValueError(f"full semantic topology drift in {model['relative']}")
        label_counts = defaultdict(int)
        for element in source_elements:
            if element.get("label"):
                label_counts[element.get("label")] += 1
        for semantic_ordinal, (source_el, target_el) in enumerate(
            zip(source_elements, target_elements), 1
        ):
            stable, basis, anchor, xml_id, label, source_xpath = _semantic_identity(
                source_el, model["source_tree"], model["relative"],
                source_edition_id, label_counts,
            )
            tag = local_name(source_el)
            unit_kind = "index_entry" if tag == "idx" else tag
            row = full_record(
                "unit", stable, resource_id=dmoi_resource_id,
                unit_kind=unit_kind, identity_basis=basis,
                identity_anchor=anchor, source_local_id=xml_id,
                source_label=label, source_path=model["relative"],
                source_xml_path=source_xpath,
                first_edition_id=source_edition_id,
                rights_default_id=source_rights_id,
            )
            row = replace_or_append(tables, "units", row, index)
            source_unit_by_elem[id(source_el)] = row["id"]
            target_unit_by_elem[id(target_el)] = row["id"]
            if xml_id:
                if xml_id in unit_by_xml_id and unit_by_xml_id[xml_id] != row["id"]:
                    raise ValueError(f"duplicate semantic xml:id {xml_id}")
                unit_by_xml_id[xml_id] = row["id"]
            if tag == "idx":
                index_entry_count += 1
            else:
                reader_unit_count += 1
            unit_info.append({
                "model": model, "source": source_el, "target": target_el,
                "unit": row, "tag": tag,
                "semantic_ordinal": semantic_ordinal,
            })

            # All units get direct, edition-qualified XPath aliases; native IDs
            # and labels remain additional aliases rather than replacing them.
            aliases = [
                (
                    "authority-xpath", source_xpath, source_edition_id,
                    f"{row['id']}|authority-xpath|{model['relative']}|{source_xpath}",
                ),
                (
                    "target-xpath", model["target_tree"].getpath(target_el),
                    target_edition_id,
                    f"{row['id']}|target-xpath|{model['relative']}|"
                    f"{model['target_tree'].getpath(target_el)}",
                ),
            ]
            for scheme, attribute in (
                ("pretext-xml-id", XML_ID), ("pretext-label", "label")
            ):
                source_value = source_el.get(attribute)
                target_value = target_el.get(attribute)
                if source_value:
                    aliases.append((
                        scheme, source_value, source_edition_id,
                        f"{row['id']}|{scheme}|{model['relative']}|{source_value}",
                    ))
                if target_value:
                    aliases.append((
                        scheme, target_value, target_edition_id,
                        f"{row['id']}|{scheme}|{model['relative']}|"
                        f"{target_value}|{target_edition_id}",
                    ))
            for scheme, value, edition_id, alias_stable in aliases:
                alias = full_record(
                    "alias", alias_stable, entity_id=row["id"], scheme=scheme,
                    value=value, edition_id=edition_id,
                    scope=model["relative"],
                    unique_in_scope=(
                        not (scheme == "pretext-label" and label_counts[value] > 1)
                    ),
                )
                replace_or_append(tables, "aliases", alias, index)

    if reader_unit_count != 2467 or index_entry_count != 840:
        raise ValueError(
            f"unit floors drift: reader={reader_unit_count}, index={index_entry_count}"
        )

    # Resolve cross-file hierarchy through the exact authority XInclude tree.
    source_parent_edge = {
        edge["target_path"]: edge for edge in state["source_edges"]
        if edge["target_path"].endswith(".ptx")
    }
    include_parent_by_file = {}
    parent_unit_by_unit = {}
    for model in models:
        relative = model["relative"]
        include_parent = None
        if relative in source_parent_edge:
            edge = source_parent_edge[relative]
            parent_model = model_by_relative[edge["source_path"]]
            matching = []
            for include in parent_model["source_tree"].xpath(
                "//*[local-name()='include' and namespace-uri()=$ns]", ns=XI_NS
            ):
                if _resolved_include(edge["source_path"], include.get("href")) == relative:
                    matching.append(include)
            if len(matching) != 1:
                raise ValueError(
                    f"expected one authority include for {relative}, got {len(matching)}"
                )
            include_parent = nearest_mapped_ancestor(
                matching[0], source_unit_by_elem
            )
            if include_parent is None:
                include_parent = include_parent_by_file.get(edge["source_path"])
        include_parent_by_file[relative] = include_parent
        for info in [item for item in unit_info if item["model"] is model]:
            parent_id = nearest_mapped_ancestor(info["source"], source_unit_by_elem)
            if parent_id is None:
                parent_id = include_parent
            parent_unit_by_unit[info["unit"]["id"]] = parent_id

    root_units = [
        info for info in unit_info
        if parent_unit_by_unit[info["unit"]["id"]] is None
    ]
    if len(root_units) != 1 or root_units[0]["unit"]["identity_anchor"] != "dmoi4":
        raise ValueError("full semantic hierarchy does not have exact dmoi4 root")
    root_unit_id = root_units[0]["unit"]["id"]

    sibling_counter = defaultdict(int)
    source_occurrence_by_unit = {}
    target_occurrence_by_unit = {}
    for info in unit_info:
        model = info["model"]
        unit_id = info["unit"]["id"]
        parent_id = parent_unit_by_unit[unit_id]
        sibling_counter[parent_id] += 1
        sibling_ordinal = sibling_counter[parent_id]
        order_path = (
            f"{model['manifest_ordinal']:04d}.{info['semantic_ordinal']:06d}"
        )
        source_occurrence = full_record(
            "occurrence",
            f"{unit_id}|{source_edition_id}|{model['relative']}",
            unit_id=unit_id, edition_id=source_edition_id, locale="en-US",
            file_revision_id=source_revision_ids[model["relative"]],
            parent_occurrence_id=None, sibling_ordinal=sibling_ordinal,
            order_path=order_path,
            xml_path=model["source_tree"].getpath(info["source"]),
            subtree_sha256=sha256_bytes(c14n(info["source"])),
            source_occurrence_id=None, reader_visibility="reader-facing",
            translation_state="source_frozen",
        )
        source_occurrence = replace_or_append(
            tables, "occurrences", source_occurrence, index
        )
        target_occurrence = full_record(
            "occurrence",
            f"{unit_id}|{target_edition_id}|{model['relative']}",
            unit_id=unit_id, edition_id=target_edition_id, locale="id-ID",
            file_revision_id=target_revision_ids[model["relative"]],
            parent_occurrence_id=None, sibling_ordinal=sibling_ordinal,
            order_path=order_path,
            xml_path=model["target_tree"].getpath(info["target"]),
            subtree_sha256=sha256_bytes(c14n(info["target"])),
            source_occurrence_id=source_occurrence["id"],
            reader_visibility="reader-facing", translation_state="published",
        )
        target_occurrence = replace_or_append(
            tables, "occurrences", target_occurrence, index
        )
        source_occurrence_by_unit[unit_id] = source_occurrence
        target_occurrence_by_unit[unit_id] = target_occurrence

    for unit_id, parent_id in parent_unit_by_unit.items():
        if parent_id is not None:
            source_occurrence_by_unit[unit_id]["parent_occurrence_id"] = (
                source_occurrence_by_unit[parent_id]["id"]
            )
            target_occurrence_by_unit[unit_id]["parent_occurrence_id"] = (
                target_occurrence_by_unit[parent_id]["id"]
            )
            add_semantic_relation(
                tables, index, relation_pairs, "contains", parent_id, unit_id,
                source_occurrence_by_unit[unit_id]["sibling_ordinal"],
                "full authority XInclude/element topology",
                unique_pair=True,
            )
        add_semantic_relation(
            tables, index, relation_pairs, "translates",
            source_occurrence_by_unit[unit_id]["id"],
            target_occurrence_by_unit[unit_id]["id"], 1,
            "source/target paired topology", unique_pair=True,
        )

    siblings = defaultdict(list)
    for info in unit_info:
        siblings[parent_unit_by_unit[info["unit"]["id"]]].append(
            info["unit"]["id"]
        )
    for parent_id, ordered in siblings.items():
        for ordinal, (left, right) in enumerate(zip(ordered, ordered[1:]), 1):
            add_semantic_relation(
                tables, index, relation_pairs, "precedes", left, right,
                ordinal, "full authority document order", unique_pair=True,
            )

    # Every physical PG component is an asset. The 96 structured-authored
    # WeBWorK nodes receive equivalent inline assets below.
    pg_asset_by_target = {}
    for pair in state["pairs"]:
        relative = pair["target_relative_path"]
        if not relative.endswith(".pg"):
            continue
        if pair["component"] == "opl":
            stable = f"R004|opl-pg|{pair['official_repo_path']}"
            resource_id = opl_resource_id
            canonical_path = pair["official_repo_path"]
            default_rights = opl_rights_id
            authority_edition_id = opl_edition_id
        else:
            stable = f"R004|dmoi-pg|{relative}"
            resource_id = dmoi_resource_id
            canonical_path = relative
            default_rights = source_rights_id
            authority_edition_id = source_edition_id
        asset = full_record(
            "asset", stable, resource_id=resource_id, asset_kind="webwork-pg",
            canonical_path_or_uri=canonical_path,
            media_type="text/x-webwork-pg", rights_default_id=default_rights,
        )
        asset = replace_or_append(tables, "assets", asset, index)
        source_revision = full_record(
            "asset_revision",
            f"{asset['id']}|{authority_edition_id}|{pair['authority_sha256']}",
            asset_id=asset["id"], edition_id=authority_edition_id,
            file_revision_id=source_revision_ids[relative],
            bytes=pair["authority_bytes"], sha256=pair["authority_sha256"],
            source_asset_revision_id=None,
        )
        source_revision = replace_or_append(
            tables, "asset_revisions", source_revision, index
        )
        target_revision = full_record(
            "asset_revision",
            f"{asset['id']}|{target_edition_id}|{pair['target_sha256']}",
            asset_id=asset["id"], edition_id=target_edition_id,
            file_revision_id=target_revision_ids[relative],
            bytes=pair["target_bytes"], sha256=pair["target_sha256"],
            source_asset_revision_id=source_revision["id"],
        )
        replace_or_append(tables, "asset_revisions", target_revision, index)
        pg_asset_by_target[relative] = asset["id"]

    # Inline images are exact paired assets before segment placeholders refer to them.
    source_image_asset = {}
    target_image_asset = {}
    image_ordinal_by_unit = defaultdict(int)
    for model in models:
        source_images = [
            element for element in model["source_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "image"
        ]
        target_images = [
            element for element in model["target_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "image"
        ]
        if len(source_images) != len(target_images):
            raise ValueError(f"image topology drift in {model['relative']}")
        for source_image, target_image in zip(source_images, target_images):
            owner = nearest_mapped_ancestor(source_image, source_unit_by_elem)
            if owner is None:
                owner = include_parent_by_file[model["relative"]]
            if owner is None:
                raise ValueError(f"unowned image in {model['relative']}")
            image_ordinal_by_unit[owner] += 1
            source_xpath = model["source_tree"].getpath(source_image)
            anchor = (
                source_image.get(XML_ID) or source_image.get("label") or source_xpath
            )
            asset = full_record(
                "asset", f"R004|inline-image|{model['relative']}|{anchor}",
                resource_id=dmoi_resource_id, asset_kind="inline-latex-image",
                canonical_path_or_uri=f"{model['relative']}#{source_xpath}",
                media_type="application/x-pretext-latex-image",
                rights_default_id=source_rights_id,
            )
            asset = replace_or_append(tables, "assets", asset, index)
            source_asset_revision = _asset_revision(
                tables, index, asset, source_edition_id,
                source_revision_ids[model["relative"]], c14n(source_image), None,
            )
            _asset_revision(
                tables, index, asset, target_edition_id,
                target_revision_ids[model["relative"]], c14n(target_image),
                source_asset_revision["id"],
            )
            source_image_asset[(model["relative"], source_xpath)] = asset["id"]
            target_image_asset[(
                model["relative"], model["target_tree"].getpath(target_image)
            )] = asset["id"]
            add_semantic_relation(
                tables, index, relation_pairs, "uses_asset", owner, asset["id"],
                image_ordinal_by_unit[owner],
                f"{model['relative']}#{source_xpath}", unique_pair=True,
            )
    if len(source_image_asset) != 230:
        raise ValueError(f"image asset count {len(source_image_asset)} != 230")

    # Base prose segments: 6,139 pair at exact XPath, with one known relocated
    # frontmatter shortdescription; 17 target-only local/accessibility additions.
    segment_ordinal_by_unit = defaultdict(int)
    source_segment_by_elem = {}
    target_segment_by_elem = {}
    paired_segments = []
    target_only_segments = []
    exact_segment_pairs = 0
    relocated_segment_pairs = 0
    for model in models:
        source_segments = [
            element for element in model["source_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) in SEGMENT_TAGS
        ]
        target_segments = [
            element for element in model["target_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) in SEGMENT_TAGS
        ]
        target_at_path = {
            model["target_tree"].getpath(element): element
            for element in target_segments
        }
        matched_targets = set()
        unresolved_sources = []
        resolved = []
        for source_segment in source_segments:
            source_xpath = model["source_tree"].getpath(source_segment)
            candidate = target_at_path.get(source_xpath)
            if candidate is not None and local_name(candidate) == local_name(source_segment):
                resolved.append((source_segment, candidate, "exact-xpath"))
                matched_targets.add(id(candidate))
                exact_segment_pairs += 1
            else:
                unresolved_sources.append(source_segment)
        for source_segment in unresolved_sources:
            candidates = [
                element for element in target_segments
                if id(element) not in matched_targets
                and local_name(element) == local_name(source_segment)
            ]
            if not candidates:
                raise ValueError(
                    f"source segment lost in {model['relative']}: "
                    f"{model['source_tree'].getpath(source_segment)}"
                )
            candidate = max(
                candidates,
                key=lambda element: SequenceMatcher(
                    None, plain_text(source_segment), plain_text(element),
                    autojunk=False,
                ).ratio(),
            )
            resolved.append((source_segment, candidate, "relocated-same-kind"))
            matched_targets.add(id(candidate))
            relocated_segment_pairs += 1
        resolved.sort(key=lambda pair: source_segments.index(pair[0]))

        for source_segment, target_segment, pairing_method in resolved:
            unit_id = nearest_mapped_ancestor(
                source_segment, source_unit_by_elem
            )
            if unit_id is None:
                unit_id = include_parent_by_file[model["relative"]]
            if unit_id is None:
                raise ValueError(f"unowned segment in {model['relative']}")
            segment_ordinal_by_unit[unit_id] += 1
            source_xpath = model["source_tree"].getpath(source_segment)
            stable = (
                f"{unit_id}|{source_edition_id}|pretext-block-v1|"
                f"{model['relative']}|{source_xpath}"
            )
            segment = full_record(
                "segment", stable, unit_id=unit_id,
                segment_kind=local_name(source_segment),
                segmentation_profile="pretext-block-v1",
                identity_anchor=source_xpath,
                ordinal=segment_ordinal_by_unit[unit_id],
            )
            segment = replace_or_append(tables, "segments", segment, index)
            source_payload = c14n(source_segment).decode("utf-8")
            target_payload = c14n(target_segment).decode("utf-8")
            source_variant = full_record(
                "segment_variant",
                f"{segment['id']}|{source_edition_id}|source",
                segment_id=segment["id"], edition_id=source_edition_id,
                locale="en-US", role="source", format="pretext-c14n",
                payload=source_payload,
                payload_sha256=sha256_bytes(source_payload.encode("utf-8")),
                source_variant_id=None, translation_state="source_frozen",
                rights_id=source_rights_id,
            )
            source_variant = replace_or_append(
                tables, "segment_variants", source_variant, index
            )
            target_variant = full_record(
                "segment_variant",
                f"{segment['id']}|{target_edition_id}|translation",
                segment_id=segment["id"], edition_id=target_edition_id,
                locale="id-ID", role="translation", format="pretext-c14n",
                payload=target_payload,
                payload_sha256=sha256_bytes(target_payload.encode("utf-8")),
                source_variant_id=source_variant["id"],
                translation_state="published", rights_id=target_rights_id,
            )
            target_variant = replace_or_append(
                tables, "segment_variants", target_variant, index
            )
            source_segment_by_elem[id(source_segment)] = segment["id"]
            target_segment_by_elem[id(target_segment)] = segment["id"]
            paired_segments.append({
                "model": model, "segment": segment,
                "source": source_segment, "target": target_segment,
                "source_variant": source_variant,
                "target_variant": target_variant,
                "pairing_method": pairing_method,
            })

        for target_segment in target_segments:
            if id(target_segment) in matched_targets:
                continue
            unit_id = nearest_mapped_ancestor(
                target_segment, target_unit_by_elem
            )
            if unit_id is None:
                unit_id = include_parent_by_file[model["relative"]]
            if unit_id is None:
                raise ValueError(f"unowned target-only segment in {model['relative']}")
            segment_ordinal_by_unit[unit_id] += 1
            target_xpath = model["target_tree"].getpath(target_segment)
            inside_image = any(
                isinstance(ancestor.tag, str) and local_name(ancestor) == "image"
                for ancestor in target_segment.iterancestors()
            )
            profile = (
                "pretext-block-v1-accessibility-addition"
                if inside_image else "pretext-block-v1-local-edition-addition"
            )
            role = "accessibility-addition" if inside_image else "local-edition-addition"
            stable = (
                f"{unit_id}|accessibility-addition|{model['relative']}|{target_xpath}"
                if inside_image else
                f"{unit_id}|local-edition-addition|{model['relative']}|{target_xpath}"
            )
            segment = full_record(
                "segment", stable, unit_id=unit_id,
                segment_kind=local_name(target_segment),
                segmentation_profile=profile, identity_anchor=target_xpath,
                ordinal=segment_ordinal_by_unit[unit_id],
            )
            segment = replace_or_append(tables, "segments", segment, index)
            target_payload = c14n(target_segment).decode("utf-8")
            target_variant = full_record(
                "segment_variant",
                f"{segment['id']}|{target_edition_id}|{role}",
                segment_id=segment["id"], edition_id=target_edition_id,
                locale="id-ID", role=role, format="pretext-c14n",
                payload=target_payload,
                payload_sha256=sha256_bytes(target_payload.encode("utf-8")),
                source_variant_id=None, translation_state="published",
                rights_id=target_rights_id,
            )
            target_variant = replace_or_append(
                tables, "segment_variants", target_variant, index
            )
            target_segment_by_elem[id(target_segment)] = segment["id"]
            target_only_segments.append({
                "model": model, "segment": segment,
                "target": target_segment, "target_variant": target_variant,
            })

    if exact_segment_pairs != 6139 or relocated_segment_pairs != 1:
        raise ValueError(
            f"base segment pairing drift: exact={exact_segment_pairs}, "
            f"relocated={relocated_segment_pairs}"
        )
    if len(paired_segments) != 6140 or len(target_only_segments) != 17:
        raise ValueError(
            f"base segment totals drift: paired={len(paired_segments)}, "
            f"target-only={len(target_only_segments)}"
        )

    # Index entries are locale-neutral units; each h/see child is an
    # overlapping translatable segment. One h->see semantic correction remains
    # exact in the source/target C14N and is bound by the correction layer.
    index_surface_pairs = 0
    index_role_deltas = 0
    for info in [item for item in unit_info if item["tag"] == "idx"]:
        source_surfaces = [
            element for element in info["source"].iterdescendants()
            if isinstance(element.tag, str)
            and local_name(element) in INDEX_SURFACE_TAGS
        ]
        target_surfaces = [
            element for element in info["target"].iterdescendants()
            if isinstance(element.tag, str)
            and local_name(element) in INDEX_SURFACE_TAGS
        ]
        if len(source_surfaces) != len(target_surfaces):
            raise ValueError("index child-surface count drift")
        for source_surface, target_surface in zip(source_surfaces, target_surfaces):
            unit_id = info["unit"]["id"]
            segment_ordinal_by_unit[unit_id] += 1
            source_xpath = info["model"]["source_tree"].getpath(source_surface)
            segment = full_record(
                "segment",
                f"{unit_id}|{source_edition_id}|pretext-index-surface-v1|"
                f"{info['model']['relative']}|{source_xpath}",
                unit_id=unit_id, segment_kind=local_name(source_surface),
                segmentation_profile="pretext-index-surface-v1",
                identity_anchor=source_xpath,
                ordinal=segment_ordinal_by_unit[unit_id],
            )
            segment = replace_or_append(tables, "segments", segment, index)
            source_payload = c14n(source_surface).decode("utf-8")
            target_payload = c14n(target_surface).decode("utf-8")
            source_variant = full_record(
                "segment_variant",
                f"{segment['id']}|{source_edition_id}|source",
                segment_id=segment["id"], edition_id=source_edition_id,
                locale="en-US", role="source", format="pretext-c14n",
                payload=source_payload,
                payload_sha256=sha256_bytes(source_payload.encode("utf-8")),
                source_variant_id=None, translation_state="source_frozen",
                rights_id=source_rights_id,
            )
            source_variant = replace_or_append(
                tables, "segment_variants", source_variant, index
            )
            role = "translation"
            if local_name(source_surface) != local_name(target_surface):
                role = "translation-semantic-role-correction"
                index_role_deltas += 1
            target_variant = full_record(
                "segment_variant",
                f"{segment['id']}|{target_edition_id}|translation",
                segment_id=segment["id"], edition_id=target_edition_id,
                locale="id-ID", role=role, format="pretext-c14n",
                payload=target_payload,
                payload_sha256=sha256_bytes(target_payload.encode("utf-8")),
                source_variant_id=source_variant["id"],
                translation_state="published", rights_id=target_rights_id,
            )
            target_variant = replace_or_append(
                tables, "segment_variants", target_variant, index
            )
            source_segment_by_elem[id(source_surface)] = segment["id"]
            target_segment_by_elem[id(target_surface)] = segment["id"]
            paired_segments.append({
                "model": info["model"], "segment": segment,
                "source": source_surface, "target": target_surface,
                "source_variant": source_variant,
                "target_variant": target_variant,
                "pairing_method": "index-child-order",
            })
            index_surface_pairs += 1
    if index_surface_pairs != 1180 or index_role_deltas != 1:
        raise ValueError(
            f"index surface drift: pairs={index_surface_pairs}, "
            f"role_deltas={index_role_deltas}"
        )

    # Protected topology. Three source m nodes deliberately become display md
    # blocks; seven extra target m nodes are explicit correction/delta records,
    # never fabricated as placeholders with fake source bytes.
    protected_layout_splits = 0
    protected_target_additions = 0
    for pair in paired_segments[:6140]:
        source_nodes = [
            element for element in pair["source"].iterdescendants()
            if isinstance(element.tag, str)
            and local_name(element) in PROTECTED_TAGS
        ]
        target_nodes = [
            element for element in pair["target"].iterdescendants()
            if isinstance(element.tag, str)
            and local_name(element) in PROTECTED_TAGS
        ]
        aligned = []
        target_only = []
        source_tags = [local_name(element) for element in source_nodes]
        target_tags = [local_name(element) for element in target_nodes]
        if source_tags == target_tags:
            aligned = [
                (source, target, "preserve protected topology")
                for source, target in zip(source_nodes, target_nodes)
            ]
        elif target_tags.count("md") == 1 and source_tags.count("md") == 0:
            md_index = target_tags.index("md")
            md_node = target_nodes[md_index]
            nested_ids = {id(element) for element in md_node.iterdescendants()}
            candidates = [
                (ordinal, element) for ordinal, element in enumerate(source_nodes)
                if local_name(element) == "m"
            ]
            if not candidates:
                raise ValueError("m-to-md topology delta lacks source m")
            source_md_index, source_md = max(
                candidates,
                key=lambda item: SequenceMatcher(
                    None, plain_text(item[1]), plain_text(md_node), autojunk=False
                ).ratio(),
            )
            remaining_source = [
                (ordinal, element) for ordinal, element in enumerate(source_nodes)
                if ordinal != source_md_index
            ]
            remaining_target = [
                element for ordinal, element in enumerate(target_nodes)
                if ordinal != md_index and id(element) not in nested_ids
            ]
            if [local_name(element) for _, element in remaining_source] != [
                local_name(element) for element in remaining_target
            ]:
                raise ValueError("unresolved protected topology around m-to-md split")
            target_iter = iter(remaining_target)
            for ordinal, source in enumerate(source_nodes):
                if ordinal == source_md_index:
                    aligned.append((
                        source, md_node,
                        "protected-topology-delta:m-to-md-layout-split; "
                        "target md C14N includes its nested mrow nodes",
                    ))
                    protected_layout_splits += 1
                else:
                    aligned.append((
                        source, next(target_iter), "preserve protected topology"
                    ))
        else:
            matcher = SequenceMatcher(
                a=source_tags, b=target_tags, autojunk=False
            )
            for opcode, a0, a1, b0, b1 in matcher.get_opcodes():
                if opcode == "equal":
                    aligned.extend(
                        (source, target, "preserve protected topology")
                        for source, target in zip(
                            source_nodes[a0:a1], target_nodes[b0:b1]
                        )
                    )
                elif opcode == "insert" and all(
                    local_name(element) == "m" for element in target_nodes[b0:b1]
                ):
                    target_only.extend(target_nodes[b0:b1])
                else:
                    raise ValueError(
                        f"unsupported protected topology delta in "
                        f"{pair['model']['relative']}#"
                        f"{pair['model']['source_tree'].getpath(pair['source'])}: "
                        f"{opcode} {source_tags[a0:a1]} -> {target_tags[b0:b1]}"
                    )
        if len(aligned) != len(source_nodes):
            raise ValueError("protected alignment did not retain every source node")
        for placeholder_ordinal, (source_node, target_node, policy) in enumerate(
            aligned, 1
        ):
            source_xml = c14n(source_node).decode("utf-8")
            target_xml = c14n(target_node).decode("utf-8")
            referenced_entity_id = None
            kind = local_name(source_node)
            if kind == "xref" and source_node.get("ref"):
                referenced_entity_id = unit_by_xml_id.get(source_node.get("ref"))
            elif kind == "image":
                referenced_entity_id = source_image_asset.get((
                    pair["model"]["relative"],
                    pair["model"]["source_tree"].getpath(source_node),
                ))
            elif id(source_node) in source_unit_by_elem:
                referenced_entity_id = source_unit_by_elem[id(source_node)]
            placeholder = full_record(
                "placeholder",
                f"{pair['segment']['id']}|{placeholder_ordinal}|{kind}",
                segment_id=pair["segment"]["id"], ordinal=placeholder_ordinal,
                token=f"{{{{PTX:{placeholder_ordinal:04d}:{kind}}}}}",
                kind=kind, source_xml_c14n=source_xml,
                source_sha256=sha256_bytes(source_xml.encode("utf-8")),
                target_xml_c14n=target_xml,
                target_sha256=sha256_bytes(target_xml.encode("utf-8")),
                referenced_entity_id=referenced_entity_id,
                translation_policy=policy,
            )
            replace_or_append(tables, "placeholders", placeholder, index)
        for delta_ordinal, target_node in enumerate(target_only, 1):
            target_xml = c14n(target_node).decode("utf-8")
            target_xpath = pair["model"]["target_tree"].getpath(target_node)
            correction = full_record(
                "correction",
                f"semantic-protected-target-only|{pair['segment']['id']}|"
                f"{target_xpath}",
                source_edition_id=source_edition_id,
                affected_id=pair["segment"]["id"],
                category="protected_topology_target_addition",
                original_payload_sha256=None,
                replacement_payload_sha256=sha256_bytes(
                    target_xml.encode("utf-8")
                ),
                rationale=(
                    "Exact target-only protected <m> node; source node is absent. "
                    f"Target C14N: {target_xml}"
                ),
                evidence_locator=(
                    f"repo/{pair['model']['relative']}#{target_xpath}"
                ),
                local_state="published",
                upstream_disposition="translation_semantic_delta_not_upstream_error",
                upstream_url=None,
            )
            correction = replace_or_append(
                tables, "corrections", correction, index
            )
            add_semantic_relation(
                tables, index, relation_pairs, "corrects", correction["id"],
                pair["segment"]["id"], delta_ordinal,
                correction["evidence_locator"],
                "exact-protected-c14n-delta", "exact", "hard",
            )
            protected_target_additions += 1
    if protected_layout_splits != 3 or protected_target_additions != 7:
        raise ValueError(
            f"protected delta floor drift: layout={protected_layout_splits}, "
            f"target-only={protected_target_additions}"
        )

    # Accessibility annotations point to the exact target segment for every
    # image description/shortdescription; every one of the 230 images is covered.
    accessibility_by_asset = defaultdict(int)
    for model in models:
        target_images = [
            element for element in model["target_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "image"
        ]
        for target_image in target_images:
            asset_id = target_image_asset[(
                model["relative"], model["target_tree"].getpath(target_image)
            )]
            descriptions = [
                element for element in target_image.iterdescendants()
                if isinstance(element.tag, str)
                and local_name(element) in {"description", "shortdescription"}
            ]
            for annotation_ordinal, description in enumerate(descriptions, 1):
                segment_id = target_segment_by_elem.get(id(description))
                if segment_id is None:
                    raise ValueError(
                        f"accessibility surface lacks segment in {model['relative']}"
                    )
                stable = (
                    f"{asset_id}|{local_name(description)}|{annotation_ordinal}"
                )
                existing_id = make_urn("accessibility", stable)
                existing = index.get(existing_id)
                existing_correction = (
                    existing[1].get("correction_id") if existing else None
                )
                annotation = full_record(
                    "accessibility", stable, target_id=asset_id,
                    kind=local_name(description), locale="id-ID",
                    segment_id=segment_id,
                    provenance="translated source or declared local accessibility addition",
                    correction_id=existing_correction, status="published",
                )
                replace_or_append(
                    tables, "accessibility", annotation, index
                )
                accessibility_by_asset[asset_id] += 1
    if len(accessibility_by_asset) != 230 or sum(accessibility_by_asset.values()) != 235:
        raise ValueError(
            f"accessibility floor drift: images={len(accessibility_by_asset)}, "
            f"annotations={sum(accessibility_by_asset.values())}"
        )

    info_by_source_elem = {id(info["source"]): info for info in unit_info}
    webwork_info = [info for info in unit_info if info["tag"] == "webwork"]
    ww_map_path = PROJECT_ROOT / "qa" / "WEBWORK_243_ID_MAP.csv"
    with ww_map_path.open("r", encoding="utf-8-sig", newline="") as handle:
        ww_rows = list(csv.DictReader(handle))
    ww_rows.sort(key=lambda row: int(row["ordinal"]))
    if len(webwork_info) != 243 or len(ww_rows) != 243:
        raise ValueError("WeBWorK unit/map count is not exact 243")
    local_ww_counter = defaultdict(int)
    for info, ww in zip(webwork_info, ww_rows):
        relative = info["model"]["relative"]
        local_ww_counter[relative] += 1
        if (
            ww["ptx_path"].removeprefix("repo/") != relative
            or int(ww["ptx_local_ordinal"]) != local_ww_counter[relative]
        ):
            raise ValueError(
                f"WeBWorK document-order map drift at {ww['expected_generated_id']}"
            )
        unit_id = info["unit"]["id"]
        alias = full_record(
            "alias",
            f"{unit_id}|pretext-2.27-generated-webwork|"
            f"{ww['expected_generated_id']}",
            entity_id=unit_id, scheme="pretext-2.27-generated-webwork",
            value=ww["expected_generated_id"], edition_id=target_edition_id,
            scope="complete active document order", unique_in_scope=True,
        )
        alias = replace_or_append(tables, "aliases", alias, index)
        if ww["target_local_path"]:
            target_relative = ww["target_local_path"].removeprefix("repo/")
            source_asset_id = pg_asset_by_target[target_relative]
        else:
            source_xpath = info["model"]["source_tree"].getpath(info["source"])
            asset = full_record(
                "asset",
                f"R004|webwork-authored|{relative}|{source_xpath}",
                resource_id=dmoi_resource_id,
                asset_kind="webwork-pretext-authored",
                canonical_path_or_uri=f"{relative}#{source_xpath}",
                media_type="application/x-pretext-webwork",
                rights_default_id=source_rights_id,
            )
            asset = replace_or_append(tables, "assets", asset, index)
            source_asset_revision = _asset_revision(
                tables, index, asset, source_edition_id,
                source_revision_ids[relative], c14n(info["source"]), None,
            )
            _asset_revision(
                tables, index, asset, target_edition_id,
                target_revision_ids[relative], c14n(info["target"]),
                source_asset_revision["id"],
            )
            source_asset_id = asset["id"]
        interactive = full_record(
            "interactive",
            f"{unit_id}|webwork|{ww['expected_generated_id']}",
            unit_id=unit_id, engine="webwork",
            source_asset_id=source_asset_id, generated_alias_id=alias["id"],
            fallback_unit_id=parent_unit_by_unit[unit_id],
            service_dependency_id=None, offline_capable=False,
            static_qa_state="published static representation admitted",
            live_runtime_state="not re-exercised by backend generator",
            authoring_kind=ww["kind"],
        )
        replace_or_append(tables, "interactives", interactive, index)
        add_semantic_relation(
            tables, index, relation_pairs, "uses_asset", unit_id,
            source_asset_id, 1,
            ww["target_local_path"] or f"repo/{relative}#{info['model']['target_tree'].getpath(info['target'])}",
            unique_pair=True,
        )

    def add_code_component(info, engine, authoring_kind, alias_scheme, alias_value,
                           asset_kind, media_type, stable_suffix, offline_capable):
        model = info["model"]
        unit_id = info["unit"]["id"]
        source_xpath = model["source_tree"].getpath(info["source"])
        alias = full_record(
            "alias", f"{unit_id}|{alias_scheme}|{alias_value}|{target_edition_id}",
            entity_id=unit_id, scheme=alias_scheme, value=alias_value,
            edition_id=target_edition_id, scope=model["relative"],
            unique_in_scope=True,
        )
        alias = replace_or_append(tables, "aliases", alias, index)
        asset = full_record(
            "asset", f"R004|{stable_suffix}|{model['relative']}|{source_xpath}",
            resource_id=dmoi_resource_id, asset_kind=asset_kind,
            canonical_path_or_uri=f"{model['relative']}#{source_xpath}",
            media_type=media_type, rights_default_id=source_rights_id,
        )
        asset = replace_or_append(tables, "assets", asset, index)
        source_asset_revision = _asset_revision(
            tables, index, asset, source_edition_id,
            source_revision_ids[model["relative"]], c14n(info["source"]), None,
        )
        _asset_revision(
            tables, index, asset, target_edition_id,
            target_revision_ids[model["relative"]], c14n(info["target"]),
            source_asset_revision["id"],
        )
        interactive = full_record(
            "interactive", f"{unit_id}|{engine}|{alias_value}",
            unit_id=unit_id, engine=engine, source_asset_id=asset["id"],
            generated_alias_id=alias["id"],
            fallback_unit_id=parent_unit_by_unit[unit_id],
            service_dependency_id=None, offline_capable=offline_capable,
            static_qa_state="published static/source representation admitted",
            live_runtime_state="not re-exercised by backend generator",
            authoring_kind=authoring_kind,
        )
        replace_or_append(tables, "interactives", interactive, index)
        add_semantic_relation(
            tables, index, relation_pairs, "uses_asset", unit_id, asset["id"],
            1, f"{model['relative']}#{source_xpath}", unique_pair=True,
        )

    program_info = [info for info in unit_info if info["tag"] == "program"]
    if len(program_info) != 6:
        raise ValueError(f"Python program count {len(program_info)} != 6")
    for info in program_info:
        label = info["source"].get("label")
        if not label:
            raise ValueError("Python program lacks stable label")
        add_code_component(
            info, "python", "pretext-activecode-python", "pretext-label",
            label, "python-program", "text/x-python", "python-program", True,
        )

    # Sage nodes are not reader-division units; bind them to their nearest unit.
    sage_count = 0
    for model in models:
        source_sage = [
            element for element in model["source_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "sage"
        ]
        target_sage = [
            element for element in model["target_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "sage"
        ]
        if len(source_sage) != len(target_sage):
            raise ValueError("Sage topology drift")
        for source_node, target_node in zip(source_sage, target_sage):
            owner_id = nearest_mapped_ancestor(source_node, source_unit_by_elem)
            source_xpath = model["source_tree"].getpath(source_node)
            alias_value = f"{model['relative']}#{source_xpath}"
            alias = full_record(
                "alias", f"{owner_id}|pretext-sage-xpath|{alias_value}",
                entity_id=owner_id, scheme="pretext-sage-xpath",
                value=alias_value, edition_id=target_edition_id,
                scope=model["relative"], unique_in_scope=True,
            )
            alias = replace_or_append(tables, "aliases", alias, index)
            asset = full_record(
                "asset", f"R004|sage-cell|{alias_value}",
                resource_id=dmoi_resource_id, asset_kind="sage-cell",
                canonical_path_or_uri=alias_value,
                media_type="application/x-sage", rights_default_id=source_rights_id,
            )
            asset = replace_or_append(tables, "assets", asset, index)
            source_asset_revision = _asset_revision(
                tables, index, asset, source_edition_id,
                source_revision_ids[model["relative"]], c14n(source_node), None,
            )
            _asset_revision(
                tables, index, asset, target_edition_id,
                target_revision_ids[model["relative"]], c14n(target_node),
                source_asset_revision["id"],
            )
            interactive = full_record(
                "interactive", f"{owner_id}|sage|{alias_value}",
                unit_id=owner_id, engine="sage", source_asset_id=asset["id"],
                generated_alias_id=alias["id"], fallback_unit_id=owner_id,
                service_dependency_id=None, offline_capable=False,
                static_qa_state="published static/source representation admitted",
                live_runtime_state="not re-exercised by backend generator",
                authoring_kind="pretext-sage-cell",
            )
            replace_or_append(tables, "interactives", interactive, index)
            add_semantic_relation(
                tables, index, relation_pairs, "uses_asset", owner_id,
                asset["id"], sage_count + 1, alias_value, unique_pair=True,
            )
            sage_count += 1
    if sage_count != 2:
        raise ValueError(f"Sage component count {sage_count} != 2")

    geogebra_info = [info for info in unit_info if info["tag"] == "interactive"]
    if len(geogebra_info) != 1 or not geogebra_info[0]["source"].get("geogebra"):
        raise ValueError("GeoGebra component is not exact one")
    geogebra = geogebra_info[0]
    add_code_component(
        geogebra, "geogebra", "pretext-geogebra-material",
        "geogebra-material-id", geogebra["source"].get("geogebra"),
        "geogebra-material-reference", "application/vnd.geogebra",
        "geogebra-material", False,
    )

    # Exact xrefs and exercise apparatus links; no invented prerequisites.
    xref_count = 0
    xref_ordinal_by_unit = defaultdict(int)
    for model in models:
        for xref in [
            element for element in model["source_tree"].getroot().iter()
            if isinstance(element.tag, str) and local_name(element) == "xref"
        ]:
            owner_id = nearest_mapped_ancestor(xref, source_unit_by_elem)
            if owner_id is None:
                owner_id = include_parent_by_file[model["relative"]]
            target_xml_id = xref.get("ref")
            if target_xml_id not in unit_by_xml_id:
                raise ValueError(f"unresolved xref target {target_xml_id}")
            xref_ordinal_by_unit[owner_id] += 1
            add_semantic_relation(
                tables, index, relation_pairs, "xref", owner_id,
                unit_by_xml_id[target_xml_id], xref_ordinal_by_unit[owner_id],
                f"{model['relative']}#{model['source_tree'].getpath(xref)}",
                unique_pair=False,
            )
            xref_count += 1
    if xref_count != 106:
        raise ValueError(f"xref count {xref_count} != 106")

    apparatus_counts = defaultdict(int)
    for info in unit_info:
        if info["tag"] not in {"hint", "answer", "solution", "webwork"}:
            continue
        owner_id = None
        parent = info["source"].getparent()
        while parent is not None:
            if (
                id(parent) in source_unit_by_elem
                and local_name(parent) in {"exercise", "example", "investigation"}
            ):
                owner_id = source_unit_by_elem[id(parent)]
                break
            parent = parent.getparent()
        if owner_id is None:
            continue
        relation_type = {
            "hint": "has_hint", "answer": "has_answer",
            "solution": "has_solution", "webwork": "interactive_for",
        }[info["tag"]]
        apparatus_counts[relation_type] += 1
        add_semantic_relation(
            tables, index, relation_pairs, relation_type, owner_id,
            info["unit"]["id"], apparatus_counts[relation_type],
            info["model"]["relative"], unique_pair=True,
        )

    # All 106 curated terminology decisions are first-class, even where a
    # particular term has no conservative same-segment bilingual match.
    terminology_path = PROJECT_ROOT / "00_control" / "TERMINOLOGY.csv"
    with terminology_path.open("r", encoding="utf-8-sig", newline="") as handle:
        terminology = list(csv.DictReader(handle))
    if len(terminology) != 106:
        raise ValueError(f"curated terminology row count {len(terminology)} != 106")

    def contains_term(text, term):
        return re.search(
            r"(?<!\w)" + re.escape(term) + r"(?!\w)", text,
            re.IGNORECASE | re.UNICODE,
        ) is not None

    segment_text = [
        (pair["segment"]["id"], plain_text(pair["source"]), plain_text(pair["target"]))
        for pair in paired_segments
    ]
    concept_match_count = 0
    for term_source in terminology:
        concept = full_record(
            "concept", f"R004|{term_source['term_id']}",
            concept_scheme="R004-curated-terminology-v1",
            concept_key=term_source["term_id"], parent_concept_id=None,
            definition_segment_id=None,
        )
        concept = replace_or_append(tables, "concepts", concept, index)
        term = full_record(
            "term", f"R004|{term_source['term_id']}|en-US|id-ID",
            concept_id=concept["id"], scope_unit_id=root_unit_id,
            source_locale="en-US", source_form=term_source["english"],
            target_locale="id-ID", preferred_form=term_source["indonesian"],
            register="academic", evidence=term_source["source_basis"],
            term_status=term_source["status"],
            source_term_id=term_source["term_id"], notes=term_source["notes"],
        )
        term = replace_or_append(tables, "terms", term, index)
        for variant_kind, locale, form, rationale in (
            ("source", "en-US", term_source["english"], term_source["source_basis"]),
            ("preferred", "id-ID", term_source["indonesian"], term_source["notes"]),
        ):
            variant = full_record(
                "term_variant",
                f"{term['id']}|{variant_kind}|{form}", term_id=term["id"],
                form=form, variant_kind=variant_kind, locale=locale,
                rationale=rationale,
            )
            replace_or_append(tables, "term_variants", variant, index)
        for ordinal, (segment_id, source_text, target_text) in enumerate(
            segment_text, 1
        ):
            if (
                contains_term(source_text, term_source["english"])
                and contains_term(target_text, term_source["indonesian"])
            ):
                natural = ("expresses_concept", segment_id, concept["id"])
                if natural not in relation_pairs:
                    add_semantic_relation(
                        tables, index, relation_pairs, "expresses_concept",
                        segment_id, concept["id"], ordinal,
                        "00_control/TERMINOLOGY.csv",
                        "curated bilingual match", "high", "soft",
                        unique_pair=True,
                    )
                    concept_match_count += 1

    # Rights assignments at every occurrence and asset boundary.
    for occurrence in tables["occurrences"]:
        rights_id = (
            source_rights_id
            if occurrence["edition_id"] == source_edition_id
            else target_rights_id
        )
        assignment = full_record(
            "rights_assignment",
            f"{rights_id}|{occurrence['id']}|occurrence",
            rights_id=rights_id, target_id=occurrence["id"],
            scope_role="occurrence", inheritance="edition default",
            precedence=10, assignment_status="active",
        )
        replace_or_append(tables, "rights_assignments", assignment, index)
    for asset in tables["assets"]:
        assignment = full_record(
            "rights_assignment",
            f"{asset['rights_default_id']}|{asset['id']}|asset",
            rights_id=asset["rights_default_id"], target_id=asset["id"],
            scope_role="asset", inheritance="component",
            precedence=20, assignment_status="active",
        )
        replace_or_append(tables, "rights_assignments", assignment, index)

    semantic_qa = full_record(
        "qa_event", "DMD-ID-MB-0004|full-semantic-backend",
        qa_type="full-semantic-schema-roundtrip-determinism",
        method="exact paired PreTeXt extraction and generated package validation",
        tool_name="repo/backend/scripts/validate_full.py",
        tool_version=SCHEMA_VERSION,
        input_hash=sha256_file(MANIFEST_ROOT / TARGET_MANIFEST),
        result="pass", severity_p1=0, severity_p2=0, severity_p3=0,
        witness_locator="validation_report.json",
        reviewer_kind="deterministic machine validation",
    )
    replace_or_append(tables, "qa_events", semantic_qa, index)

    engine_counts = defaultdict(int)
    for interactive in tables["interactives"]:
        engine_counts[interactive["engine"]] += 1
    metrics = {
        "reader_semantic_units": reader_unit_count,
        "index_entry_units": index_entry_count,
        "semantic_units_total": reader_unit_count + index_entry_count,
        "source_occurrences": sum(
            row["edition_id"] == source_edition_id for row in tables["occurrences"]
        ),
        "target_occurrences": sum(
            row["edition_id"] == target_edition_id for row in tables["occurrences"]
        ),
        "base_source_segments": 6140,
        "target_only_segments": len(target_only_segments),
        "index_surface_segments": index_surface_pairs,
        "segments_total": len(tables["segments"]),
        "segment_variants_total": len(tables["segment_variants"]),
        "protected_placeholders": len(tables["placeholders"]),
        "protected_layout_splits": protected_layout_splits,
        "protected_target_additions": protected_target_additions,
        "images": len(source_image_asset),
        "accessibility_annotations": sum(accessibility_by_asset.values()),
        "accessibility_covered_images": len(accessibility_by_asset),
        "webwork": engine_counts["webwork"],
        "python": engine_counts["python"],
        "sage": engine_counts["sage"],
        "geogebra": engine_counts["geogebra"],
        "interactive_code_components": sum(engine_counts.values()),
        "xrefs": xref_count,
        "curated_terms": len(terminology),
        "conservative_concept_links": concept_match_count,
        "a30_b10_prerequisites": sum(
            row["relation_type"] == "prerequisite_for"
            and row["from_id"] == a30_course["id"]
            and row["to_id"] == b10_course["id"]
            for row in tables["relations"]
        ),
        "root_unit_id": root_unit_id,
    }
    expected = {
        "reader_semantic_units": 2467,
        "index_entry_units": 840,
        "semantic_units_total": 3307,
        "source_occurrences": 3307,
        "target_occurrences": 3307,
        "target_only_segments": 17,
        "index_surface_segments": 1180,
        "segments_total": 7337,
        "segment_variants_total": 14657,
        "protected_layout_splits": 3,
        "protected_target_additions": 7,
        "images": 230,
        "accessibility_annotations": 235,
        "accessibility_covered_images": 230,
        "webwork": 243,
        "python": 6,
        "sage": 2,
        "geogebra": 1,
        "interactive_code_components": 252,
        "xrefs": 106,
        "curated_terms": 106,
        "a30_b10_prerequisites": 1,
    }
    if metrics["source_occurrences"] != 3307 or metrics["target_occurrences"] != 3307:
        edition_distribution = defaultdict(int)
        for occurrence in tables["occurrences"]:
            edition_distribution[occurrence["edition_id"]] += 1
        raise ValueError(
            f"occurrence edition distribution drift: {dict(edition_distribution)}; "
            f"generated source units={len(source_occurrence_by_unit)}, "
            f"target units={len(target_occurrence_by_unit)}"
        )
    for key, value in expected.items():
        if metrics[key] != value:
            raise ValueError(f"semantic metric {key}={metrics[key]}, expected {value}")
    return metrics


def build_full_filegraph():
    manifest_replay = replay_manifests()
    if manifest_replay["result"] != "pass":
        raise ValueError(f"full manifest replay failed: {manifest_replay['mismatches']}")
    state = collect_manifest_state()
    if len(state["pairs"]) != 263 or len(state["target_edges"]) != 262:
        raise ValueError("full closure is not exact 263/262")

    pilot = json.loads((PILOT_ROOT / "backend.json").read_text(encoding="utf-8"))
    tables = {
        name: copy.deepcopy(pilot["tables"][name])
        for name in TABLE_ORDER
    }
    for name in FULL_EXTRA_TABLES:
        tables[name] = []
    pilot_ids = {row["id"] for name in TABLE_ORDER for row in tables[name]}
    index = table_index(tables)

    resources = {row["resource_key"]: row["id"] for row in tables["resources"]}
    rights = {row["source_component_id"]: row["id"] for row in tables["rights"]}
    editions = {row["edition_kind"]: row["id"] for row in tables["editions"]}
    id_edition = editions["translation"]
    source_edition = editions["source"]
    opl_edition = editions["component-source"]

    file_ids = {}
    source_revision_ids = {}
    target_revision_ids = {}
    file_component = {}

    for pair in state["pairs"]:
        relative = pair["target_relative_path"]
        component = pair["component"]
        media_type, parse_mode, role = media_profile(relative)
        if component == "dmoi":
            resource_id = resources["R004"]
            canonical_path = relative
            stable = f"R004|dmoi|{relative}"
            authority_edition_id = source_edition
            source_rights_id = rights["DMD-RIGHTS-0001"]
            target_rights_id = rights["DMD-RIGHTS-0002"]
        elif component == "opl":
            resource_id = resources["R004-OPL"]
            canonical_path = pair["official_repo_path"]
            stable = f"R004|opl|{canonical_path}"
            authority_edition_id = opl_edition
            source_rights_id = rights["DMD-RIGHTS-0003"]
            target_rights_id = rights["DMD-RIGHTS-0003"]
        else:
            raise ValueError(f"unknown component {component}")

        file_row = full_record(
            "file", stable, resource_id=resource_id,
            canonical_path=canonical_path, role=role,
            media_type=media_type, parse_mode=parse_mode,
        )
        file_row = append_unique(tables, "files", file_row, index)
        file_ids[relative] = file_row["id"]
        file_component[relative] = component

        source_revision = full_record(
            "file_revision",
            f"{file_row['id']}|{authority_edition_id}|{pair['authority_sha256']}",
            file_id=file_row["id"], edition_id=authority_edition_id,
            actual_path=pair["authority_locator"], bytes=pair["authority_bytes"],
            sha256=pair["authority_sha256"], git_blob_sha1=None,
            generated=False, source_revision_id=None,
        )
        source_revision = append_unique(
            tables, "file_revisions", source_revision, index
        )
        target_revision = full_record(
            "file_revision",
            f"{file_row['id']}|{id_edition}|{pair['target_sha256']}",
            file_id=file_row["id"], edition_id=id_edition,
            actual_path=f"repo/{relative}", bytes=pair["target_bytes"],
            sha256=pair["target_sha256"], git_blob_sha1=None,
            generated=False, source_revision_id=source_revision["id"],
        )
        target_revision = append_unique(
            tables, "file_revisions", target_revision, index
        )
        source_revision_ids[relative] = source_revision["id"]
        target_revision_ids[relative] = target_revision["id"]

        for revision, rights_id, role_name in (
            (source_revision, source_rights_id, "authority-file-revision"),
            (target_revision, target_rights_id, "target-file-revision"),
        ):
            assignment = full_record(
                "rights_assignment",
                f"{rights_id}|{revision['id']}|file_revision",
                rights_id=rights_id, target_id=revision["id"],
                scope_role="file_revision", inheritance="component-first",
                precedence=30, assignment_status="active",
            )
            append_unique(tables, "rights_assignments", assignment, index)

    existing_include_keys = {
        (row["from_id"], row["to_id"], row["assertion_method"])
        for row in tables["relations"] if row["relation_type"] == "includes"
    }
    for ordinal, edge in enumerate(state["target_edges"], 1):
        from_id = file_ids[edge["source_path"]]
        to_id = file_ids[edge["target_path"]]
        method = f"xinclude-parse-{edge['parse_mode']}"
        key = (from_id, to_id, method)
        if key in existing_include_keys:
            continue
        locator = f"repo/{edge['source_path']} -> repo/{edge['target_path']}"
        stable = f"includes|{from_id}|{to_id}|{ordinal}|{locator}"
        relation = full_record(
            "relation", stable, relation_type="includes", from_id=from_id,
            to_id=to_id, edition_id=None, ordinal=ordinal, strength="hard",
            source_locator=locator, assertion_method=method, confidence="exact",
        )
        append_unique(tables, "relations", relation, index)
        existing_include_keys.add(key)

    full_artifact = full_record(
        "artifact", "R004|dmoi4-id|full-source-closure-v1",
        edition_id=id_edition, artifact_kind="complete-editable-source-closure",
        locale="id-ID", bytes=manifest_replay["target_bytes"],
        sha256=manifest_replay["target_manifest_sha256"], tree_sha256=None,
        manifest_sha256=manifest_replay["target_manifest_sha256"],
        toolchain_id="pretext-2.27.0-sidecar", public_uri=None,
        build_receipt="repo/backend/manifests/manifest_receipt.json",
    )
    full_artifact = append_unique(tables, "artifacts", full_artifact, index)
    for ordinal, pair in enumerate(state["pairs"], 1):
        relative = pair["target_relative_path"]
        revision_id = target_revision_ids[relative]
        member = full_record(
            "artifact_member", f"{full_artifact['id']}|repo/{relative}",
            artifact_id=full_artifact["id"], member_path=f"repo/{relative}",
            member_kind="source", bytes=pair["target_bytes"],
            sha256=pair["target_sha256"], source_entity_id=revision_id,
            ordinal=ordinal,
        )
        append_unique(tables, "artifact_members", member, index)

    semantic_metrics = expand_full_semantics(
        tables, index, state, resources, rights, editions, file_ids,
        source_revision_ids, target_revision_ids,
    )
    root_unit_id = semantic_metrics["root_unit_id"]
    full_module = full_record(
        "module", "R004|id-ID|dmoi4|full-v1",
        edition_id=id_edition, locale="id-ID", root_unit_id=root_unit_id,
        closure_profile="exact-current-dfs-plus-complete-semantic-correction-rights-graph-v1",
        module_version="1-full-admitted",
        manifest_sha256=manifest_replay["target_manifest_sha256"],
    )
    full_module = append_unique(tables, "modules", full_module, index)

    provenance_metrics = compile_full_provenance(
        tables=tables,
        record_factory=full_record,
        source_revision_ids=source_revision_ids,
        target_revision_ids=target_revision_ids,
        source_edition_id=source_edition,
        id_edition_id=id_edition,
        file_component=file_component,
    )
    # The provenance compiler appends records through its own bounded index;
    # refresh the generator index before creating module membership.
    index = table_index(tables)

    role_by_table = {
        "programs": "program-context", "courses": "course-context",
        "resources": "authority", "editions": "authority",
        "files": "hard-dependency", "file_revisions": "hard-dependency",
        "units": "content", "occurrences": "content", "aliases": "identity",
        "segments": "content", "segment_variants": "content",
        "placeholders": "protected-content", "concepts": "terminology",
        "terms": "terminology", "term_variants": "terminology",
        "relations": "relation", "assets": "asset",
        "asset_revisions": "asset", "interactives": "interactive",
        "accessibility": "accessibility", "rights": "rights",
        "rights_assignments": "rights", "corrections": "correction",
        "qa_events": "qa", "artifacts": "artifact",
        "artifact_members": "artifact", "modules": "module",
        "correction_claims": "correction-claim",
        "correction_bindings": "correction-binding",
        "rights_rules": "rights-rule",
        "rights_rule_members": "rights-rule-member",
    }
    base_records = [
        (table_name, row)
        for table_name in FULL_TABLE_ORDER if table_name != "module_members"
        for row in tables[table_name]
    ]
    base_records.sort(
        key=lambda item: (FULL_TABLE_ORDER.index(item[0]), item[1]["id"])
    )
    for ordinal, (table_name, entity) in enumerate(base_records, 1):
        member = full_record(
            "module_member", f"{full_module['id']}|{entity['id']}",
            module_id=full_module["id"], entity_id=entity["id"],
            role=role_by_table[table_name], required=True,
            order_path=f"{FULL_TABLE_ORDER.index(table_name):03d}.{ordinal:08d}",
            inclusion_reason="complete full-edition semantic dependency graph",
        )
        append_unique(tables, "module_members", member, index)

    module_closure_additions = 0
    for module in sorted(tables["modules"], key=lambda row: row["id"]):
        module_closure_additions += close_module_foreign_keys(
            tables, index, module["id"], role_by_table
        )

    for table_name in FULL_TABLE_ORDER:
        tables[table_name].sort(key=lambda row: row["id"])

    pilot_missing = sorted(pilot_ids - set(table_index(tables)))
    compatibility = {
        "schema": "dmoi-id-pilot-identity-compatibility-v1",
        "result": "pass" if not pilot_missing else "fail",
        "pilot_records": len(pilot_ids),
        "retained_ids": len(pilot_ids) - len(pilot_missing),
        "missing_ids": pilot_missing,
        "identity_policy": "every admitted pilot UUID remains present",
    }
    metrics = {
        "records": sum(len(rows) for rows in tables.values()),
        "files": len(tables["files"]),
        "file_revisions": len(tables["file_revisions"]),
        "include_relations": sum(
            row["relation_type"] == "includes" for row in tables["relations"]
        ),
        "file_revision_rights_assignments": sum(
            row["scope_role"] == "file_revision"
            for row in tables["rights_assignments"]
        ),
        "full_artifact_members": sum(
            row["artifact_id"] == full_artifact["id"]
            for row in tables["artifact_members"]
        ),
        "pilot_records_retained": compatibility["retained_ids"],
        "module_closure_additions": module_closure_additions,
    }
    metrics.update(semantic_metrics)
    metrics.update(provenance_metrics)
    validate_full_backend(tables, metrics, pilot_ids)
    return tables, metrics, compatibility, manifest_replay


def validate_full_backend(tables, metrics, pilot_ids):
    all_records = [row for name in FULL_TABLE_ORDER for row in tables[name]]
    ids = [row["id"] for row in all_records]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate global record ID")
    id_set = set(ids)
    if not pilot_ids.issubset(id_set):
        raise ValueError("pilot identity subset failure")
    for table_name in FULL_TABLE_ORDER:
        for row in tables[table_name]:
            if row["record_type"] != FULL_RECORD_TYPE[table_name]:
                raise ValueError(f"record/table mismatch: {table_name}")
            if not RFC3339_PATTERN.fullmatch(row["recorded_at"]):
                raise ValueError(f"invalid recorded_at: {row['id']}")
            for field in FULL_REFERENCE_FIELDS:
                if field in row and row[field] is not None and row[field] not in id_set:
                    raise ValueError(f"unresolved FK {field} in {row['id']}")
    expected = {
        "files": 263, "file_revisions": 526, "include_relations": 262,
        "file_revision_rights_assignments": 526,
        "full_artifact_members": 263,
        "pilot_records_retained": len(pilot_ids),
        "reader_semantic_units": 2467, "index_entry_units": 840,
        "semantic_units_total": 3307, "source_occurrences": 3307,
        "target_occurrences": 3307, "segments_total": 7337,
        "segment_variants_total": 14657,
        "images": 230, "accessibility_covered_images": 230,
        "webwork": 243, "interactive_code_components": 252,
        "xrefs": 106, "curated_terms": 106,
        "correction_claims": 114, "correction_bindings": 114,
        "operational_map_entities": 72, "accessibility_claim_links": 18,
        "rights_rules": 7, "rights_rule_file_members": 263,
        "rights_rule_dynamic_members": 251, "rights_rule_members": 514,
        "artifact_rights_assignments": 14,
        "delivery_artifact_derived_input_members": 526,
    }
    for key, value in expected.items():
        if metrics[key] != value:
            raise ValueError(f"{key}={metrics[key]}, expected {value}")

    claims = tables["correction_claims"]
    source_record_ids = sorted(row["source_record_id"] for row in claims)
    if source_record_ids != [
        f"DMD-ID-CORR-{ordinal:04d}" for ordinal in range(1, 115)
    ]:
        raise ValueError("correction-claim source identities are not exact 1..114")
    if Counter(row["backend_disposition"] for row in claims) != Counter({
        "correction_record": 72, "accessibility_record": 18,
        "localization_override": 15, "gap_only": 8, "qa_event_only": 1,
    }):
        raise ValueError("correction-claim disposition distribution drift")
    expected_binding_statuses = Counter({
        "bound_exact": 76, "bound_file_scope": 5,
        "target_addition_exact": 16, "target_addition_bound_file": 1,
        "partially_bound": 1, "unresolved_segment_binding": 3,
        "unresolved_file_binding": 12,
    })
    if Counter(row["binding_status"] for row in claims) != expected_binding_statuses:
        raise ValueError("correction-claim binding-status distribution drift")
    bindings = tables["correction_bindings"]
    if Counter(row["claim_id"] for row in bindings) != Counter(
        row["id"] for row in claims
    ):
        raise ValueError("correction claims do not have exactly one binding record")
    unresolved_bindings = [
        row for row in bindings if row["binding_scope"] == "unresolved"
    ]
    if len(unresolved_bindings) != 13 or any(
        row["authority_file_revision_id"] is not None
        or row["target_file_revision_id"] is not None
        or row["original_payload_sha256"] is not None
        or row["replacement_payload_sha256"] is not None
        for row in unresolved_bindings
    ):
        raise ValueError("unresolved correction evidence was dropped or fabricated")

    rules = {row["id"]: row for row in tables["rights_rules"]}
    member_counts = Counter(
        rules[row["rights_rule_id"]]["source_rule_id"]
        for row in tables["rights_rule_members"]
    )
    if member_counts != Counter({
        "DMD-ID-RULE-RIGHTS-0001": 109,
        "DMD-ID-RULE-RIGHTS-0002": 7,
        "DMD-ID-RULE-RIGHTS-0003": 3,
        "DMD-ID-RULE-RIGHTS-0004": 144,
        "DMD-ID-RULE-RIGHTS-0005": 1,
        "DMD-ID-RULE-RIGHTS-0006": 4,
        "DMD-ID-RULE-RIGHTS-0007": 246,
    }):
        raise ValueError(f"rights-rule membership drift: {dict(member_counts)}")
    opl_rule_id = next(
        row["id"] for row in tables["rights_rules"]
        if row["source_rule_id"] == "DMD-ID-RULE-RIGHTS-0004"
    )
    opl_members = [
        row for row in tables["rights_rule_members"]
        if row["rights_rule_id"] == opl_rule_id
    ]
    if any(
        not row["component_attribution"]
        or row["component_notice_sha256"] is None
        for row in opl_members
    ):
        raise ValueError("OPL component attribution was flattened or omitted")

    # The delivery PDF and HTML are opaque artifacts, so these are logical
    # derived-input members rather than claims of byte-for-byte embedding.
    # Require the complete, exact target closure for both artifacts and bind
    # each one to both source families plus the book-work rights assertion.
    target_revisions = {
        row["id"]: row for row in tables["file_revisions"]
        if row["source_revision_id"] is not None
    }
    if len(target_revisions) != 263:
        raise ValueError("target file-revision closure is not exact")
    files_by_id = {row["id"]: row for row in tables["files"]}
    resources_by_key = {
        row["resource_key"]: row["id"] for row in tables["resources"]
    }
    expected_resource_counts = Counter({
        resources_by_key["R004"]: 119,
        resources_by_key["R004-OPL"]: 144,
    })
    source_rights_id = next(
        row["id"] for row in tables["rights"]
        if row["source_component_id"] == "DMD-RIGHTS-0001"
    )
    delivery_artifacts = [
        row for row in tables["artifacts"]
        if row["artifact_kind"] in {"pdf-reader", "html-reader-tree"}
    ]
    if len(delivery_artifacts) != 2:
        raise ValueError("delivery artifact profile drift")
    for artifact in delivery_artifacts:
        members = [
            row for row in tables["artifact_members"]
            if row["artifact_id"] == artifact["id"]
            and row["member_kind"] == "derived-input-file-revision"
        ]
        if len(members) != 263 or {
            row["source_entity_id"] for row in members
        } != set(target_revisions):
            raise ValueError(
                f"delivery derived-input closure drift: {artifact['id']}"
            )
        resource_counts = Counter()
        for member in members:
            revision = target_revisions[member["source_entity_id"]]
            expected_path = (
                "derived-inputs/"
                + revision["actual_path"].removeprefix("repo/")
            )
            if (
                member["bytes"] != revision["bytes"]
                or member["sha256"] != revision["sha256"]
                or member["member_path"] != expected_path
            ):
                raise ValueError(
                    f"delivery derived-input byte/path drift: {member['id']}"
                )
            resource_counts[
                files_by_id[revision["file_id"]]["resource_id"]
            ] += 1
        if resource_counts != expected_resource_counts:
            raise ValueError(
                f"delivery source-family split drift: {artifact['id']}"
            )
        component_targets = {
            row["to_id"] for row in tables["relations"]
            if row["relation_type"] == "derives_from_component"
            and row["from_id"] == artifact["id"]
        }
        if component_targets != set(expected_resource_counts):
            raise ValueError(
                f"delivery component provenance drift: {artifact['id']}"
            )
        if not any(
            row["target_id"] == artifact["id"]
            and row["rights_id"] == source_rights_id
            and row["scope_role"] == "artifact"
            for row in tables["rights_assignments"]
        ):
            raise ValueError(
                f"delivery book-work rights assignment missing: {artifact['id']}"
            )

    record_by_id = {row["id"]: row for row in all_records}
    for module in tables["modules"]:
        member_ids = {
            row["entity_id"] for row in tables["module_members"]
            if row["module_id"] == module["id"]
        }
        missing = []
        for entity_id in member_ids:
            entity = record_by_id[entity_id]
            for field in FULL_REFERENCE_FIELDS:
                value = entity.get(field)
                if value is not None and value not in member_ids:
                    missing.append((entity_id, field, value))
        if missing:
            raise ValueError(
                f"module-local foreign-key closure failure for {module['id']}: "
                f"{missing[:5]}"
            )


def write_full(output: Path, replace: bool = False):
    output = output.resolve()
    canonical_output = FULL_OUTPUT.resolve()
    safe_temp = Path(tempfile.gettempdir()).resolve()
    is_validator_temp = (
        safe_temp in output.parents and output.name.startswith("dmoi-backend-full-")
    )
    if output != canonical_output and not is_validator_temp:
        raise ValueError(f"refusing unsafe full output path: {output}")
    if replace and output != canonical_output:
        raise ValueError("--replace is restricted to the canonical full output")
    if output.exists():
        existing = list(output.iterdir())
        if existing and not replace:
            raise FileExistsError(f"refusing nonempty output without --replace: {output}")
        if existing:
            shutil.rmtree(output)
        else:
            output.rmdir()

    tables, metrics, compatibility, manifest_replay = build_full_filegraph()
    backend = {
        "$schema": "schema/backend-full.schema.json",
        "schema_name": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "dataset_id": make_urn("dataset", DATASET_VERSION),
        "dataset_version": DATASET_VERSION,
        "tables": tables,
    }
    validate_full_schema(backend)

    (output / "data").mkdir(parents=True)
    (output / "projections" / "csv").mkdir(parents=True)
    (output / "schema").mkdir(parents=True)
    (output / "backend.json").write_bytes(
        (canonical_json(backend) + "\n").encode("utf-8")
    )
    (output / "schema" / "backend-full.schema.json").write_bytes(
        (canonical_json(build_full_schema()) + "\n").encode("utf-8")
    )
    (output / "schema" / "namespace.json").write_bytes(NAMESPACE_FILE.read_bytes())
    (output / "source_input_manifest.tsv").write_bytes(
        (MANIFEST_ROOT / AUTHORITY_INPUTS).read_bytes()
    )
    (output / "target_input_manifest.tsv").write_bytes(
        (MANIFEST_ROOT / TARGET_MANIFEST).read_bytes()
    )
    (output / "closure_edges.tsv").write_bytes(
        (MANIFEST_ROOT / TARGET_EDGES).read_bytes()
    )
    (output / "authority_target_pairs.tsv").write_bytes(
        (MANIFEST_ROOT / PAIR_MANIFEST).read_bytes()
    )
    (output / "correction_normalization_map.tsv").write_bytes(
        (MANIFEST_ROOT / "correction_normalization_map.tsv").read_bytes()
    )
    (output / "correction_rights_receipt.json").write_bytes(
        (MANIFEST_ROOT / "correction_rights_receipt.json").read_bytes()
    )
    (output / "rights_assignment_rules.tsv").write_bytes(
        (MANIFEST_ROOT / "rights_assignment_rules.tsv").read_bytes()
    )
    (output / "manifests_SHA256SUMS").write_bytes(
        (MANIFEST_ROOT / "SHA256SUMS").read_bytes()
    )
    (output / "pilot_identity_compatibility.json").write_bytes(
        (canonical_json(compatibility) + "\n").encode("utf-8")
    )

    all_rows = []
    for table_name in FULL_TABLE_ORDER:
        rows = tables[table_name]
        (output / "data" / f"{table_name}.jsonl").write_bytes(
            "".join(canonical_json(row) + "\n" for row in rows).encode("utf-8")
        )
        all_rows.extend(rows)
        fields = sorted({field for row in rows for field in row})
        csv_path = output / "projections" / "csv" / f"{table_name}.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({field: canonical_json(row.get(field)) for field in fields})
        if reconstruct_csv(csv_path) != rows:
            raise ValueError(f"CSV round trip failed: {table_name}")
    (output / "records.jsonl").write_bytes(
        "".join(canonical_json(row) + "\n" for row in all_rows).encode("utf-8")
    )
    if json.loads((output / "backend.json").read_text(encoding="utf-8")) != backend:
        raise ValueError("backend JSON round trip failed")

    report = {
        "schema_name": "math-modular-backend-validation",
        "schema_version": SCHEMA_VERSION,
        "dataset_version": DATASET_VERSION,
        "result": "pass",
        "completion": {
            "file_revision_include_rights_artifact_graph": "complete",
            "pilot_identity_preservation": "complete",
            "book_wide_semantic_segments": "complete",
            "book_wide_units_occurrences_relations": "complete",
            "book_wide_images_accessibility": "complete",
            "book_wide_interactive_code_components": "complete",
            "book_wide_index_and_terminology": "complete",
            "book_wide_correction_normalization": "complete_with_unresolved_bindings_preserved",
            "book_wide_rights_rule_compilation": "complete",
            "full_backend_admission": "complete",
        },
        "checks": {
            "fresh_manifest_replay": "pass",
            "exact_263_file_262_edge_closure": "pass",
            "authority_target_pairing": "pass",
            "pilot_uuid_subset": "pass",
            "global_id_uniqueness": "pass",
            "foreign_keys": "pass",
            "file_revision_rights": "pass",
            "full_artifact_members": "pass",
            "exact_3307_unit_7337_segment_graph": "pass",
            "exact_840_index_1180_surface_graph": "pass",
            "exact_230_image_accessibility_coverage": "pass",
            "exact_252_interactive_code_components": "pass",
            "exact_106_xrefs_and_curated_terms": "pass",
            "protected_topology_declared_deltas": "pass",
            "a30_b10_external_prerequisite": "pass",
            "exact_114_correction_claims_and_bindings": "pass",
            "unresolved_correction_bindings_preserved_without_fabrication": "pass",
            "exact_7_rights_rules_and_compiled_members": "pass",
            "component_specific_opl_notices_retained": "pass",
            "json_schema_draft_2020_12": "pass",
            "json_jsonl_csv_round_trip": "pass",
        },
        "metrics": metrics,
        "manifest_replay": manifest_replay,
        "table_counts": {name: len(tables[name]) for name in FULL_TABLE_ORDER},
    }
    (output / "validation_report.json").write_bytes(
        (canonical_json(report) + "\n").encode("utf-8")
    )

    package_members = []
    for path in sorted(path for path in output.rglob("*") if path.is_file()):
        package_members.append({
            "path": path.relative_to(output).as_posix(),
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    package = {
        "schema_name": "math-modular-backend-package",
        "schema_version": SCHEMA_VERSION,
        "dataset_id": backend["dataset_id"],
        "dataset_version": DATASET_VERSION,
        "stage": "full-admitted",
        "record_count": metrics["records"],
        "table_counts": report["table_counts"],
        "files": package_members,
    }
    (output / "package.json").write_bytes(
        (canonical_json(package) + "\n").encode("utf-8")
    )
    sum_paths = sorted(path for path in output.rglob("*") if path.is_file())
    (output / "SHA256SUMS").write_text(
        "".join(
            f"{sha256_file(path)}  {path.relative_to(output).as_posix()}\n"
            for path in sum_paths
        ),
        encoding="utf-8", newline="\n",
    )
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=FULL_OUTPUT)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    report = write_full(args.output, replace=args.replace)
    print(canonical_json({
        "result": report["result"],
        "output": args.output.resolve().as_posix(),
        "records": report["metrics"]["records"],
        "semantic_expansion_complete": True,
    }))


if __name__ == "__main__":
    main()
