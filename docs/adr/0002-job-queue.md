# ADR-0002: Postgres table queue with SKIP LOCKED

- Status: proposed · Date: 2026-12-06

## Context
Stages run as jobs produced by Go and consumed by Python, must survive crashes, and must be transactional with result writes.

## Options
1. **Postgres `jobs` table**, `SELECT … FOR UPDATE SKIP LOCKED`, lease + reaper.
2. Redis Streams.
3. NATS JetStream.
4. River (Go-only Postgres queue).

## Failure modes
1. Table bloat / vacuum pressure at high churn; polling latency; throughput ceiling (~thousands jobs/s) — far above our need.
2. Extra infra; job state and result writes not in one transaction → dual-write bugs; persistence config mistakes lose jobs.
3. Same dual-write issue; more ops.
4. No Python client; locks us into Go consumers.

## Decision
Option 1. Enqueue-next and result-upsert happen in the same transaction, which makes stages exactly-once in effect. Workload is ~1–100 jobs/s.

## Mitigations
Partial index on queued jobs; `LISTEN/NOTIFY` wake-ups to cut polling latency (poll every 2 s as fallback); lease with heartbeat + reaper for crashed workers; `idempotency_key` unique constraint; completed jobs archived/partitioned monthly; autovacuum tuned on `jobs`.

## How we'll know it was wrong
p95 claim latency > 1 s, or `jobs` bloat causing vacuum stalls, at target load (M10 load test).
