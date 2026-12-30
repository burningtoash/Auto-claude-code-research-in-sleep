# Preserve Upstream Research Wiki Schema with Validated Capture Gate

Status: accepted

We keep ARIS's upstream `tools/research_wiki.py` and its four-entity directory layout (`papers/`, `ideas/`, `experiments/`, `claims/`) unmodified, and enforce a CFD domain capture gate in shared references: only `G0–G5`-verified `Benchmark` outcomes and `Production Batch` summaries (tagged with `protocol_id` and `verification_status: VALIDATED`) may be ingested into `research-wiki/experiments/`, while failed or unvalidated `Attempt`s are strictly confined to local study logs (`findings.md`).

## Considered Options

- **Fork `research_wiki.py` to rename entities to `studies/`, `benchmarks/`, `protocols/`, `batches/`**: mirrors `GLOSSARY.md` literally, but creates permanent merge friction against upstream wiki deduplication, linting, and graph tooling fixes.

## Consequences

- Future readers will see `research-wiki/experiments/` despite `GLOSSARY.md` avoiding the term `Experiment`; the directory name is an upstream storage schema boundary, not a relaxation of domain terminology.
- Every CFD skill that writes to `research-wiki` must run the `VALIDATED` capture check first so unverified solver failures never poison cross-study memory.
