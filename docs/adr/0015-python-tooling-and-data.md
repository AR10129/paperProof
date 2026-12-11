# ADR-0015: Python tooling, synthetic data, observability, CI (grouped)

- Status: proposed · Date: 2026-12-06

| Concern | Options | Failure modes | Choice |
|---|---|---|---|
| Env/deps | **uv**; poetry; pip-tools | uv young but stable; lockfile churn | uv, `uv.lock` committed |
| Lint/format/types | **ruff + mypy (strict on pure logic modules)**; flake8+black | mypy friction with ML libs | ruff + mypy, ML modules relaxed |
| Tests | **pytest + hypothesis**; unittest | — | pytest |
| DB access | **psycopg 3**; SQLAlchemy | ORM hides SKIP LOCKED/RLS details | psycopg 3, plain SQL |
| Synthetic docs | **Faker + Jinja2 → WeasyPrint**; Playwright PDF | WeasyPrint CSS gaps; Playwright heavy | WeasyPrint default, Playwright for layouts needing JS/CSS grid quirks |
| Scan degradation | **Augraphy**; custom OpenCV | Augraphy slow per page | ~~Augraphy~~ → custom OpenCV with stored params (superseded by ADR-0020) |
| Near-dup detection | **datasketch MinHash**; simhash | threshold tuning | MinHash, Jaccard 0.8 |
| Observability | **OTel + Prometheus + Grafana**; vendor APM | cardinality blow-up from labels | OTel; labels limited to stage/model/status |
| CI | **GitHub Actions**: lint, unit, integration (compose services), eval subset on PR, full eval nightly | LLM cost on every PR; flaky network | PR eval uses ~50 docs with response cache keyed by request hash; cost cap per run |

## How we'll know it was wrong
CI eval cost > $5/PR or PR pipeline > 20 min.
