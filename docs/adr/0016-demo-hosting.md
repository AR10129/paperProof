# ADR-0016: Demo hosting — single VM with Docker Compose

- Status: accepted (M0 review) · Date: 2026-12-06

## Context
M10 needs a public demo on public/synthetic data only. Load is light (a handful of concurrent users); the same compose file must also be the self-host story.

## Options
1. **Single VM (Hetzner / DigitalOcean / one AWS EC2 instance) running the same `docker compose` stack**, Caddy for TLS.
2. Managed container platform (Fly.io, ECS/Fargate, Cloud Run) + managed Postgres + S3.
3. Kubernetes (k3s/EKS) with Helm.

## Failure modes
1. Single point of failure; manual OS patching; disk fills (page images, Postgres); no autoscaling; backups are on us.
2. Diverges from the self-host compose path; per-service cost; worker sandboxing options differ per platform; pgvector availability varies.
3. Heavy ops burden for a demo; Helm charts to maintain before they are needed.

## Decision
Option 1. Size: 4 vCPU / 16 GB RAM / 160 GB disk (CPU OCR + local reranker/embeddings). Same `deploy/docker-compose.yml` as local, plus a `deploy/docker-compose.prod.yml` override (Caddy with automatic TLS, no exposed DB/MinIO ports, resource limits, restart policies).

## Mitigations
Nightly `pg_dump` + MinIO bucket mirror to off-box object storage; unattended security upgrades; disk usage alert in Grafana; firewall allows only 80/443 (+ SSH by key from allow-listed IPs); retention job keeps demo data bounded; demo tenant has strict upload limits and per-key rate limits.

## How we'll know it was wrong
Sustained CPU > 80% or queue latency p95 > 5 min during demos, or > 1 outage/month from host issues.
