# CFD Verification, Portability, and Wiki Capture Contract

Authoritative domain rules for all `cfd-*` skills (see `GLOSSARY.md` and `docs/adr/0001..0004`).

## 1. Canonical Domain Language

Use these exact terms across plans, logs, wiki entries, and reports:
- **Study** (avoid: Project, Topic, Experiment)
- **Benchmark** (read-only literature reference; avoid: Ground Truth, Baseline)
- **Verification Gate** (`G0`–`G5`; avoid: Check, Sanity Test)
- **Numerical Protocol** (frozen discretization/solver/precision/backend snapshot; avoid: Locked Mesh, Hyperparameters)
- **Case** (single physical control parameter set under a frozen protocol; avoid: Experiment, Job)
- **Attempt** (one solver execution; avoid: Run, Trial)
- **Production Batch** (resumable formal Cases launched only after G5 + Human Gate 2; avoid: Sweep, Queue)
- **Compute Backend** (`local-cpu` | `local-cuda` | `remote-ssh` | `hpc-scheduler`)
- **Physics Template** (locked solver script such as `cfd/templates/waterlily_2d_fixed.jl`)
- **Style Corpus** (writer-only exemplar fluid-mechanics papers; never expose to reviewers/auditors)

## 2. Deterministic Hard Middle (ADR-0002)

1. **Immutable referee isolation**: Agents MUST NEVER relax tolerances in `cfd/benchmarks/*/reference.json`, edit `cfd/engine/verifiers.py` to force `PASS`, or fork per-Case ad-hoc copies of a locked `Physics Template`.
2. **Scientific vs Performance decoupling**: `scientific_status` (`PASS | FAIL | INCOMPLETE`) is independent of `performance_status` (`WITHIN_BUDGET | OVER_BUDGET`). Wall-clock timeout is a resource event, never a scientific failure.
3. **Anti-mixing rule**: Every mesh/timestep/domain convergence sequence MUST share identical `Compute Backend`, floating-point precision (`Float64` or `Float32`), and `WaterLily` version (`v1.13+`).
4. **Two Mandatory Human Checkpoints**:
   - **Human Gate 1** (end of W1): Pause and obtain explicit user approval before locking the Study hypothesis, Benchmark selection, and Case matrix.
   - **Human Gate 2** (end of W1.5): Pause after `G0–G5` PASS and obtain explicit user approval (`--approve-human-gate-2`) before releasing a `Production Batch` or submitting remote cluster jobs.

## 3. Research Wiki Capture Gate (ADR-0004)

Upstream `research-wiki/` retains its four directories (`papers/`, `ideas/`, `experiments/`, `claims/`) for sync compatibility, subject to a hard CFD capture gate:
- `papers/`: ingest fluid-mechanics literature; tag `Benchmark` papers with blockage ratio, boundary conditions, Reynolds range, and error ceilings.
- `experiments/`: **ONLY** `G0–G5`-verified `Benchmark` validation outcomes and `Production Batch` summaries carrying `protocol_sha256` and `verification_status: VALIDATED` may be ingested.
- **PROHIBITED**: Never ingest failed, crashed, timed-out, or unvalidated `Attempt`s into `research-wiki/`. Confine diagnostic failures to Study-local `findings.md`.

## 4. Storage Tiers (L0–L4) & Cross-Machine Portability

- `L0` (configs, Benchmarks, frozen `Numerical Protocol`, `G0–G5` reports, `metrics.json`, `research-wiki/`, scripts, LaTeX source): tracked in Git for instant cross-machine resume.
- `L1` (force/displacement `forces.csv` / Parquet): retained permanently, synced on demand via `rsync`/`scp`.
- `L2` (selected phase flowfield snapshots): pulled on demand for mechanism figures.
- `L3`–`L4` (high-frequency flowfields & restart checkpoints): node-local scratch only; never committed to Git.

## 5. Canonical ARIS-CFD Repository Resolution

Never hardcode machine-local paths (`D:\...` or `/home/...`) or assume `cfd/` lives inside the Study directory. Resolve `$ARIS_REPO` first via:
1. Environment variable `ARIS_REPO`
2. Project install manifest `.aris/installed-skills-codex.txt`
3. Global pointer file `$HOME/.aris/repo`

Then invoke deterministic engines via `python "$ARIS_REPO/cfd/..."` with `PYTHONPATH="$ARIS_REPO"`.

## 6. Cross-Family Reviewer Hygiene (ADR-0003)

Resolve reviewer routes via `.aris/reviewer.json` and `reviewer-backends.md`. Note that same-family Codex self-review is strictly `provisional`; cross-family acceptance requires an opposite-family reviewer backend (such as `antigravity`, `agy`/`gemini-review`, or `llm-chat`). Never silently fall back from a configured cross-family reviewer to same-family self-review unless explicitly requested as `provisional`. Never pass `Style Corpus` paths or profiles to any reviewer or auditor.
