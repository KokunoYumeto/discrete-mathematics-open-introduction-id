# R004 backend-envelope handoff

This is the human-facing handoff for the DMOI4 Bahasa Indonesia modular
backend. The machine registration beside it is the central-hub ingestion
record. The verified mirror-publication state is recorded in
`GITHUB_PUBLICATION_RECEIPT.json` beside them.

## What should be reused across language lanes

1. **Stable semantic identity, separate locale variants.** UUIDv5 identities
   come from authority-qualified source structure, never translated wording or
   rendered page position. Source and target text are separate segment
   variants under one locale-neutral segment.
2. **Canonical data plus lossless projections.** JSON/JSONL is canonical; CSV
   is deterministic and imports without type loss because scalar cells use
   canonical JSON spelling, including `null`.
3. **Dependency-closed selection.** A module selector accepts a stable ID or
   qualified alias, adds requested ancestors/descendants, recursively closes
   hard dependencies, and either includes or explicitly stubs cross-references.
4. **Rights as rules and compiled facts.** Component selectors, precedence,
   notices, and exceptions remain as seven auditable rules; compiled
   assignments make downstream packaging simple without erasing provenance.
5. **Corrections as claims plus bindings.** The 114 historical source/target
   claims are preserved separately from operational corrections. Unresolved
   evidence remains explicitly unresolved; no file, XPath, or payload is
   invented to satisfy a foreign key.
6. **Artifacts distinguish physical and logical membership.** PDF and HTML
   delivery artifacts carry exact logical derived-input revision bindings.
   This proves component provenance without claiming that PTX/PG bytes are
   physically embedded unchanged in an opaque PDF or rendered page tree.
7. **Pilot identity is permanent.** All 6,026 v0.1 pilot UUIDs survive the
   book-wide expansion. The pilot is an interoperability fixture, not a second
   competing ontology.

## DMOI-specific adaptations

- PreTeXt `xml:id` values are preferred identities; duplicate or order-sensitive
  labels are authority-path qualified aliases.
- `webwork-N` is retained as a scoped alias, while each of 243 WeBWorK items
  receives a durable identity independent of document-order numbering.
- Protected mathematics, code, and xref tokens are represented explicitly.
  Declared topology changes (including `m` to `md` layout splits and genuine
  target-only math nodes) are correction/delta records, not fake source tokens.
- The 840 PreTeXt index entries are units in their own right. The 106 curated
  bilingual terms are a terminology layer, not a false claim of complete index
  equivalence.
- OPL raw PG files retain their component notices and source-family provenance;
  PreTeXt/Runestone runtime software and remote services remain separate.

## Tradeoffs for the cross-lane audit

- The fully denormalized canonical JSON is intentionally easy to verify and
  exchange, but large: 436,984,467 bytes across the 80-file package. The
  deterministic ZIP reduces the distribution to 58,457,037 bytes. A future
  envelope revision may add SQLite or Parquet as a derived projection, never as
  a replacement for canonical JSON/JSONL/CSV.
- Exact source structural paths are stable within the frozen authority. A
  future upstream edition needs an explicit identity-migration/crosswalk pass;
  path coincidence alone must not silently merge changed semantic units.
- Module closure currently follows declared record foreign keys. Cross-book
  pedagogical prerequisites such as A30 to B10 are separate course relations,
  so a curriculum hub can choose whether to materialize them as full resource
  dependencies or contextual stubs.
- A generic common envelope is useful for every corpus, but corpus-specific
  strict schemas should remain allowed. Here, `backend-full.schema.json`
  strengthens the generic record envelope with table-specific types and
  required fields.

## Mirror publication

The backend is published as the bounded [`backend-v1`](https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/tag/backend-v1) release in the
existing DMOI mirror. The transaction did not mutate or retag `v2026.08.17`.
Published release asset:

- `DMD_ID_MODULAR_BACKEND_V1.zip`
- 58,457,037 bytes
- SHA-256
  `0392c353b7bd3f69fd93c1e6ff82ddc53f44f2683a2febf421de63068cb637ef`

The archive uses the same `backend/...` layout as the mirror. Its selector was
executed successfully from a disposable extraction containing no private
authority, QA, control, or workspace paths. Full regeneration remains a
maintenance operation requiring the separately preserved evidence lane.

The annotated tag points to immutable source commit `b1f46a7db6dc24710f01f8c33759e5135da46f11`. A
forward child commit adds the verified public receipt and updates only the
publication-state documentation and handoff checksums. The receipt binds the
exact remote commit, tag, release ID, asset IDs/bytes/hashes, and URL.

## Central-hub handoff

The hub should ingest the public `CENTRAL_HUB_REGISTRATION.json`, display
the existing reader links and license summary, and expose unit/module selection
by stable ID or alias. Its backend release locator is `https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/tag/backend-v1`. The
backend archival-record/DOI fields remain null because no separate backend
deposit was made. Do not repoint the existing reader DOI.
