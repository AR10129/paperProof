# ADR-0009: Confidence combination, calibration and review threshold

- Status: proposed · Date: 2026-12-06

## Context
Field confidence must be meaningful ("0.9" ≈ 90% correct) and drive routing with a target of ≥ 98% precision on auto-accepted fields.

## Options
Combiner: 1. **Logistic regression over signals**; 2. gradient-boosted trees; 3. hand-weighted average.
Calibration: A. **Isotonic regression**; B. Platt scaling; C. none.
LLM self-reported confidence: rejected (poorly calibrated, injectable).

## Failure modes
1. Underfits non-linear interactions; needs labeled dev data per doc type.
2. Overfits small dev sets; less interpretable.
3. Not calibrated; weights are guesses.
A. Needs ≥ a few hundred labeled fields per doc type; step-function outputs; overfits small sets.
B. Assumes sigmoid shape; underfits.

## Decision
Logistic combiner (features: evidence OCR confidence min/mean, grounding score, validation pass/fail per rule, self-consistency agreement, status, field prior, page_kind) per doc type, then isotonic calibration on `dev`, falling back to Platt when a doc type has < 300 labeled fields. Threshold chosen from the review-rate vs auto-accepted-error curve on `dev` as the lowest threshold meeting 98% precision with a lower-bound (Wilson 95%) check; per-tenant override allowed.

## Mitigations
Report ECE and reliability diagrams per slice; calibrator artifacts versioned and stored per extraction; re-fit when model/prompt version changes (CI check fails if calibrator version ≠ pipeline version).

## How we'll know it was wrong
ECE > 0.05 on `test`, or auto-accepted precision on `test`/`real_holdout` < 97%.
