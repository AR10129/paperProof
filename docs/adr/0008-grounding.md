# ADR-0008: Evidence grounding with rapidfuzz

- Status: proposed · Date: 2026-12-06

## Context
Every extracted value must be backed by a quote that actually exists in the referenced IR block; OCR noise means exact matching is too strict.

## Options
1. **rapidfuzz `partial_ratio`** of normalized quote vs block text, plus a check that the normalized value appears in the quote.
2. Exact substring after normalization.
3. Embedding similarity.

## Failure modes
1. Short quotes (e.g. "12") match almost anything → false grounding; thresholds need tuning per field.
2. Fails on OCR errors (`0`/`O`, `1`/`l`), whitespace and hyphenation.
3. Semantically similar but different numbers score high — unacceptable for amounts.

## Decision
Option 1. Normalization: Unicode NFKC, casefold, collapse whitespace, de-hyphenate line breaks, common OCR confusions map for digits. Initial thresholds: `partial_ratio ≥ 90` for quotes ≥ 12 chars; quotes < 12 chars require exact normalized match within the block. Value-in-quote check uses the normalizer for the field type (amount parsing, date parsing).

## Mitigations
Grounding score is a confidence feature, not just a gate; thresholds re-fit on `dev` in M5 and recorded here; evidence block id must exist (else grounding = 0); tests with OCR-noised fixtures.

## How we'll know it was wrong
Error analysis shows > 5% of auto-accepted errors had "grounded" evidence, or > 10% of correct fields fail grounding.
