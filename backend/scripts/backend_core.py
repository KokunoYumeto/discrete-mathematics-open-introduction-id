#!/usr/bin/env python3
"""Bounded deterministic helpers for the additive full-edition backend.

This module reads only the pinned DMOI/OPL authorities, the completed reader
source, and their exact ledgers.  It performs no Git, network, reader build, or
reader-source mutation.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import posixpath
from collections import Counter
from pathlib import Path

from lxml import etree


SCRIPT = Path(__file__).resolve()
BACKEND_ROOT = Path(
    os.environ.get("DMOI_BACKEND_ROOT", SCRIPT.parents[1])
).resolve()
REPO_ROOT = BACKEND_ROOT.parent
PROJECT_ROOT = Path(
    os.environ.get("DMOI_PROJECT_ROOT", REPO_ROOT.parent)
).resolve()
MANIFEST_ROOT = BACKEND_ROOT / "manifests"
QA_ROOT = PROJECT_ROOT / "qa"
AUTHORITY_ROOT = (
    PROJECT_ROOT
    / "authority"
    / "upstream-82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
    / "discrete-book-82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
)

DMOI_COMMIT = "82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799"
DMOI_TREE = "5b8209e92286e967a18114eea99c11ba68b8a162"
OPL_COMMIT = "521448225da9a2dc4ebf1ed6258f7afe2f1b5eac"
OPL_TREE = "b2685c2bf967afea87747f089b4fc7f1e7d4f768"
XI_INCLUDE = "{http://www.w3.org/2001/XInclude}include"

TARGET_MANIFEST = "target_closure_dfs.tsv"
TARGET_EDGES = "target_include_edges.tsv"
SOURCE_MANIFEST = "authority_book_closure_dfs.tsv"
AUTHORITY_INPUTS = "authority_input_manifest.tsv"
PAIR_MANIFEST = "authority_target_pairs.tsv"
RECEIPT = "manifest_receipt.json"
SUMS = "SHA256SUMS"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def read_csv(relative: str) -> list[dict[str, str]]:
    path = PROJECT_ROOT / relative
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _safe_relative(source: str, href: str) -> str:
    if not href or "\\" in href:
        raise ValueError(f"invalid include href in {source}: {href!r}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), href))
    if resolved.startswith("../") or resolved == ".." or resolved.startswith("/"):
        raise ValueError(f"include leaves bounded root: {source} -> {href}")
    return resolved


def discover_closure(
    filesystem_root: Path, start: str = "source/dmoi.ptx"
) -> tuple[list[dict], list[dict]]:
    """Return deterministic depth-first file rows and document-order edges."""

    filesystem_root = filesystem_root.resolve()
    parser = etree.XMLParser(
        remove_blank_text=False, resolve_entities=False, no_network=True
    )
    files: list[dict] = []
    edges: list[dict] = []
    seen: dict[str, str] = {}

    def visit(relative: str, parse_mode: str) -> None:
        relative = posixpath.normpath(relative)
        previous = seen.get(relative)
        if previous is not None:
            if previous != parse_mode:
                raise ValueError(
                    f"conflicting parse modes for {relative}: {previous}, {parse_mode}"
                )
            return
        candidate = (filesystem_root / Path(relative)).resolve()
        try:
            candidate.relative_to(filesystem_root)
        except ValueError as exc:
            raise ValueError(f"closure path leaves bounded root: {relative}") from exc
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        seen[relative] = parse_mode
        payload = candidate.read_bytes()
        files.append(
            {
                "relative_path": relative,
                "parse_mode": parse_mode,
                "bytes": len(payload),
                "sha256": sha256_bytes(payload),
            }
        )
        if parse_mode != "xml":
            return
        tree = etree.parse(str(candidate), parser)
        for include in tree.getroot().iter(XI_INCLUDE):
            href = include.get("href")
            target = _safe_relative(relative, href)
            mode = include.get("parse") or "xml"
            if mode not in {"xml", "text"}:
                raise ValueError(f"unsupported parse mode {mode!r} at {relative}")
            edges.append(
                {
                    "source_path": relative,
                    "target_path": target,
                    "parse_mode": mode,
                }
            )
            visit(target, mode)

    visit(start, "xml")
    return files, edges


def _assert_closure_shape(
    label: str,
    files: list[dict],
    edges: list[dict],
    expected_files: int,
    expected_edges: int,
    expected_suffixes: dict[str, int],
) -> None:
    suffixes = Counter(Path(row["relative_path"]).suffix for row in files)
    if len(files) != expected_files or len(edges) != expected_edges:
        raise ValueError(
            f"{label} closure is {len(files)} files/{len(edges)} edges, "
            f"expected {expected_files}/{expected_edges}"
        )
    if dict(sorted(suffixes.items())) != dict(sorted(expected_suffixes.items())):
        raise ValueError(f"{label} suffix profile drift: {dict(suffixes)}")
    paths = [row["relative_path"] for row in files]
    if len(paths) != len(set(paths)):
        raise ValueError(f"{label} closure has duplicate file paths")


def _legacy_target_expectations() -> dict[str, dict]:
    expectations: dict[str, dict] = {}
    for row in read_csv("qa/SOURCE_CLOSURE_MANIFEST.csv"):
        expectations[row["relative_path"]] = {
            "bytes": int(row["bytes"]),
            "sha256": row["sha256"],
            "ledger": "qa/SOURCE_CLOSURE_MANIFEST.csv",
        }
    for row in read_csv("qa/TRANSLATION_CHECKPOINTS.csv"):
        expectations[row["relative_path"]] = {
            "bytes": int(row["target_bytes"]),
            "sha256": row["target_sha256"],
            "ledger": "qa/TRANSLATION_CHECKPOINTS.csv",
        }
    for row in read_csv("qa/WEBWORK_EMBED_PTX_SHA256.csv"):
        relative = row["ptx_path"].removeprefix("repo/")
        expectations[relative] = {
            "bytes": int(row["after_bytes"]),
            "sha256": row["after_sha256"],
            "ledger": "qa/WEBWORK_EMBED_PTX_SHA256.csv",
        }
    for row in read_csv("qa/OPL_ID_TRANSLATION_MANIFEST.csv"):
        relative = row["target_local_path"].removeprefix("repo/")
        expectations[relative] = {
            "bytes": int(row["target_bytes"]),
            "sha256": row["target_sha256"],
            "ledger": "qa/OPL_ID_TRANSLATION_MANIFEST.csv",
        }
    return expectations


def collect_manifest_state() -> dict:
    source_files, source_edges = discover_closure(AUTHORITY_ROOT)
    target_files, target_edges = discover_closure(REPO_ROOT)
    _assert_closure_shape(
        "authority book",
        source_files,
        source_edges,
        119,
        118,
        {".ptx": 109, ".tex": 7, ".pg": 3},
    )
    _assert_closure_shape(
        "target",
        target_files,
        target_edges,
        263,
        262,
        {".ptx": 109, ".tex": 7, ".pg": 147},
    )

    source_by_path = {row["relative_path"]: row for row in source_files}
    target_by_path = {row["relative_path"]: row for row in target_files}
    opl_rows = read_csv("qa/OPL_ID_TRANSLATION_MANIFEST.csv")
    if len(opl_rows) != 144:
        raise ValueError(f"OPL translation manifest has {len(opl_rows)} rows")

    pairs: list[dict] = []
    authority_inputs: list[dict] = []
    for source in source_files:
        relative = source["relative_path"]
        target = target_by_path.get(relative)
        if target is None:
            raise ValueError(f"target omits authority file {relative}")
        actual_authority = AUTHORITY_ROOT / relative
        if (
            actual_authority.stat().st_size != source["bytes"]
            or sha256_file(actual_authority) != source["sha256"]
        ):
            raise ValueError(f"book authority drift: {relative}")
        locator = actual_authority.relative_to(PROJECT_ROOT).as_posix()
        authority_inputs.append(
            {
                "authority_locator": locator,
                "bytes": source["bytes"],
                "sha256": source["sha256"],
                "component": "dmoi",
            }
        )
        pairs.append(
            {
                "target_relative_path": relative,
                "parse_mode": target["parse_mode"],
                "target_bytes": target["bytes"],
                "target_sha256": target["sha256"],
                "authority_locator": locator,
                "authority_bytes": source["bytes"],
                "authority_sha256": source["sha256"],
                "component": "dmoi",
                "official_repo_path": relative,
            }
        )

    for row in opl_rows:
        relative = row["target_local_path"].removeprefix("repo/")
        target = target_by_path.get(relative)
        if target is None:
            raise ValueError(f"target closure omits OPL row {relative}")
        authority = PROJECT_ROOT / row["authority_local_path"]
        target_path = PROJECT_ROOT / row["target_local_path"]
        if (
            authority.stat().st_size != int(row["authority_bytes"])
            or sha256_file(authority) != row["authority_sha256"]
        ):
            raise ValueError(f"OPL authority drift: {row['official_repo_path']}")
        if (
            target_path.stat().st_size != int(row["target_bytes"])
            or sha256_file(target_path) != row["target_sha256"]
        ):
            raise ValueError(f"OPL target drift: {relative}")
        authority_inputs.append(
            {
                "authority_locator": row["authority_local_path"],
                "bytes": int(row["authority_bytes"]),
                "sha256": row["authority_sha256"],
                "component": "opl",
            }
        )
        pairs.append(
            {
                "target_relative_path": relative,
                "parse_mode": target["parse_mode"],
                "target_bytes": target["bytes"],
                "target_sha256": target["sha256"],
                "authority_locator": row["authority_local_path"],
                "authority_bytes": int(row["authority_bytes"]),
                "authority_sha256": row["authority_sha256"],
                "component": "opl",
                "official_repo_path": row["official_repo_path"],
            }
        )

    pair_paths = [row["target_relative_path"] for row in pairs]
    if len(pairs) != 263 or len(pair_paths) != len(set(pair_paths)):
        raise ValueError("authority pairing is not an exact 263-row bijection")
    if set(pair_paths) != set(target_by_path):
        raise ValueError("authority pair set differs from target closure")

    legacy = _legacy_target_expectations()
    if set(legacy) != set(target_by_path):
        raise ValueError("legacy composite path set differs from target closure")
    mismatches = []
    for relative in sorted(target_by_path):
        target = target_by_path[relative]
        expected = legacy[relative]
        if (target["bytes"], target["sha256"]) != (
            expected["bytes"],
            expected["sha256"],
        ):
            mismatches.append(
                {
                    "relative_path": relative,
                    "legacy_ledger": expected["ledger"],
                    "legacy_bytes": expected["bytes"],
                    "legacy_sha256": expected["sha256"],
                    "current_bytes": target["bytes"],
                    "current_sha256": target["sha256"],
                }
            )

    return {
        "source_files": source_files,
        "source_edges": source_edges,
        "target_files": target_files,
        "target_edges": target_edges,
        "authority_inputs": authority_inputs,
        "pairs": pairs,
        "legacy_mismatches": mismatches,
    }


def _render_manifest_files(state: dict) -> dict[str, bytes]:
    target_manifest = "".join(
        f"{row['relative_path']}\t{row['bytes']}\t{row['sha256']}\n"
        for row in state["target_files"]
    ).encode("utf-8")
    target_edges = "".join(
        f"{row['source_path']}\t{row['target_path']}\t{row['parse_mode']}\n"
        for row in state["target_edges"]
    ).encode("utf-8")
    source_manifest = "".join(
        f"{row['relative_path']}\t{row['bytes']}\t{row['sha256']}\n"
        for row in state["source_files"]
    ).encode("utf-8")
    authority_inputs = "".join(
        f"{row['authority_locator']}\t{row['bytes']}\t{row['sha256']}\t{row['component']}\n"
        for row in state["authority_inputs"]
    ).encode("utf-8")
    pairs = "".join(
        "\t".join(
            str(row[field])
            for field in (
                "target_relative_path",
                "parse_mode",
                "target_bytes",
                "target_sha256",
                "authority_locator",
                "authority_bytes",
                "authority_sha256",
                "component",
                "official_repo_path",
            )
        )
        + "\n"
        for row in state["pairs"]
    ).encode("utf-8")
    receipt = {
        "schema": "dmoi-id-full-backend-manifest-receipt-v1",
        "authority": {
            "dmoi_commit": DMOI_COMMIT,
            "dmoi_tree": DMOI_TREE,
            "opl_commit": OPL_COMMIT,
            "opl_tree": OPL_TREE,
        },
        "source_book_closure": {
            "files": len(state["source_files"]),
            "edges": len(state["source_edges"]),
            "bytes": sum(row["bytes"] for row in state["source_files"]),
            "manifest_sha256": sha256_bytes(source_manifest),
        },
        "target_closure": {
            "files": len(state["target_files"]),
            "edges": len(state["target_edges"]),
            "bytes": sum(row["bytes"] for row in state["target_files"]),
            "manifest_sha256": sha256_bytes(target_manifest),
            "edges_sha256": sha256_bytes(target_edges),
        },
        "authority_inputs": {
            "files": len(state["authority_inputs"]),
            "manifest_sha256": sha256_bytes(authority_inputs),
        },
        "authority_target_pairs": {
            "rows": len(state["pairs"]),
            "manifest_sha256": sha256_bytes(pairs),
        },
        "legacy_composite": {
            "path_set_matches": True,
            "current_byte_mismatches": len(state["legacy_mismatches"]),
            "mismatches": state["legacy_mismatches"],
            "disposition": "superseded for target-byte authority by this exact current DFS manifest",
        },
    }
    receipt_bytes = (canonical_json(receipt) + "\n").encode("utf-8")
    return {
        TARGET_MANIFEST: target_manifest,
        TARGET_EDGES: target_edges,
        SOURCE_MANIFEST: source_manifest,
        AUTHORITY_INPUTS: authority_inputs,
        PAIR_MANIFEST: pairs,
        RECEIPT: receipt_bytes,
    }


def freeze_manifests(output: Path = MANIFEST_ROOT) -> dict:
    output = output.resolve()
    if output != MANIFEST_ROOT.resolve():
        raise ValueError(f"refusing noncanonical manifest output: {output}")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"refusing to overwrite nonempty manifest root: {output}")
    output.mkdir(parents=True, exist_ok=True)
    rendered = _render_manifest_files(collect_manifest_state())
    for name, payload in rendered.items():
        (output / name).write_bytes(payload)
    sums = "".join(
        f"{sha256_file(output / name)}  {name}\n" for name in sorted(rendered)
    )
    (output / SUMS).write_text(sums, encoding="utf-8", newline="\n")
    return replay_manifests(output)


def replay_manifests(output: Path = MANIFEST_ROOT) -> dict:
    output = output.resolve()
    rendered = _render_manifest_files(collect_manifest_state())
    mismatches = []
    for name, expected in rendered.items():
        path = output / name
        if not path.is_file() or path.read_bytes() != expected:
            mismatches.append(name)
    sums_path = output / SUMS
    listed_sums: dict[str, str] = {}
    if sums_path.is_file():
        for line in sums_path.read_text(encoding="utf-8").splitlines():
            if not line:
                continue
            try:
                digest, name = line.split("  ", 1)
            except ValueError:
                mismatches.append(SUMS)
                continue
            if name in listed_sums:
                mismatches.append(SUMS)
                continue
            listed_sums[name] = digest
        for name, digest in listed_sums.items():
            candidate = output / name
            if (
                not candidate.is_file()
                or len(digest) != 64
                or sha256_file(candidate) != digest
            ):
                mismatches.append(name)
        for name, payload in rendered.items():
            if listed_sums.get(name) != sha256_bytes(payload):
                mismatches.append(SUMS)
    else:
        mismatches.append(SUMS)
    receipt = json.loads(rendered[RECEIPT])
    return {
        "result": "pass" if not mismatches else "fail",
        "mismatches": mismatches,
        "files": len(rendered) + 1,
        "target_files": receipt["target_closure"]["files"],
        "target_edges": receipt["target_closure"]["edges"],
        "target_bytes": receipt["target_closure"]["bytes"],
        "target_manifest_sha256": receipt["target_closure"]["manifest_sha256"],
        "target_edges_sha256": receipt["target_closure"]["edges_sha256"],
        "legacy_mismatches": receipt["legacy_composite"]["current_byte_mismatches"],
        "sha256sums_sha256": sha256_file(sums_path) if sums_path.is_file() else None,
    }
