#!/usr/bin/env python3
"""Generate the deterministic R004 Graph Theory introduction backend pilot."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

from lxml import etree
from jsonschema import Draft202012Validator, FormatChecker


SCHEMA_NAME = "math-modular-backend"
SCHEMA_VERSION = "0.1.0"
DATASET_VERSION = "r004-dmoi4-id-graph-intro-pilot-v1"
WORKFLOW_ID = "DMD-ID-MB-0001"
RECORDED_AT = "2026-08-20T00:00:00Z"
RFC3339_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
NAMESPACE = uuid.UUID("e810c566-4edf-5b5a-ad52-de3dc04e2083")
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
XI_NS = "http://www.w3.org/2001/XInclude"

SCRIPT = Path(__file__).resolve()
BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", SCRIPT.parents[1])
).resolve()
REPO_ROOT = BACKEND_ROOT.parent
PROJECT_ROOT = Path(
    os.environ.get("DMOI_PROJECT_ROOT", REPO_ROOT.parent)
).resolve()
AUTHORITY_ROOT = (
    PROJECT_ROOT
    / "authority"
    / "upstream-82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
    / "discrete-book-82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
)
DEFAULT_OUTPUT = BACKEND_ROOT / "pilot" / "graph-intro"
BACKEND_SCHEMA = BACKEND_ROOT / "schema" / "backend.schema.json"

PTX_PATHS = [
    "source/sec_gt-intro.ptx",
    "source/practice/gt-intro.ptx",
    "source/exercises/gt-intro.ptx",
]
WEBWORK_ALIASES = {f"webwork-{n}" for n in range(23, 34)}

TABLE_ORDER = [
    "programs", "courses", "resources", "editions", "files",
    "file_revisions", "units", "occurrences", "aliases", "segments",
    "segment_variants", "placeholders", "concepts", "terms",
    "term_variants", "relations", "assets", "asset_revisions",
    "interactives", "accessibility", "rights", "rights_assignments",
    "corrections", "qa_events", "artifacts", "artifact_members",
    "modules", "module_members",
]

RECORD_TYPE = {
    "programs": "program", "courses": "course", "resources": "resource",
    "editions": "edition", "files": "file", "file_revisions": "file_revision",
    "units": "unit", "occurrences": "occurrence", "aliases": "alias",
    "segments": "segment", "segment_variants": "segment_variant",
    "placeholders": "placeholder", "concepts": "concept", "terms": "term",
    "term_variants": "term_variant", "relations": "relation",
    "assets": "asset", "asset_revisions": "asset_revision",
    "interactives": "interactive", "accessibility": "accessibility",
    "rights": "rights", "rights_assignments": "rights_assignment",
    "corrections": "correction", "qa_events": "qa_event",
    "artifacts": "artifact", "artifact_members": "artifact_member",
    "modules": "module", "module_members": "module_member",
}

SEMANTIC_TAGS = {
    "section", "subsection", "subsubsection", "objectives", "investigation",
    "definition", "theorem", "proposition", "lemma", "corollary", "principle",
    "example", "exercise", "hint", "answer", "solution", "figure", "table",
    "program", "interactive", "webwork", "worksheet", "reading-questions",
    "exercises", "proof", "case", "task", "activity", "project", "remark",
    "note", "warning", "assemblage",
}
SEGMENT_TAGS = {"title", "p", "caption", "description", "shortdescription", "feedback"}
PROTECTED_TAGS = {
    "m", "me", "md", "mrow", "c", "code", "pre", "program", "pg-code",
    "xref", "image", "webwork", "interactive", "latex-image",
}

REFERENCE_FIELDS = {
    "program_id", "resource_id", "edition_id", "source_edition_id", "file_id",
    "source_revision_id", "unit_id", "first_edition_id", "rights_default_id",
    "file_revision_id", "parent_occurrence_id", "source_occurrence_id",
    "entity_id", "segment_id", "source_variant_id", "referenced_entity_id",
    "concept_id", "parent_concept_id", "scope_unit_id", "term_id", "from_id",
    "to_id", "asset_id", "source_asset_revision_id", "interactive_id",
    "generated_alias_id", "fallback_unit_id", "service_dependency_id",
    "target_id", "rights_id", "affected_id", "artifact_id", "source_entity_id",
    "module_id", "root_unit_id", "title_segment_id", "source_asset_id",
    "correction_id", "definition_segment_id",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize(value):
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, dict):
        return {normalize(k): normalize(v) for k, v in value.items()}
    if isinstance(value, float):
        raise TypeError("floating-point values are forbidden in canonical records")
    return value


def canonical_json(value) -> str:
    return json.dumps(
        normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def encode_component(value) -> str:
    return quote(unicodedata.normalize("NFC", str(value)), safe="-._~")


def make_urn(*parts) -> str:
    name = "|".join(encode_component(p) for p in parts)
    return f"urn:uuid:{uuid.uuid5(NAMESPACE, name)}"


def record(record_type: str, stable_key: str, status: str = "active", **fields):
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


def local_name(element) -> str:
    return etree.QName(element).localname


def real_elements(root):
    return [element for element in root.iter() if isinstance(element.tag, str)]


def c14n(element) -> bytes:
    return etree.tostring(element, method="c14n", with_comments=False)


def plain_text(element) -> str:
    return " ".join(" ".join(element.itertext()).split())


def nearest_mapped_ancestor(element, mapping):
    parent = element.getparent()
    while parent is not None:
        if id(parent) in mapping:
            return mapping[id(parent)]
        parent = parent.getparent()
    return None


def add_relation(tables, relation_type, from_id, to_id, ordinal, source_locator,
                 assertion_method="source_topology", confidence="exact"):
    stable = f"{relation_type}|{from_id}|{to_id}|{ordinal}|{source_locator}"
    row = record(
        "relation", stable, relation_type=relation_type, from_id=from_id,
        to_id=to_id, edition_id=None, ordinal=ordinal, strength="hard",
        source_locator=source_locator, assertion_method=assertion_method,
        confidence=confidence,
    )
    tables["relations"].append(row)
    return row["id"]


def rights_records(tables):
    path = PROJECT_ROOT / "00_control" / "COMPONENT_RIGHTS.csv"
    mapping = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for source in csv.DictReader(handle):
            row = record(
                "rights", f"R004|{source['component_id']}",
                authority=source["authority"],
                license_expression=source["license_or_notice"],
                notice_locator="00_control/COMPONENT_RIGHTS.csv",
                notice_sha256=sha256_file(path),
                attribution=source["scope"],
                change_notice=source["release_disposition"],
                nonendorsement="required where applicable",
                third_party_status=source["notes"],
                assertion_status="admitted",
                source_component_id=source["component_id"],
            )
            tables["rights"].append(row)
            mapping[source["component_id"]] = row["id"]
    return mapping


def authority_pg_rows():
    manifest = PROJECT_ROOT / "qa" / "OPL_ID_TRANSLATION_MANIFEST.csv"
    rows = []
    with manifest.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["ww_id"] in WEBWORK_ALIASES:
                rows.append(row)
    rows.sort(key=lambda row: int(row["ww_id"].split("-")[1]))
    if [row["ww_id"] for row in rows] != [f"webwork-{n}" for n in range(29, 34)]:
        raise ValueError("the five pilot OPL rows are not exact aliases 29..33")
    return rows


def build_graph():
    tables = {name: [] for name in TABLE_ORDER}
    rights = rights_records(tables)

    program = record(
        "program", "bahasa-mathematics-program|2026-08-20|id-ID",
        program_key="bahasa-mathematics-program", curriculum_version="2026-08-20",
        locale="id-ID", title="Program Matematika Bahasa Indonesia",
        rights_id=rights["DMD-RIGHTS-0002"],
    )
    tables["programs"].append(program)
    course = record(
        "course", "B10|R004", program_id=program["id"], course_key="B10",
        role="discrete-mathematics", order_key="B10",
    )
    tables["courses"].append(course)

    dmoi_resource = record(
        "resource", "R004|dmoi4", resource_key="R004", work_type="book",
        original_title="Discrete Mathematics: An Open Introduction",
        creator_name="Oscar Levin",
        official_repository="https://github.com/oscarlevin/discrete-book",
        official_reader="https://discrete.openmathbooks.org/dmoi4/",
        authority_policy="exact commit and tree",
    )
    opl_resource = record(
        "resource", "R004|opl", resource_key="R004-OPL", work_type="problem-library",
        original_title="WeBWorK Open Problem Library", creator_name="named file contributors",
        official_repository="https://github.com/openwebwork/webwork-open-problem-library",
        official_reader=None, authority_policy="exact commit and per-file hashes",
    )
    tables["resources"].extend([dmoi_resource, opl_resource])

    en_edition = record(
        "edition", "R004|dmoi4|4e|en-US|82336dc8", resource_id=dmoi_resource["id"],
        edition_kind="source", locale="en-US", version_label="Fourth edition",
        source_edition_id=None, vcs_type="git", vcs_ref="edition",
        commit_sha="82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799",
        tree_sha="5b8209e92286e967a18114eea99c11ba68b8a162",
        archive_sha256="2f0a96c0f854202102ce77de53aa57c9a452b2ce4cb0b7694b3b3b5764f187be",
        release_date="2025-09-04", rights_id=rights["DMD-RIGHTS-0001"],
    )
    id_edition = record(
        "edition", "R004|dmoi4|4e|id-ID|v2026.08.17", resource_id=dmoi_resource["id"],
        edition_kind="translation", locale="id-ID",
        version_label="v2026.08.17", source_edition_id=en_edition["id"],
        vcs_type="git", vcs_ref="v2026.08.17",
        commit_sha="e1c770874823fa61fe98b0583524d3421e1dff85",
        tree_sha="6f1a731dd8368b68fc12cd00401ef84c85b3bf16",
        archive_sha256=None, release_date="2026-08-17",
        rights_id=rights["DMD-RIGHTS-0002"],
    )
    opl_edition = record(
        "edition", "R004|opl|521448225d", resource_id=opl_resource["id"],
        edition_kind="component-source", locale="en-US", version_label="OPL snapshot",
        source_edition_id=None, vcs_type="git",
        vcs_ref="521448225da9a2dc4ebf1ed6258f7afe2f1b5eac",
        commit_sha="521448225da9a2dc4ebf1ed6258f7afe2f1b5eac", tree_sha=None,
        archive_sha256=None, release_date=None, rights_id=rights["DMD-RIGHTS-0003"],
    )
    tables["editions"].extend([en_edition, id_edition, opl_edition])

    file_ids = {}
    revision_ids = {}
    ptx_models = []
    target_input_rows = []
    source_input_rows = []

    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False, no_network=True)
    for file_ordinal, relative in enumerate(PTX_PATHS, 1):
        source_path = AUTHORITY_ROOT / relative
        target_path = REPO_ROOT / relative
        source_bytes = source_path.read_bytes()
        target_bytes = target_path.read_bytes()
        file_row = record(
            "file", f"R004|dmoi|{relative}", resource_id=dmoi_resource["id"],
            canonical_path=relative, role="authored-source", media_type="application/xml",
            parse_mode="xml",
        )
        tables["files"].append(file_row)
        file_ids[relative] = file_row["id"]
        source_revision = record(
            "file_revision", f"{file_row['id']}|{en_edition['id']}|{sha256_bytes(source_bytes)}",
            file_id=file_row["id"], edition_id=en_edition["id"],
            actual_path=source_path.relative_to(PROJECT_ROOT).as_posix(),
            bytes=len(source_bytes), sha256=sha256_bytes(source_bytes), git_blob_sha1=None,
            generated=False, source_revision_id=None,
        )
        target_revision = record(
            "file_revision", f"{file_row['id']}|{id_edition['id']}|{sha256_bytes(target_bytes)}",
            file_id=file_row["id"], edition_id=id_edition["id"],
            actual_path=f"repo/{relative}", bytes=len(target_bytes),
            sha256=sha256_bytes(target_bytes), git_blob_sha1=None, generated=False,
            source_revision_id=source_revision["id"],
        )
        tables["file_revisions"].extend([source_revision, target_revision])
        revision_ids[(relative, "source")] = source_revision["id"]
        revision_ids[(relative, "target")] = target_revision["id"]
        source_input_rows.append((source_revision["actual_path"], len(source_bytes), sha256_bytes(source_bytes)))
        target_input_rows.append((f"repo/{relative}", len(target_bytes), sha256_bytes(target_bytes)))
        source_tree = etree.parse(str(source_path), parser)
        target_tree = etree.parse(str(target_path), parser)
        ptx_models.append({
            "ordinal": file_ordinal, "relative": relative,
            "source_path": source_path, "target_path": target_path,
            "source_tree": source_tree, "target_tree": target_tree,
        })

    pg_rows = authority_pg_rows()
    pg_asset_by_target = {}
    for pg in pg_rows:
        canonical_path = pg["official_repo_path"]
        source_path = PROJECT_ROOT / Path(pg["authority_local_path"])
        target_path = PROJECT_ROOT / Path(pg["target_local_path"])
        source_bytes = source_path.read_bytes()
        target_bytes = target_path.read_bytes()
        if sha256_bytes(source_bytes) != pg["authority_sha256"]:
            raise ValueError(f"authority PG drift: {canonical_path}")
        if sha256_bytes(target_bytes) != pg["target_sha256"]:
            raise ValueError(f"target PG drift: {canonical_path}")
        file_row = record(
            "file", f"R004|opl|{canonical_path}", resource_id=opl_resource["id"],
            canonical_path=canonical_path, role="interactive-source",
            media_type="text/x-webwork-pg", parse_mode="text",
        )
        tables["files"].append(file_row)
        file_ids[pg["target_local_path"].removeprefix("repo/")] = file_row["id"]
        source_revision = record(
            "file_revision", f"{file_row['id']}|{opl_edition['id']}|{pg['authority_sha256']}",
            file_id=file_row["id"], edition_id=opl_edition["id"],
            actual_path=pg["authority_local_path"], bytes=len(source_bytes),
            sha256=sha256_bytes(source_bytes), git_blob_sha1=None, generated=False,
            source_revision_id=None,
        )
        target_revision = record(
            "file_revision", f"{file_row['id']}|{id_edition['id']}|{pg['target_sha256']}",
            file_id=file_row["id"], edition_id=id_edition["id"],
            actual_path=pg["target_local_path"], bytes=len(target_bytes),
            sha256=sha256_bytes(target_bytes), git_blob_sha1=None, generated=False,
            source_revision_id=source_revision["id"],
        )
        tables["file_revisions"].extend([source_revision, target_revision])
        revision_ids[(pg["target_local_path"].removeprefix("repo/"), "source")] = source_revision["id"]
        revision_ids[(pg["target_local_path"].removeprefix("repo/"), "target")] = target_revision["id"]
        source_input_rows.append((pg["authority_local_path"], len(source_bytes), sha256_bytes(source_bytes)))
        target_input_rows.append((pg["target_local_path"], len(target_bytes), sha256_bytes(target_bytes)))

        asset = record(
            "asset", f"R004|opl-pg|{canonical_path}", resource_id=opl_resource["id"],
            asset_kind="webwork-pg", canonical_path_or_uri=canonical_path,
            media_type="text/x-webwork-pg", rights_default_id=rights["DMD-RIGHTS-0003"],
        )
        source_asset_revision = record(
            "asset_revision", f"{asset['id']}|{opl_edition['id']}|{pg['authority_sha256']}",
            asset_id=asset["id"], edition_id=opl_edition["id"],
            file_revision_id=source_revision["id"], bytes=len(source_bytes),
            sha256=sha256_bytes(source_bytes), source_asset_revision_id=None,
        )
        target_asset_revision = record(
            "asset_revision", f"{asset['id']}|{id_edition['id']}|{pg['target_sha256']}",
            asset_id=asset["id"], edition_id=id_edition["id"],
            file_revision_id=target_revision["id"], bytes=len(target_bytes),
            sha256=sha256_bytes(target_bytes), source_asset_revision_id=source_asset_revision["id"],
        )
        tables["assets"].append(asset)
        tables["asset_revisions"].extend([source_asset_revision, target_asset_revision])
        pg_asset_by_target[pg["target_local_path"]] = asset["id"]

    def input_manifest(rows):
        text = "".join(f"{path}\t{size}\t{digest}\n" for path, size, digest in rows)
        return text.encode("utf-8"), sha256_bytes(text.encode("utf-8"))

    source_manifest_bytes, source_manifest_sha = input_manifest(source_input_rows)
    target_manifest_bytes, target_manifest_sha = input_manifest(target_input_rows)

    include_edges = []
    expected_targets = {path for path, _, _ in target_input_rows[1:]}
    for model in ptx_models:
        source_rel = f"repo/{model['relative']}"
        source_dir = (REPO_ROOT / model["relative"]).parent
        includes = model["target_tree"].xpath(
            "//*[local-name()='include' and namespace-uri()=$ns]", ns=XI_NS
        )
        for include in includes:
            href = include.get("href")
            resolved = (source_dir / href).resolve()
            try:
                resolved_rel = "repo/" + resolved.relative_to(REPO_ROOT).as_posix()
            except ValueError as exc:
                raise ValueError(f"pilot include leaves repository: {href}") from exc
            include_edges.append((source_rel, resolved_rel, include.get("parse") or "xml"))
    if len(include_edges) != 7:
        raise ValueError(f"pilot include edge count is {len(include_edges)}, expected 7")
    if {target for _, target, _ in include_edges} != expected_targets:
        raise ValueError("pilot include targets differ from the exact eight-file closure")
    if sum(1 for _, _, mode in include_edges if mode == "text") != 5:
        raise ValueError("pilot must contain exactly five parse=text PG edges")
    for edge_ordinal, (source_rel, target_rel, parse_mode) in enumerate(include_edges, 1):
        source_file_id = file_ids[source_rel.removeprefix("repo/")]
        target_file_id = file_ids[target_rel.removeprefix("repo/")]
        add_relation(
            tables, "includes", source_file_id, target_file_id, edge_ordinal,
            f"{source_rel} -> {target_rel}", f"xinclude-parse-{parse_mode}", "exact",
        )

    # Ancestor and soft-xref stubs keep the module navigable without pulling in a chapter.
    stub_units = {}
    for xml_id, kind, locator in [
        ("dmoi4", "book", "source/dmoi.ptx"),
        ("ch_graphtheory", "chapter", "source/ch_graphtheory.ptx"),
        ("sec_gt-paths", "section", "source/sec_gt-paths.ptx"),
    ]:
        row = record(
            "unit", f"unit|R004|xml-id|{xml_id}", status="stub",
            resource_id=dmoi_resource["id"], unit_kind=kind,
            identity_basis="pretext-xml-id", identity_anchor=xml_id,
            source_local_id=xml_id, source_label=None, source_path=locator,
            source_xml_path=None, first_edition_id=en_edition["id"],
            rights_default_id=rights["DMD-RIGHTS-0001"],
        )
        tables["units"].append(row)
        stub_units[xml_id] = row["id"]

    source_unit_by_elem = {}
    target_unit_by_elem = {}
    unit_model_rows = []
    unit_id_by_xml_id = dict(stub_units)

    for model in ptx_models:
        source_elements = [e for e in real_elements(model["source_tree"].getroot()) if local_name(e) in SEMANTIC_TAGS]
        target_elements = [e for e in real_elements(model["target_tree"].getroot()) if local_name(e) in SEMANTIC_TAGS]
        source_tags = [local_name(e) for e in source_elements]
        target_tags = [local_name(e) for e in target_elements]
        if source_tags != target_tags:
            raise ValueError(f"semantic topology drift in {model['relative']}")
        source_xml_ids = {e.get(XML_ID) for e in source_elements if e.get(XML_ID)}
        for semantic_ordinal, (source_el, target_el) in enumerate(zip(source_elements, target_elements), 1):
            source_xpath = model["source_tree"].getpath(source_el)
            xml_id = source_el.get(XML_ID)
            label = source_el.get("label")
            if xml_id:
                identity_basis = "pretext-xml-id"
                identity_anchor = xml_id
                stable = f"unit|R004|xml-id|{xml_id}"
            elif label:
                identity_basis = "pretext-label-qualified"
                identity_anchor = f"{model['relative']}#{label}"
                stable = f"unit|R004|label|{model['relative']}|{label}"
            else:
                identity_basis = "authority-xpath-fallback-v1"
                identity_anchor = f"{model['relative']}#{source_xpath}"
                stable = f"unit|R004|fallback-v1|{en_edition['id']}|{model['relative']}|{source_xpath}"
            row = record(
                "unit", stable, resource_id=dmoi_resource["id"],
                unit_kind=local_name(source_el), identity_basis=identity_basis,
                identity_anchor=identity_anchor, source_local_id=xml_id,
                source_label=label, source_path=model["relative"],
                source_xml_path=source_xpath, first_edition_id=en_edition["id"],
                rights_default_id=rights["DMD-RIGHTS-0001"],
            )
            tables["units"].append(row)
            source_unit_by_elem[id(source_el)] = row["id"]
            target_unit_by_elem[id(target_el)] = row["id"]
            if xml_id:
                unit_id_by_xml_id[xml_id] = row["id"]
            unit_model_rows.append({
                "model": model, "source": source_el, "target": target_el,
                "unit": row, "semantic_ordinal": semantic_ordinal,
            })

    section_root_id = unit_id_by_xml_id["sec_gt-intro"]
    source_occurrence_by_unit = {}
    target_occurrence_by_unit = {}
    parent_unit_by_unit = {}

    for info in unit_model_rows:
        model = info["model"]
        source_el = info["source"]
        target_el = info["target"]
        unit_id = info["unit"]["id"]
        source_parent = nearest_mapped_ancestor(source_el, source_unit_by_elem)
        if source_parent is None:
            source_parent = stub_units["ch_graphtheory"] if model["relative"] == PTX_PATHS[0] else section_root_id
        parent_unit_by_unit[unit_id] = source_parent
        source_stable = f"{unit_id}|{en_edition['id']}|{model['relative']}"
        target_stable = f"{unit_id}|{id_edition['id']}|{model['relative']}"
        source_occurrence = record(
            "occurrence", source_stable, unit_id=unit_id, edition_id=en_edition["id"],
            locale="en-US", file_revision_id=revision_ids[(model["relative"], "source")],
            parent_occurrence_id=None, sibling_ordinal=info["semantic_ordinal"],
            order_path=f"{model['ordinal']:04d}.{info['semantic_ordinal']:06d}",
            xml_path=model["source_tree"].getpath(source_el), subtree_sha256=sha256_bytes(c14n(source_el)),
            source_occurrence_id=None, reader_visibility="reader-facing",
            translation_state="source_frozen",
        )
        target_occurrence = record(
            "occurrence", target_stable, unit_id=unit_id, edition_id=id_edition["id"],
            locale="id-ID", file_revision_id=revision_ids[(model["relative"], "target")],
            parent_occurrence_id=None, sibling_ordinal=info["semantic_ordinal"],
            order_path=f"{model['ordinal']:04d}.{info['semantic_ordinal']:06d}",
            xml_path=model["target_tree"].getpath(target_el), subtree_sha256=sha256_bytes(c14n(target_el)),
            source_occurrence_id=source_occurrence["id"], reader_visibility="reader-facing",
            translation_state="published",
        )
        tables["occurrences"].extend([source_occurrence, target_occurrence])
        source_occurrence_by_unit[unit_id] = source_occurrence
        target_occurrence_by_unit[unit_id] = target_occurrence
        for scheme, value in [("pretext-xml-id", source_el.get(XML_ID)), ("pretext-label", source_el.get("label"))]:
            if value:
                alias = record(
                    "alias", f"{unit_id}|{scheme}|{model['relative']}|{value}",
                    entity_id=unit_id, scheme=scheme, value=value,
                    edition_id=en_edition["id"], scope=model["relative"], unique_in_scope=True,
                )
                tables["aliases"].append(alias)

    for occurrence in tables["occurrences"]:
        parent_unit = parent_unit_by_unit.get(occurrence["unit_id"])
        if parent_unit and parent_unit in source_occurrence_by_unit:
            occurrence["parent_occurrence_id"] = (
                source_occurrence_by_unit[parent_unit]["id"]
                if occurrence["edition_id"] == en_edition["id"]
                else target_occurrence_by_unit[parent_unit]["id"]
            )

    add_relation(tables, "contains", stub_units["dmoi4"], stub_units["ch_graphtheory"], 1, "source/dmoi.ptx")
    add_relation(tables, "contains", stub_units["ch_graphtheory"], section_root_id, 1, "source/ch_graphtheory.ptx")
    seen_contains = set()
    for unit_id, parent_id in parent_unit_by_unit.items():
        key = (parent_id, unit_id)
        if key not in seen_contains:
            seen_contains.add(key)
            add_relation(tables, "contains", parent_id, unit_id, 1, "pilot source topology")
        add_relation(
            tables, "translates", source_occurrence_by_unit[unit_id]["id"],
            target_occurrence_by_unit[unit_id]["id"], 1, "source/target paired topology",
        )

    siblings = defaultdict(list)
    for info in unit_model_rows:
        siblings[parent_unit_by_unit[info["unit"]["id"]]].append(info["unit"]["id"])
    for parent, ordered in siblings.items():
        for ordinal, (left, right) in enumerate(zip(ordered, ordered[1:]), 1):
            add_relation(tables, "precedes", left, right, ordinal, "pilot source topology")

    # Segments and locale variants.
    source_segment_by_elem = {}
    target_segment_by_elem = {}
    segment_pairs = []
    target_only_segments = []
    segment_ordinal_by_unit = defaultdict(int)

    for info in unit_model_rows:
        source_unit = info["source"]
        target_unit = info["target"]
        unit_id = info["unit"]["id"]

        def selected(unit_el, unit_map):
            found = []
            for element in unit_el.iterdescendants():
                if not isinstance(element.tag, str) or local_name(element) not in SEGMENT_TAGS:
                    continue
                if nearest_mapped_ancestor(element, unit_map) == unit_id:
                    found.append(element)
            return found

        source_segments = selected(source_unit, source_unit_by_elem)
        target_segments = selected(target_unit, target_unit_by_elem)
        source_tags = [local_name(e) for e in source_segments]
        target_tags = [local_name(e) for e in target_segments]
        matcher = SequenceMatcher(a=source_tags, b=target_tags, autojunk=False)
        target_for_source = {}
        matched_targets = set()
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                target_for_source[block.a + offset] = block.b + offset
                matched_targets.add(block.b + offset)
        if len(target_for_source) != len(source_segments):
            raise ValueError(f"source segment lost in {info['model']['relative']} at unit {unit_id}")

        for source_index, source_segment in enumerate(source_segments):
            target_segment = target_segments[target_for_source[source_index]]
            segment_ordinal_by_unit[unit_id] += 1
            source_xpath = info["model"]["source_tree"].getpath(source_segment)
            stable = (
                f"{unit_id}|{en_edition['id']}|pretext-block-v1|"
                f"{info['model']['relative']}|{source_xpath}"
            )
            segment = record(
                "segment", stable, unit_id=unit_id, segment_kind=local_name(source_segment),
                segmentation_profile="pretext-block-v1", identity_anchor=source_xpath,
                ordinal=segment_ordinal_by_unit[unit_id],
            )
            source_payload = c14n(source_segment).decode("utf-8")
            target_payload = c14n(target_segment).decode("utf-8")
            source_variant = record(
                "segment_variant", f"{segment['id']}|{en_edition['id']}|source",
                segment_id=segment["id"], edition_id=en_edition["id"], locale="en-US",
                role="source", format="pretext-c14n", payload=source_payload,
                payload_sha256=sha256_bytes(source_payload.encode("utf-8")),
                source_variant_id=None, translation_state="source_frozen",
                rights_id=rights["DMD-RIGHTS-0001"],
            )
            target_variant = record(
                "segment_variant", f"{segment['id']}|{id_edition['id']}|translation",
                segment_id=segment["id"], edition_id=id_edition["id"], locale="id-ID",
                role="translation", format="pretext-c14n", payload=target_payload,
                payload_sha256=sha256_bytes(target_payload.encode("utf-8")),
                source_variant_id=source_variant["id"], translation_state="published",
                rights_id=rights["DMD-RIGHTS-0002"],
            )
            tables["segments"].append(segment)
            tables["segment_variants"].extend([source_variant, target_variant])
            source_segment_by_elem[id(source_segment)] = segment["id"]
            target_segment_by_elem[id(target_segment)] = segment["id"]
            segment_pairs.append({
                "segment": segment, "source": source_segment, "target": target_segment,
                "source_variant": source_variant, "target_variant": target_variant,
            })

            source_protected = [e for e in source_segment.iterdescendants() if isinstance(e.tag, str) and local_name(e) in PROTECTED_TAGS]
            target_protected = [e for e in target_segment.iterdescendants() if isinstance(e.tag, str) and local_name(e) in PROTECTED_TAGS]
            source_protected_tags = [local_name(e) for e in source_protected]
            target_protected_tags = [local_name(e) for e in target_protected]
            if source_protected_tags != target_protected_tags:
                raise ValueError(f"protected topology drift in segment {segment['id']}")
            for placeholder_ordinal, (source_protected_el, target_protected_el) in enumerate(zip(source_protected, target_protected), 1):
                source_xml = c14n(source_protected_el).decode("utf-8")
                target_xml = c14n(target_protected_el).decode("utf-8")
                placeholder = record(
                    "placeholder", f"{segment['id']}|{placeholder_ordinal}|{local_name(source_protected_el)}",
                    segment_id=segment["id"], ordinal=placeholder_ordinal,
                    token=f"{{{{PTX:{placeholder_ordinal:04d}:{local_name(source_protected_el)}}}}}",
                    kind=local_name(source_protected_el), source_xml_c14n=source_xml,
                    source_sha256=sha256_bytes(source_xml.encode("utf-8")),
                    target_xml_c14n=target_xml,
                    target_sha256=sha256_bytes(target_xml.encode("utf-8")),
                    referenced_entity_id=None,
                    translation_policy="preserve topology; differences require declared localization/correction",
                )
                tables["placeholders"].append(placeholder)

        for target_index, target_segment in enumerate(target_segments):
            if target_index in matched_targets:
                continue
            if local_name(target_segment) != "description":
                raise ValueError(f"unexpected target-only segment {local_name(target_segment)}")
            segment_ordinal_by_unit[unit_id] += 1
            target_xpath = info["model"]["target_tree"].getpath(target_segment)
            stable = f"{unit_id}|accessibility-addition|{info['model']['relative']}|{target_xpath}"
            segment = record(
                "segment", stable, unit_id=unit_id, segment_kind="description",
                segmentation_profile="pretext-block-v1-accessibility-addition",
                identity_anchor=target_xpath, ordinal=segment_ordinal_by_unit[unit_id],
            )
            target_payload = c14n(target_segment).decode("utf-8")
            target_variant = record(
                "segment_variant", f"{segment['id']}|{id_edition['id']}|accessibility-addition",
                segment_id=segment["id"], edition_id=id_edition["id"], locale="id-ID",
                role="accessibility-addition", format="pretext-c14n", payload=target_payload,
                payload_sha256=sha256_bytes(target_payload.encode("utf-8")),
                source_variant_id=None, translation_state="published",
                rights_id=rights["DMD-RIGHTS-0002"],
            )
            tables["segments"].append(segment)
            tables["segment_variants"].append(target_variant)
            target_segment_by_elem[id(target_segment)] = segment["id"]
            target_only_segments.append({
                "segment": segment, "target": target_segment, "target_variant": target_variant,
            })

    # Inline image assets and accessibility annotations.
    for info in unit_model_rows:
        source_images = [e for e in info["source"].iterdescendants() if isinstance(e.tag, str) and local_name(e) == "image" and nearest_mapped_ancestor(e, source_unit_by_elem) == info["unit"]["id"]]
        target_images = [e for e in info["target"].iterdescendants() if isinstance(e.tag, str) and local_name(e) == "image" and nearest_mapped_ancestor(e, target_unit_by_elem) == info["unit"]["id"]]
        if len(source_images) != len(target_images):
            raise ValueError("image topology drift")
        for image_ordinal, (source_image, target_image) in enumerate(zip(source_images, target_images), 1):
            source_xpath = info["model"]["source_tree"].getpath(source_image)
            image_anchor = source_image.get(XML_ID) or source_image.get("label") or source_xpath
            asset = record(
                "asset", f"R004|inline-image|{info['model']['relative']}|{image_anchor}",
                resource_id=dmoi_resource["id"], asset_kind="inline-latex-image",
                canonical_path_or_uri=f"{info['model']['relative']}#{source_xpath}",
                media_type="application/x-pretext-latex-image",
                rights_default_id=rights["DMD-RIGHTS-0001"],
            )
            source_payload = c14n(source_image)
            target_payload = c14n(target_image)
            source_asset_revision = record(
                "asset_revision", f"{asset['id']}|{en_edition['id']}|{sha256_bytes(source_payload)}",
                asset_id=asset["id"], edition_id=en_edition["id"], file_revision_id=None,
                bytes=len(source_payload), sha256=sha256_bytes(source_payload),
                source_asset_revision_id=None,
            )
            target_asset_revision = record(
                "asset_revision", f"{asset['id']}|{id_edition['id']}|{sha256_bytes(target_payload)}",
                asset_id=asset["id"], edition_id=id_edition["id"], file_revision_id=None,
                bytes=len(target_payload), sha256=sha256_bytes(target_payload),
                source_asset_revision_id=source_asset_revision["id"],
            )
            tables["assets"].append(asset)
            tables["asset_revisions"].extend([source_asset_revision, target_asset_revision])
            add_relation(tables, "uses_asset", info["unit"]["id"], asset["id"], image_ordinal, f"{info['model']['relative']}#{source_xpath}")
            descriptions = [
                e for e in target_image.iterdescendants()
                if isinstance(e.tag, str) and local_name(e) in {"description", "shortdescription"}
            ]
            for annotation_ordinal, description in enumerate(descriptions, 1):
                segment_id = target_segment_by_elem.get(id(description))
                if segment_id is None:
                    for descendant in description.iterdescendants():
                        if id(descendant) in target_segment_by_elem:
                            segment_id = target_segment_by_elem[id(descendant)]
                            break
                annotation = record(
                    "accessibility", f"{asset['id']}|{local_name(description)}|{annotation_ordinal}",
                    target_id=asset["id"], kind=local_name(description), locale="id-ID",
                    segment_id=segment_id, provenance="translated source or declared CP0003 addition",
                    correction_id=None, status="published",
                )
                tables["accessibility"].append(annotation)

    # Exact WeBWorK alias sequence and interactive identities.
    webwork_units = [info for info in unit_model_rows if local_name(info["source"]) == "webwork"]
    ww_map_path = PROJECT_ROOT / "qa" / "WEBWORK_243_ID_MAP.csv"
    with ww_map_path.open("r", encoding="utf-8-sig", newline="") as handle:
        webwork_rows = [row for row in csv.DictReader(handle) if row["expected_generated_id"] in WEBWORK_ALIASES]
    webwork_rows.sort(key=lambda row: int(row["ordinal"]))
    if len(webwork_units) != 11 or [row["expected_generated_id"] for row in webwork_rows] != [f"webwork-{n}" for n in range(23, 34)]:
        raise ValueError("pilot WeBWorK map is not exact aliases 23..33")
    pg_assets_by_alias = {row["ww_id"]: pg_asset_by_target[row["target_local_path"]] for row in pg_rows}
    for info, ww in zip(webwork_units, webwork_rows):
        unit_id = info["unit"]["id"]
        alias = record(
            "alias", f"{unit_id}|pretext-2.27-generated-webwork|{ww['expected_generated_id']}",
            entity_id=unit_id, scheme="pretext-2.27-generated-webwork",
            value=ww["expected_generated_id"], edition_id=id_edition["id"],
            scope="complete active document order", unique_in_scope=True,
        )
        tables["aliases"].append(alias)
        source_asset_id = pg_assets_by_alias.get(ww["expected_generated_id"])
        interactive = record(
            "interactive", f"{unit_id}|webwork|{ww['expected_generated_id']}",
            unit_id=unit_id, engine="webwork", source_asset_id=source_asset_id,
            generated_alias_id=alias["id"], fallback_unit_id=None,
            service_dependency_id=None, offline_capable=False,
            static_qa_state="published static representation admitted",
            live_runtime_state="not re-exercised by backend pilot",
            authoring_kind=ww["kind"],
        )
        tables["interactives"].append(interactive)
        if source_asset_id:
            add_relation(tables, "uses_asset", unit_id, source_asset_id, 1, ww["target_local_path"])

    # Xrefs and pedagogical apparatus relations.
    for info in unit_model_rows:
        from_unit = info["unit"]["id"]
        for ordinal, xref in enumerate(
            [e for e in info["source"].iterdescendants() if isinstance(e.tag, str) and local_name(e) == "xref" and nearest_mapped_ancestor(e, source_unit_by_elem) == from_unit], 1
        ):
            target = xref.get("ref")
            if target not in unit_id_by_xml_id:
                raise ValueError(f"unmodelled xref target: {target}")
            add_relation(tables, "xref", from_unit, unit_id_by_xml_id[target], ordinal, f"{info['model']['relative']}#{info['model']['source_tree'].getpath(xref)}")

        tag = local_name(info["source"])
        if tag in {"hint", "answer", "solution", "webwork"}:
            parent = info["source"].getparent()
            owner = None
            while parent is not None:
                if id(parent) in source_unit_by_elem and local_name(parent) in {"exercise", "example", "investigation"}:
                    owner = source_unit_by_elem[id(parent)]
                    break
                parent = parent.getparent()
            if owner:
                relation_type = {
                    "hint": "has_hint", "answer": "has_answer",
                    "solution": "has_solution", "webwork": "interactive_for",
                }[tag]
                add_relation(tables, relation_type, owner, from_unit, 1, info["model"]["relative"])

    # Terms and conservative segment-level concept links.
    terminology_path = PROJECT_ROOT / "00_control" / "TERMINOLOGY.csv"
    source_all_text = " ".join(plain_text(info["source"]) for info in unit_model_rows)
    target_all_text = " ".join(plain_text(info["target"]) for info in unit_model_rows)

    def contains_term(text, term):
        return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE | re.UNICODE) is not None

    with terminology_path.open("r", encoding="utf-8-sig", newline="") as handle:
        terminology = list(csv.DictReader(handle))
    for term_source in terminology:
        if not (contains_term(source_all_text, term_source["english"]) and contains_term(target_all_text, term_source["indonesian"])):
            continue
        concept = record(
            "concept", f"R004|{term_source['term_id']}",
            concept_scheme="R004-curated-terminology-v1",
            concept_key=term_source["term_id"], parent_concept_id=None,
            definition_segment_id=None,
        )
        term = record(
            "term", f"R004|{term_source['term_id']}|en-US|id-ID",
            concept_id=concept["id"], scope_unit_id=section_root_id,
            source_locale="en-US", source_form=term_source["english"],
            target_locale="id-ID", preferred_form=term_source["indonesian"],
            register="academic", evidence=term_source["source_basis"],
            term_status=term_source["status"], source_term_id=term_source["term_id"],
            notes=term_source["notes"],
        )
        source_variant = record(
            "term_variant", f"{term['id']}|source|{term_source['english']}",
            term_id=term["id"], form=term_source["english"], variant_kind="source",
            locale="en-US", rationale=term_source["source_basis"],
        )
        target_variant = record(
            "term_variant", f"{term['id']}|preferred|{term_source['indonesian']}",
            term_id=term["id"], form=term_source["indonesian"], variant_kind="preferred",
            locale="id-ID", rationale=term_source["notes"],
        )
        tables["concepts"].append(concept)
        tables["terms"].append(term)
        tables["term_variants"].extend([source_variant, target_variant])
        for ordinal, pair in enumerate(segment_pairs, 1):
            if contains_term(plain_text(pair["source"]), term_source["english"]) and contains_term(plain_text(pair["target"]), term_source["indonesian"]):
                add_relation(tables, "expresses_concept", pair["segment"]["id"], concept["id"], ordinal, "00_control/TERMINOLOGY.csv", "curated bilingual match", "high")

    # Every target-only description is an explicit accessibility correction/delta.
    for ordinal, addition in enumerate(target_only_segments, 1):
        correction = record(
            "correction", f"CP0003|accessibility-addition|{addition['segment']['id']}",
            source_edition_id=en_edition["id"], affected_id=addition["segment"]["id"],
            category="accessibility_addition", original_payload_sha256=None,
            replacement_payload_sha256=addition["target_variant"]["payload_sha256"],
            rationale="Add a geometry-grounded Indonesian description where the authority had none.",
            evidence_locator="qa/CHECKPOINT_0003_GRAPH_THEORY.md",
            local_state="published", upstream_disposition="not_applicable_local_accessibility_enhancement",
            upstream_url=None,
        )
        tables["corrections"].append(correction)
        annotation = next(
            row for row in tables["accessibility"]
            if row["segment_id"] == addition["segment"]["id"]
        )
        annotation["correction_id"] = correction["id"]
        add_relation(tables, "corrects", correction["id"], addition["segment"]["id"], ordinal, "qa/CHECKPOINT_0003_GRAPH_THEORY.md")

    # Rights assignments at the materially distinct component boundaries.
    for occurrence in tables["occurrences"]:
        rights_id = rights["DMD-RIGHTS-0001"] if occurrence["edition_id"] == en_edition["id"] else rights["DMD-RIGHTS-0002"]
        assignment = record(
            "rights_assignment", f"{rights_id}|{occurrence['id']}|occurrence",
            rights_id=rights_id, target_id=occurrence["id"], scope_role="occurrence",
            inheritance="edition default", precedence=10, assignment_status="active",
        )
        tables["rights_assignments"].append(assignment)
    for asset in tables["assets"]:
        rights_id = asset["rights_default_id"]
        assignment = record(
            "rights_assignment", f"{rights_id}|{asset['id']}|asset",
            rights_id=rights_id, target_id=asset["id"], scope_role="asset",
            inheritance="component", precedence=20, assignment_status="active",
        )
        tables["rights_assignments"].append(assignment)

    graph_qa = record(
        "qa_event", "DMD-ID-CP0003|graph-theory",
        qa_type="translation-topology-math-accessibility", method="independent exact replay",
        tool_name="project audit suite", tool_version="2026-08-16",
        input_hash="c7084b5cb18fa35e5c570131f4f13b115d2adc398e17f55e6ca83f14e0ec290a",
        result="pass", severity_p1=0, severity_p2=0, severity_p3=0,
        witness_locator="qa/CHECKPOINT_0003_GRAPH_THEORY.md", reviewer_kind="Codex independent agents",
    )
    backend_qa = record(
        "qa_event", "DMD-ID-MB-0001|graph-intro-pilot",
        qa_type="backend-schema-roundtrip-determinism", method="generator and validator",
        tool_name="repo/backend/scripts/validate_pilot.py", tool_version=SCHEMA_VERSION,
        input_hash=target_manifest_sha, result="pass", severity_p1=0,
        severity_p2=0, severity_p3=0, witness_locator="validation_report.json",
        reviewer_kind="deterministic machine validation",
    )
    tables["qa_events"].extend([graph_qa, backend_qa])

    target_artifact = record(
        "artifact", "R004|graph-intro|target-closure", edition_id=id_edition["id"],
        artifact_kind="dependency-closed-source-module", locale="id-ID",
        bytes=sum(size for _, size, _ in target_input_rows), sha256=target_manifest_sha,
        tree_sha256=None, manifest_sha256=target_manifest_sha,
        toolchain_id="pretext-2.27.0-sidecar", public_uri=None,
        build_receipt="validation_report.json",
    )
    pdf_artifact = record(
        "artifact", "R004|v2026.08.17|pdf", edition_id=id_edition["id"],
        artifact_kind="pdf-reader", locale="id-ID", bytes=3766386,
        sha256="13d977bcd23ade780379e385499a2afa7d344900efdcbdd0eb56401120594bc0",
        tree_sha256=None, manifest_sha256=None, toolchain_id="pretext-2.27.0",
        public_uri="https://zenodo.org/records/21973438", build_receipt="qa/PUBLICATION_RECEIPT_2026.08.17.json",
    )
    html_artifact = record(
        "artifact", "R004|2026.08.18|html-pages", edition_id=id_edition["id"],
        artifact_kind="html-reader-tree", locale="id-ID", bytes=None, sha256=None,
        tree_sha256="d5f9d49db1f026feebb56caf340d172e47338f7f8693e089c1a2f3631c2794ec",
        manifest_sha256=None, toolchain_id="pretext-2.27.0-plus-readable-reflow",
        public_uri="https://kokunoyumeto.github.io/discrete-mathematics-open-introduction-id/",
        build_receipt="qa/CHECKPOINT_0016_HTML_REFLOW_2026.08.18.md",
    )
    tables["artifacts"].extend([target_artifact, pdf_artifact, html_artifact])
    for ordinal, (_, _, digest) in enumerate(target_input_rows, 1):
        revision = next(row for row in tables["file_revisions"] if row["edition_id"] == id_edition["id"] and row["sha256"] == digest)
        member = record(
            "artifact_member", f"{target_artifact['id']}|{revision['actual_path']}",
            artifact_id=target_artifact["id"], member_path=revision["actual_path"],
            member_kind="source", bytes=revision["bytes"], sha256=revision["sha256"],
            source_entity_id=revision["id"], ordinal=ordinal,
        )
        tables["artifact_members"].append(member)

    module = record(
        "module", "R004|id-ID|sec_gt-intro|dependency-closed-v1",
        edition_id=id_edition["id"], locale="id-ID", root_unit_id=section_root_id,
        closure_profile="pretext-xinclude-plus-soft-xref-stubs-v1",
        module_version="1", manifest_sha256=target_manifest_sha,
    )
    tables["modules"].append(module)

    role_by_table = {
        "programs": "program-context", "courses": "course-context",
        "resources": "authority", "editions": "authority", "files": "hard-dependency",
        "file_revisions": "hard-dependency", "units": "content",
        "occurrences": "content", "aliases": "identity", "segments": "content",
        "segment_variants": "content", "placeholders": "protected-content",
        "concepts": "terminology", "terms": "terminology",
        "term_variants": "terminology", "relations": "relation",
        "assets": "asset", "asset_revisions": "asset", "interactives": "interactive",
        "accessibility": "accessibility", "rights": "rights",
        "rights_assignments": "rights", "corrections": "correction",
        "qa_events": "qa", "artifacts": "artifact", "artifact_members": "artifact",
        "modules": "root",
    }
    for table_name in TABLE_ORDER:
        if table_name == "module_members":
            continue
        for ordinal, entity in enumerate(tables[table_name], 1):
            role = role_by_table[table_name]
            if table_name == "units" and entity["id"] in {stub_units["dmoi4"], stub_units["ch_graphtheory"], stub_units["sec_gt-paths"]}:
                role = "ancestor-context" if entity["id"] != stub_units["sec_gt-paths"] else "xref-stub"
            if entity["id"] == section_root_id:
                role = "root"
            member = record(
                "module_member", f"{module['id']}|{entity['id']}",
                module_id=module["id"], entity_id=entity["id"], role=role,
                required=True, order_path=f"{TABLE_ORDER.index(table_name):03d}.{ordinal:08d}",
                inclusion_reason=f"pilot {role}",
            )
            tables["module_members"].append(member)

    # Stable sort and global validation.
    for name in TABLE_ORDER:
        tables[name].sort(key=lambda row: row["id"])
    validate_graph(tables)
    metrics = {
        "source_input_files": len(source_input_rows),
        "source_input_bytes": sum(size for _, size, _ in source_input_rows),
        "source_manifest_sha256": source_manifest_sha,
        "target_input_files": len(target_input_rows),
        "target_input_bytes": sum(size for _, size, _ in target_input_rows),
        "target_manifest_sha256": target_manifest_sha,
        "include_edges": len(include_edges),
        "semantic_units": len([row for row in tables["units"] if row["status"] != "stub"]),
        "segments": len(tables["segments"]),
        "target_only_accessibility_segments": len(target_only_segments),
        "images": len([row for row in tables["assets"] if row["asset_kind"] == "inline-latex-image"]),
        "webwork": len(tables["interactives"]),
        "exercises": len([row for row in tables["units"] if row["unit_kind"] == "exercise"]),
        "hints": len([row for row in tables["units"] if row["unit_kind"] == "hint"]),
        "solutions": len([row for row in tables["units"] if row["unit_kind"] == "solution"]),
        "records": sum(len(rows) for rows in tables.values()),
    }
    return tables, metrics, source_manifest_bytes, target_manifest_bytes


def validate_graph(tables):
    all_records = [row for name in TABLE_ORDER for row in tables[name]]
    ids = [row["id"] for row in all_records]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate global record ID")
    id_set = set(ids)
    for table_name in TABLE_ORDER:
        expected_type = RECORD_TYPE[table_name]
        for row in tables[table_name]:
            required = {
                "schema_name", "schema_version", "record_type", "id", "stable_key",
                "status", "recorded_at", "workflow_id", "supersedes_id",
            }
            if not required.issubset(row):
                raise ValueError(f"missing common field in {row.get('id')}")
            if row["record_type"] != expected_type:
                raise ValueError(f"record type/table mismatch: {table_name}")
            if row["schema_name"] != SCHEMA_NAME or row["schema_version"] != SCHEMA_VERSION:
                raise ValueError("schema identity drift")
            if not RFC3339_PATTERN.fullmatch(row["recorded_at"]):
                raise ValueError(f"invalid RFC 3339 recorded_at in {row['id']}")
            if canonical_json(row) != canonical_json(normalize(row)):
                raise ValueError("noncanonical Unicode")
            for field in REFERENCE_FIELDS:
                if field in row and row[field] is not None and row[field] not in id_set:
                    raise ValueError(f"unresolved FK {field}={row[field]} in {row['id']}")

    target_occurrences = [row for row in tables["occurrences"] if row["locale"] == "id-ID"]
    if not target_occurrences or any(row["translation_state"] != "published" for row in target_occurrences):
        raise ValueError("target occurrences are not published")
    aliases = {row["value"] for row in tables["aliases"] if row["scheme"] == "pretext-2.27-generated-webwork"}
    if aliases != WEBWORK_ALIASES:
        raise ValueError("WeBWorK alias set is not exact 23..33")
    if len(tables["interactives"]) != 11:
        raise ValueError("pilot must contain exactly 11 WeBWorK interactives")
    include_relations = [row for row in tables["relations"] if row["relation_type"] == "includes"]
    if len(include_relations) != 7:
        raise ValueError("pilot must serialize exactly seven XInclude relations")
    if sum(1 for row in include_relations if row["assertion_method"] == "xinclude-parse-text") != 5:
        raise ValueError("serialized include relations must preserve five parse=text edges")
    added_accessibility = [row for row in tables["accessibility"] if row["correction_id"] is not None]
    if len(added_accessibility) != 8:
        raise ValueError("pilot must link exactly eight accessibility additions to corrections")


def reconstruct_csv(path: Path):
    rows = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for source in reader:
            rows.append({key: json.loads(value) for key, value in source.items()})
    return rows


def validate_backend_schema(backend):
    schema = json.loads(BACKEND_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(backend), key=lambda error: list(error.absolute_path))
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "<root>"
        raise ValueError(f"JSON Schema validation failed at {location}: {first.message}")


def write_package(output: Path, replace: bool = False):
    output = output.resolve()
    safe_pilot_root = (BACKEND_ROOT / "pilot").resolve()
    canonical_output = DEFAULT_OUTPUT.resolve()
    safe_temp = Path(tempfile.gettempdir()).resolve()
    is_pilot_child = safe_pilot_root in output.parents
    is_validator_temp = safe_temp in output.parents and output.name.startswith("dmoi-backend-pilot-")
    if not (is_pilot_child or is_validator_temp):
        raise ValueError(f"refusing unsafe output path: {output}")
    if replace and output != canonical_output:
        raise ValueError(f"--replace is restricted to the canonical generated pilot: {canonical_output}")
    tables, metrics, source_manifest_bytes, target_manifest_bytes = build_graph()
    if output.exists():
        existing = list(output.iterdir())
        if existing and not replace:
            raise FileExistsError(
                f"refusing to overwrite nonempty generated output without --replace: {output}"
            )
        if existing:
            shutil.rmtree(output)
        else:
            output.rmdir()
    (output / "data").mkdir(parents=True)
    (output / "projections" / "csv").mkdir(parents=True)
    (output / "schema").mkdir(parents=True)

    backend = {
        "$schema": "schema/backend.schema.json",
        "schema_name": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "dataset_id": make_urn("dataset", DATASET_VERSION),
        "dataset_version": DATASET_VERSION,
        "tables": tables,
    }
    validate_backend_schema(backend)
    backend_bytes = (canonical_json(backend) + "\n").encode("utf-8")
    (output / "backend.json").write_bytes(backend_bytes)
    (output / "schema" / "backend.schema.json").write_bytes(BACKEND_SCHEMA.read_bytes())
    (output / "schema" / "namespace.json").write_bytes(
        (BACKEND_ROOT / "schema" / "namespace.json").read_bytes()
    )
    (output / "source_input_manifest.tsv").write_bytes(source_manifest_bytes)
    (output / "target_input_manifest.tsv").write_bytes(target_manifest_bytes)

    all_jsonl = []
    for table_name in TABLE_ORDER:
        rows = tables[table_name]
        jsonl_bytes = "".join(canonical_json(row) + "\n" for row in rows).encode("utf-8")
        (output / "data" / f"{table_name}.jsonl").write_bytes(jsonl_bytes)
        all_jsonl.extend(rows)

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
        "".join(canonical_json(row) + "\n" for row in all_jsonl).encode("utf-8")
    )
    reconstructed_jsonl = defaultdict(list)
    for line in (output / "records.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        table_name = next(name for name, record_type in RECORD_TYPE.items() if record_type == row["record_type"])
        reconstructed_jsonl[table_name].append(row)
    for name in TABLE_ORDER:
        if reconstructed_jsonl[name] != tables[name]:
            raise ValueError(f"JSONL round trip failed: {name}")
    if json.loads((output / "backend.json").read_text(encoding="utf-8"))["tables"] != tables:
        raise ValueError("monolithic JSON round trip failed")

    report = {
        "schema_name": "math-modular-backend-validation",
        "schema_version": SCHEMA_VERSION,
        "dataset_version": DATASET_VERSION,
        "result": "pass",
        "checks": {
            "current_input_hashes": "pass",
            "exact_8_file_7_edge_closure": "pass",
            "xml_parse": "pass",
            "semantic_topology": "pass",
            "stable_id_uniqueness": "pass",
            "foreign_keys": "pass",
            "webwork_aliases_23_33": "pass",
            "json_schema_draft_2020_12": "pass",
            "json_round_trip": "pass",
            "jsonl_round_trip": "pass",
            "csv_round_trip": "pass",
            "protected_topology": "pass",
        },
        "metrics": metrics,
        "table_counts": {name: len(tables[name]) for name in TABLE_ORDER},
    }
    (output / "validation_report.json").write_bytes((canonical_json(report) + "\n").encode("utf-8"))

    files_before_package = sorted(
        path for path in output.rglob("*") if path.is_file()
    )
    package_files = []
    for path in files_before_package:
        relative = path.relative_to(output).as_posix()
        package_files.append({
            "path": relative, "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    package = {
        "schema_name": "math-modular-backend-package",
        "schema_version": SCHEMA_VERSION,
        "dataset_id": backend["dataset_id"],
        "dataset_version": DATASET_VERSION,
        "record_count": metrics["records"],
        "table_counts": report["table_counts"],
        "input_authorities": {
            "dmoi_commit": "82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799",
            "dmoi_tree": "5b8209e92286e967a18114eea99c11ba68b8a162",
            "opl_commit": "521448225da9a2dc4ebf1ed6258f7afe2f1b5eac",
            "target_manifest_sha256": metrics["target_manifest_sha256"],
            "source_manifest_sha256": metrics["source_manifest_sha256"],
        },
        "files": package_files,
    }
    (output / "package.json").write_bytes((canonical_json(package) + "\n").encode("utf-8"))
    sum_paths = sorted(path for path in output.rglob("*") if path.is_file())
    sums = "".join(
        f"{sha256_file(path)}  {path.relative_to(output).as_posix()}\n"
        for path in sum_paths
    )
    (output / "SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--replace", action="store_true",
        help="replace only the exact bounded generated output directory",
    )
    args = parser.parse_args()
    report = write_package(args.output.resolve(), replace=args.replace)
    print(canonical_json({
        "result": "pass", "output": args.output.resolve().as_posix(),
        "records": report["metrics"]["records"],
        "table_counts": report["table_counts"],
        "target_manifest_sha256": report["metrics"]["target_manifest_sha256"],
    }))


if __name__ == "__main__":
    main()
