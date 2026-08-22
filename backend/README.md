# DMOI4 Bahasa Indonesia — modular backend

This directory contains the additive, locale-neutral backend for the completed
Bahasa Indonesia fourth edition of Oscar Levin's *Discrete Mathematics: An
Open Introduction*. It indexes the existing reader; it does not replace,
retranslate, or silently rewrite the PreTeXt, exercises, WeBWorK content,
interactivity, or accessibility text.

Translation provenance: **OpenAI Codex gpt-5.6-sol, Ultra.**

## Admitted packages

`pilot/graph-intro` is the frozen v0.1 identity fixture. Its dependency-closed
Graph Theory introduction contains 65 files, 6,026 normalized records, and all
28 original entity tables. Every pilot UUID is retained by the full package.

`full/dmoi4-id` is the admitted book-wide backend:

- 80 files / 436,984,467 bytes / 163,583 normalized records;
- 263 source files and 262 ordered include edges;
- 3,307 semantic units, 7,337 stable segments, 14,657 locale variants, and
  11,501 protected placeholders;
- 252 interactive/code components, 230 images with accessibility coverage,
  106 curated terms/xrefs, and 840 index-entry units;
- 114 correction claims with 114 evidence bindings, including unresolved
  bindings retained explicitly without invented locators;
- seven compiled rights rules and 514 rule-membership records, preserving the
  component-specific notices for all 144 imported Open Problem Library files;
- two dependency-closed modules, four artifact summaries, and exact derived
  input bindings for the source, PDF, and HTML artifact surfaces.

Canonical package hashes:

- `package.json`: `ebcea79ba19cdd0f08f1bf6444928fcf8bda8a5641535e59c20c9ee230763d20`;
- `backend.json`: `f35bfed44232734157acf83d6d0f3c5e0c3a36c31bce4fc13573c6a1005e946e`;
- `records.jsonl`: `7768dab83cd82b7d274b5d0555a9965a6d19e79b5e2149ef1b7134e9bdefa0c6`;
- `SHA256SUMS`: `e52098ab7e9a72f31161552d42eb4d611b946b0120fd3ff3620f38abe5f8fe55`.

The installed validator, JSON Schema validation, projection round trips, full
module-local foreign-key closure, and two byte-identical disposable
regenerations pass. The independent correction/rights and semantic audits
closed at P1=0, P2=0, P3=0. See
the separately preserved maintenance-evidence checkpoint CP0019 for the exact
admission boundary; that private lane receipt is intentionally not bundled in
the portable data product.

## Select a portable module

The release ZIP is a self-contained data product. After extracting it, run the
selector from the extracted `backend` directory; it reads only the admitted
`full/dmoi4-id` package carried beside it:

```powershell
cd backend
python scripts/select_module.py --check
python scripts/select_module.py --unit sec_gt-intro `
  --alias-scheme pretext-xml-id --descendants all --ancestors all `
  --xrefs stub --output selections/my-sec-gt-intro
```

`--check` performs two byte-identical in-memory selections and verifies the
admitted package before returning. Selection never parses reader source,
invokes a build, or uses Git or the network. Output is restricted to a fresh
child of this backend's `selections` directory.

## Maintain and regenerate in the evidence lane

The generators are maintenance tools, not standalone-clone tools. They require
the complete evidence lane containing the pinned `authority`, translated
`repo/source`, `qa`, and `00_control` inputs. From that lane's `repo/backend`
directory, the bounded maintenance commands are:

```powershell
python scripts/generate_pilot.py --replace
python scripts/validate_pilot.py
python scripts/generate_full.py --replace
python scripts/validate_full.py
```

The default layout is resolved from the scripts' enclosing `backend`
directory. A maintainer moving the tools may set `DMOI_BACKEND_ROOT` and
`DMOI_PROJECT_ROOT` to exact absolute paths. The generators perform no Git or
network operation and do not build the reader. Canonical replacement is
restricted to each exact generated-output directory. The full validator checks
the installed package, then regenerates in bounded temporary directories and
removes those temporary outputs after comparison.

JSON and JSONL are the canonical interchange forms. CSV files are deterministic
lossless projections whose cells contain canonical JSON scalar values,
including `null`. The package carries its Draft 2020-12 schema and frozen UUID
namespace so it can be validated without relying on the working tree.

## Identity and provenance

Canonical identifiers are UUIDv5 URNs under the frozen namespace in
`schema/namespace.json`. Upstream `xml:id` is preferred; labels are qualified
by authority path; otherwise the frozen first-ingest authority path and
structural XML path are used. Wording, page layout, rendering, and translated
locale do not change semantic identity. PreTeXt-generated `webwork-N` values
remain scoped aliases because they depend on document order and toolchain
behavior.

Authority is commit- and hash-bound. Source and target variants, corrections,
accessibility additions, component rights, runtime dependencies, and generated
artifacts remain separate records. Ambiguous historical corrections are
preserved as unresolved evidence instead of being forced onto a fabricated
segment or file revision.

## Publication boundary

The backend is published in this mirror at [`backend-v1`](https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/tag/backend-v1). The
annotated tag is bound to source commit `b1f46a7db6dc24710f01f8c33759e5135da46f11`; the verified public
receipt and central-hub registration are under `handoff/`. No backend Zenodo
deposit was made. The existing `v2026.08.17` reader publication, Pages reader,
and DOI remain unchanged.
In the maintenance evidence lane, the deterministic release bundle is frozen at
`releases/r004-dmoi4-id-backend-v1/DMD_ID_MODULAR_BACKEND_V1.zip`; its exact
external identity is recorded in `release_receipt.json` beside it. The receipt
is deliberately outside the archive so the archive never contains its own
digest. The source publication additionally carries
`handoff/CENTRAL_HUB_REGISTRATION.json` and
`handoff/BACKEND_ENVELOPE_HANDOFF.md`; they provide the machine and human
handoffs.
The publication transaction was API-only and bounded to the exact backend
paths, tag, release, and public-receipt child recorded in the handoff.
