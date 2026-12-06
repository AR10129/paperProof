# ADR-0006: JSON Schema files as single source of truth

- Status: proposed · Date: 2026-12-06

## Context
Go, Python, the LLM structured-output call and the React review form all need the same field definitions.

## Options
1. **JSON Schema (draft 2020-12) files in `/schemas`**, Pydantic generated via `datamodel-code-generator`, TS types via `json-schema-to-typescript`, Go validation via jsonschema.
2. Protobuf.
3. Pydantic models as source, exporting JSON Schema.

## Failure modes
1. Code generators lag on advanced keywords (`oneOf`, `$ref` cycles); LLM structured-output modes support only a subset of JSON Schema.
2. Not what LLM APIs accept; JSON mapping quirks; poor fit for open-ended JSONB.
3. Python becomes the owner of a cross-language contract; Go depends on a Python build step.

## Decision
Option 1. Schemas are versioned by filename (`invoice.v1.json`); a schema change is a new version, never an edit in place once used in an eval run.

## Mitigations
Restrict extraction schemas to the subset supported by structured outputs (objects with `additionalProperties: false`, explicit `required`, enums, no recursion); a CI test sends each schema through the generators and a schema linter; codegen output checked in and diffed in CI.

## How we'll know it was wrong
Codegen breakage on >1 schema change per milestone, or the LLM rejecting schemas we need.
