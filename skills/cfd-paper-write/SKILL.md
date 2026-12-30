---
name: cfd-paper-write
description: "W3 Fluid-mechanics journal manuscript pipeline: aligns structure & figures with a 15-16 exemplar Style Corpus, targets PoF (AIP revtex4-2) or Elsevier (elsarticle) LaTeX source, and runs full numeric, citation, and integrity audits."
argument-hint: "[NARRATIVE_REPORT.md] [--venue pof|elsevier] [--style-corpus <dir>]"
allowed-tools: Bash(*), Read, Write, Edit, Glob, Grep, Skill
---

# CFD Fluid-Mechanics Manuscript Pipeline (W3)

Read `../shared-references/cfd-vv-contract.md` and `../shared-references/reviewer-independence.md` before starting.

Arguments: **$ARGUMENTS**

## Stage 0: Resolve `$ARIS_REPO` & Optional Multi-Exemplar `Style Corpus`

Resolve `$ARIS_REPO` via env, `.aris/installed-skills.txt`, or `$HOME/.aris/repo`.

If `--style-corpus <dir>` is supplied (e.g., the advisor's 15–16 curated fluid-mechanics exemplar PDFs):
```bash
STYLE_CACHE=$(python "$ARIS_REPO/tools/extract_paper_style.py" --corpus "<dir>")
```
- Read `$STYLE_CACHE/style_profile.md` for **structural and figure-density guidance ONLY**.
- **HARD ISOLATION RULE**: NEVER copy prose, claims, or results from the `Style Corpus`, and **NEVER pass `$STYLE_CACHE` or exemplar paths to any reviewer or auditor skill**.

## Stage 1: Outline & Figures

1. Invoke `/paper-plan` anchored on `NARRATIVE_REPORT.md`, enforcing deep fluid-mechanics structure (Problem & Dimensionless Formulation → G0–G5 Verification & Benchmark Validation → Baseline Dynamics → Parametric Physical Mechanisms → Generalization & 2D Applicability Limits → Conclusions).
2. Invoke `/paper-figure` with `MPLBACKEND=Agg` to produce reproducible vector figures (`.pdf`/`.svg` + preview `.png`) directly from validated `L0`/`L1`/`L2` data; never fabricate or smooth missing points.

## Stage 2: Fluid Journal LaTeX Source Generation

Initialize `paper/` from the selected locked journal template under `$ARIS_REPO/cfd/templates/latex/`:
- `pof` → `$ARIS_REPO/cfd/templates/latex/pof_aip/main.tex` (AIP *Physics of Fluids*, `revtex4-2`)
- `elsevier` → `$ARIS_REPO/cfd/templates/latex/elsevier_jfs/main.tex` (Elsevier *JFS* / *Ocean Engineering*, `elsarticle`)

Draft section-by-section LaTeX source (`paper/main.tex` + `paper/references.bib`), explicitly documenting:
- Characteristic diameter $D$ definition, WaterLily version, `Compute Backend`, floating-point precision, blockage ratio, and `protocol_sha256`.
- Exact 2D applicability ceiling (never claim 3D accuracy past $Re_c \approx 188.5$ for a fixed circular cylinder).
- If local `pdflatex`/`latexmk` is absent (common on portable/headless setups), leave clean Overleaf-ready `paper/main.tex` + vector figures + `references.bib` without failing on missing TeX binaries.

## Stage 3: Mandatory Pre-Submission Audits (No Style Corpus Exposed)

Run all four upstream assurance audits strictly against raw artifacts + `paper/`:
1. `/paper-claim-audit` — trace every reported number to `metrics.json` / `vv_report.json` / `forces.csv`.
2. `/citation-audit` — check citation context and existence.
3. `/citation-crosscheck` — double-blind `.bib` vs publisher/web metadata verification.
4. `/integrity-forensics` — pre-submission integrity ledger scan.
