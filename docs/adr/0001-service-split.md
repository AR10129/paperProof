# ADR-0001: Go API + Python worker + React UI

- Status: proposed · Date: 2026-12-06

## Context
We need an edge service (auth, upload, results, webhooks) and a document-processing service (parsing, OCR, ML, LLM calls). Document/ML libraries are Python-first; the owner's primary backend language is Go.

## Options
1. **Go api + Python worker** sharing Postgres + object storage.
2. Python only (FastAPI api + worker).
3. Go only, shelling out to Python tools.

## Failure modes
1. Two languages → duplicated contracts (schemas, enums) can drift; two toolchains in CI.
2. Python api inherits the GIL/async complexity; hostile-file parsing libs and the public edge share a runtime and a blast radius.
3. Shelling out from Go loses typed IR handling and makes ML code awkward; effectively a worse version of 1.

## Decision
Option 1. The api never parses documents; the worker never accepts inbound traffic. Isolation of hostile parsing in one sandboxed container is a security win, not just a preference.

## Mitigations
JSON Schemas in `/schemas` are the single source of truth (ADR-0006); CI validates Go and Python fixtures against the same schemas; enum values are generated from schemas for both languages.

## How we'll know it was wrong
Frequent cross-language contract bugs (>2 per milestone), or Go api work that keeps needing Python libraries.
