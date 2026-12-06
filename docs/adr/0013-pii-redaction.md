# ADR-0013: PII redaction with Presidio

- Status: proposed · Date: 2026-12-06

## Context
Tenants may require PII removal before external LLM calls; public holdout docs need true redaction before demo use.

## Options
1. **Microsoft Presidio** (analyzer + anonymizer, spaCy `en_core_web_lg`). 2. Custom regex + spaCy NER. 3. Cloud DLP.

## Failure modes
1. False positives on vendor names/addresses (breaks extraction); false negatives on unusual formats; spaCy model size.
2. Re-implements Presidio, worse coverage.
3. Sends data out — defeats the purpose.

## Decision
Presidio with stable per-document placeholders; entity types configurable per tenant and per field type (e.g. ORG kept by default). Mapping AES-GCM encrypted with a key from env/KMS. For public demo artifacts, redaction is burned into page images and the text layer removed, verified by an extraction test.

## Mitigations
Eval arm "redaction on" vs "off" reported per field; custom recognizers for invoice/account numbers.

## How we'll know it was wrong
Redaction-on F1 drops > 5 pts on any key field, or recall of PII < 95% on a labeled PII sample.
