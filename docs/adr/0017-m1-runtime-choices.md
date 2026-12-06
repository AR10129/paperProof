# ADR-0017: M1 runtime choices (local object storage, tracing backend, edge, worker isolation)

- Status: accepted · Date: 2026-12-06 · Amends ADR-0003 (local object storage)

## 1. Local S3 server: SeaweedFS instead of MinIO

**Context.** ADR-0003 planned MinIO for local/self-hosted S3. While building M1, the
`minio/minio` and `minio/mc` repositories on Docker Hub return "object not found":
MinIO no longer publishes community images there.

| Option | Failure modes |
|---|---|
| **SeaweedFS** (`chrislusf/seaweedfs`, Apache-2.0, `weed server -s3`) | S3 coverage is a subset (no object lock/versioning edge cases); single-node mode is not HA |
| Garage (AGPL) | Needs a cluster-layout bootstrap step; AGPL |
| Build MinIO from source / pin an old mirror | Unmaintained supply chain; no security updates |
| Ceph RGW / LocalStack | Heavy for a laptop; LocalStack is not meant for production self-host |

**Decision.** SeaweedFS 4.00 single node with the S3 gateway. The api uses `minio-go`
and the worker uses `boto3`; both speak plain S3, so prod S3 (or any S3-compatible
store) is a config change. Credentials are written to the S3 identity file from env
at container start; no secrets in the repo. The bucket is created by a one-shot
`storage-init` container (reuses the worker image, boto3).

**How we'll know it was wrong.** An S3 call we need fails on SeaweedFS but works on S3
(e.g. presigned URLs in M7), or storage errors show up in the failure-rate dashboard.

## 2. Client libraries

| Concern | Options | Choice |
|---|---|---|
| Go S3 client | **minio-go v7**; aws-sdk-go-v2 | minio-go: small, S3-generic, simple API. Revisit if we need AWS-specific features (KMS headers) |
| Python S3 client | **boto3**; minio-py | boto3: the reference S3 client |
| Python Postgres | **psycopg 3** (ADR-0015) | LISTEN/NOTIFY via `conn.notifies()` |
| ULIDs | **oklog/ulid**, **python-ulid** | as ADR-0012 |

## 3. Trace backend: Jaeger behind the OTel collector

The spec lists the collector, Prometheus and Grafana but no trace store. Options:
**Jaeger all-in-one** (in-memory, OTLP native, Grafana datasource) vs Grafana Tempo
(needs object storage config). Jaeger is enough for dev/demo; services only talk OTLP
to the collector, so swapping the backend touches one exporter block.
Failure mode: in-memory storage loses traces on restart (accepted for dev/demo).

## 4. Edge: Caddy serves the web app and proxies the API

Same origin for SPA and API (no CORS), security headers in one place, automatic TLS
for the demo VM (ADR-0016). The api container is not published on the host.

## 5. Worker isolation in compose

The worker sits only on an `internal: true` Docker network with Postgres, object
storage and the collector: no internet egress. Non-root uid 10001, read-only root FS,
`/tmp` tmpfs, all capabilities dropped, `no-new-privileges`, pids/memory/CPU limits.
M4 adds an egress proxy that allow-lists only the configured LLM endpoint.

## 6. Cross-tenant DB operations via SECURITY DEFINER functions

Claiming jobs, reaping expired leases and API-key lookup must see all tenants. Instead
of granting `BYPASSRLS` to the app roles, the migration exposes three narrow
`SECURITY DEFINER` functions (`claim_job`, `reap_expired_jobs`, `auth_api_key`) with
`search_path` pinned and `EXECUTE` granted only to `pp_app`. Everything else runs with
`app.tenant_id` set per transaction. A test asserts every table has forced RLS.

## 7. Go toolchain

A current OpenTelemetry/x-package release requires Go ≥ 1.26, so `go.mod` says 1.26
and the api image builds with `golang:1.26-alpine`.
