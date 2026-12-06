# ADR-0003: PostgreSQL 16 + pgvector; S3-compatible object storage

- Status: accepted; local object storage amended by ADR-0017 (MinIO images unavailable → SeaweedFS) · Date: 2026-12-06

## Context
We need relational data with JSONB, full-text search, vector search, RLS for tenancy, and blob storage for files, page images and IR.

## Options
DB: 1. **Postgres + pgvector** (FTS via tsvector). 2. Postgres + separate vector DB (Qdrant). 3. Postgres + OpenSearch.
Blobs: A. **S3 API (MinIO local, S3 prod)**. B. Local filesystem. C. Postgres large objects.

## Failure modes
1. HNSW index memory grows with chunk count; vector recall/latency degrade past ~10M vectors per node; RLS adds planner overhead.
2./3. Second store to keep consistent with tenancy and deletion (retention must delete in two places); more ops.
A. MinIO licensing (AGPL) for redistribution; eventual-consistency surprises are gone on S3 but presigned URL leaks are a risk.
B. Does not scale past one host; no presigned URLs.
C. Bloats DB backups.

## Decision
1 + A. One store for relational, FTS and vectors makes tenant isolation, hybrid retrieval and retention a single transaction. MinIO is used unmodified as a separate service (no redistribution of modified code).

## Mitigations
HNSW with `m=16, ef_construction=64`, filter by tenant first; partition `chunks` by tenant hash if needed; presigned URLs short-lived (5 min) and only generated after authz; SSE on buckets.

## How we'll know it was wrong
Q&A retrieval p95 > 500 ms at 1M chunks, or recall@k drops vs exact search by > 3 points.
