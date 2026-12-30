---
name: cfd-lit-review
description: "Fluid-mechanics and CFD literature review with knowledge-base-first retrieval (local PDFs -> optional Zotero -> OpenAlex -> Semantic Scholar -> CrossRef -> web) and graceful degradation on headless remote machines."
argument-hint: "[fluid-mechanics-topic] [--sources local,zotero,openalex,s2,web]"
allowed-tools: Bash(*), Read, Write, Glob, Grep, WebSearch, WebFetch, Skill
---

# CFD Literature Review (Fluid-Mechanics Journal Priority)

Read `../shared-references/cfd-vv-contract.md` before starting.

Topic: **$ARGUMENTS**

## Why This Skill Exists

Core fluid-mechanics venues (*Journal of Fluid Mechanics*, *Physics of Fluids*, *Journal of Fluids and Structures*, *Journal of Computational Physics*, *Ocean Engineering*) are largely absent from arXiv. Relying on arXiv causes severe literature blind spots.

## Retrieval Priority & Graceful Degradation

Search sources in strict order unless overridden via `--sources`:
1. **Study-local library**: `papers/`, `literature/`, and `references.bib` inside the active Study directory.
2. **Optional local Zotero**: if Zotero MCP or a configured local Zotero library is accessible on the current machine, query it read-only. **On headless remote machines without Zotero, log a one-line notice and continue cleanly without failing.**
3. **OpenAlex**: invoke `/openalex` to retrieve journal DOI metadata, citation graphs, and venue coverage across AIP, CUP, and Elsevier.
4. **Semantic Scholar**: invoke `/semantic-scholar` for citation counts and related-work expansion.
5. **CrossRef / Publisher metadata & Web**: verify exact DOI, year, volume, page numbers, and journal title before citing.

## Mandatory Fluid-Mechanics Benchmark Extraction Table

For every numerical or experimental paper relevant to `Benchmark` calibration, extract and verify from primary text (never guess missing fields):
- Geometry & degrees of freedom (fixed cylinder, 1-DOF VIV, tandem cylinders, square/triangle)
- Dimensionless definitions (explicitly check whether $Re$ uses diameter $D$ or radius $R$)
- Domain extent & blockage ratio $\beta = D/H$
- Boundary conditions (inlet, outlet, lateral slip/periodic)
- Reported $\bar{C}_D$, $C'_{L,\text{rms}}$, $St$, $|\bar{C}_L|$, and statistical window length
- Numerical vs experimental provenance, plus 2D vs 3D regime validity

## Research Wiki Sync

If `research-wiki/` exists in the Study workspace:
- Ingest verified papers via `/research-wiki` and fill scaffolded notes via `/wiki-enrich`.
- Mark verified Benchmark papers explicitly with `role: benchmark` in their frontmatter notes.

## Outputs

Write `literature/CFD_LIT_REVIEW.md` and verified `literature/candidates.bib`, distinguishing verified primary sources from unverified metadata gaps.
