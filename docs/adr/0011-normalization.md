# ADR-0011: Normalization of amounts, dates, currencies

- Status: proposed · Date: 2026-12-06

## Context
Validation and evals require canonical values; ambiguity must surface as `ambiguous`, never be guessed.

## Options
Dates: 1. **dateparser with explicit settings + our locale resolver**; 2. dateutil; 3. LLM-normalized.
Amounts: A. **`decimal.Decimal` + Babel number parsing**; B. float.
Currency: **ISO 4217 table (Babel)** + context resolver.

## Failure modes
1. dateparser silently picks an order for `03/04/2025`. 2. Same, plus fewer locale controls. 3. Non-deterministic, injectable.
A. Babel locale mismatches (`1.234,56` vs `1,234.56`). B. Rounding errors — unacceptable.

## Decision
Deterministic Python normalizers. Numeric dates where both day/month ≤ 12 are `ambiguous` unless a locale signal resolves them (vendor country, other unambiguous dates in the same document, currency, tenant hint). `$` resolves via country/address/explicit code, else `ambiguous`. Amount separators inferred per document from the majority pattern. Arithmetic tolerance: `max(0.01 × line_count, 0.5% of total)` capped at 1.00 currency unit.

## Mitigations
Property-based tests (Hypothesis) for parsers; table-driven tests for every locale pattern seen in datasets.

## How we'll know it was wrong
Normalization is the top root-cause category in any milestone error analysis.
