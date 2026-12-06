# ADR-0012: IDs, tenancy enforcement, auth (grouped small decisions)

- Status: accepted (M0 review) · Date: 2026-12-06

| Decision | Options | Failure modes | Choice / mitigation |
|---|---|---|---|
| IDs | **prefixed ULID text**; UUIDv7; bigserial | ULID: 26-char text index size; bigserial: enumerable, leaks volume | ULID (`oklog/ulid`, `python-ulid`), prefix per type |
| Tenant isolation | **RLS + `SET LOCAL app.tenant_id` per tx**; app-level filters only | RLS forgotten on a new table; pooled connection leaking setting | CI test asserts every table has RLS enabled + policy; `SET LOCAL` only inside transactions; cross-tenant integration tests |
| API keys | **random 32 bytes, store sha256, show prefix** ; bcrypt | sha256 fine for high-entropy secrets; bcrypt too slow per request | sha256 + constant-time compare |
| Web auth | **local users, argon2id, HttpOnly session cookie, CSRF token**; OIDC now | OIDC adds setup for demo users | Accepted: username/password in v1 with argon2id (m=64 MiB, t=3, p=2); session id = 32 random bytes in a `Secure; HttpOnly; SameSite=Lax` cookie, stored hashed server-side with idle + absolute expiry; CSRF token on state-changing requests; hashed API keys for programmatic access; SSO/OIDC later |
| Reviewer conflicts | **optimistic locking `version`**; pessimistic locks | stale UI → 409 | UI refetches and shows diff on 409 |
