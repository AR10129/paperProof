#!/usr/bin/env bash
# End-to-end smoke test against a running stack (`make up` first).
# Checks: seed tenant → upload → worker processes → status visible → dedupe →
# rejections → one trace spanning api and worker in Jaeger.
# Scratch files go to a fresh OS temp dir (a few hundred bytes; left for the OS to clean).
set -euo pipefail

BASE=${PP_BASE_URL:-http://localhost:8000}
JAEGER=${PP_JAEGER_URL:-http://localhost:16686}
COMPOSE=(docker compose -f deploy/docker-compose.yml --env-file .env)
PY=$(command -v python3 || command -v python)
json() { "$PY" -c "import sys,json; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
TMP=$(mktemp -d)

echo "→ readiness"
for _ in $(seq 1 60); do
  curl -fsS "$BASE/readyz" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS "$BASE/readyz" >/dev/null || fail "api not ready"

echo "→ seed tenant"
KEY=$("${COMPOSE[@]}" run --rm -T ppctl create-tenant -name "smoke-$(date +%s)" 2>/dev/null \
  | sed -n 's/^api_key=//p' | tr -d '\r')
[ -n "$KEY" ] || fail "no api key from ppctl"
AUTH=(-H "Authorization: Bearer $KEY")

printf '%%PDF-1.4\n%% smoke %s\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [] /Count 1 >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%%%EOF\n' \
  "$(date +%s%N)" > "$TMP/smoke.pdf"

echo "→ upload"
CODE=$(curl -sS -o "$TMP/up.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/smoke.pdf" "$BASE/v1/documents")
[ "$CODE" = 201 ] || fail "upload status $CODE: $(cat "$TMP/up.json")"
DOC=$(json "d['document']['id']" < "$TMP/up.json")
TRACE=$(json "d['document']['trace_id']" < "$TMP/up.json")
echo "  document=$DOC trace=$TRACE"

echo "→ wait for worker"
STATUS=""
for _ in $(seq 1 60); do
  STATUS=$(curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$DOC" | json "d['document']['status']")
  [ "$STATUS" = preflighted ] && break
  case "$STATUS" in failed*) fail "document failed: $STATUS";; esac
  sleep 1
done
[ "$STATUS" = preflighted ] || fail "status stuck at $STATUS"
JOB=$(curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$DOC" | json "d['jobs'][0]['status']")
[ "$JOB" = succeeded ] || fail "preflight job status $JOB"
echo "  status=$STATUS job=$JOB"

echo "→ duplicate upload"
CODE=$(curl -sS -o "$TMP/dup.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/smoke.pdf" "$BASE/v1/documents")
[ "$CODE" = 200 ] && [ "$(json "d['deduplicated']" < "$TMP/dup.json")" = True ] || fail "dedupe: $CODE $(cat "$TMP/dup.json")"
[ "$(json "d['document']['id']" < "$TMP/dup.json")" = "$DOC" ] || fail "dedupe returned another id"

echo "→ rejections"
printf 'MZ\x90\x00 not a pdf' > "$TMP/evil.pdf"
CODE=$(curl -sS -o /dev/null -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/evil.pdf" "$BASE/v1/documents")
[ "$CODE" = 415 ] || fail "disguised file got $CODE"
CODE=$(curl -sS -o /dev/null -w '%{http_code}' -H "Authorization: Bearer pp_nope" "$BASE/v1/documents")
[ "$CODE" = 401 ] || fail "bad key got $CODE"

echo "→ trace spans api + worker"
SERVICES=""
for _ in $(seq 1 30); do
  SERVICES=$(curl -fsS "$JAEGER/api/traces/$TRACE" 2>/dev/null \
    | json "','.join(sorted({p['serviceName'] for t in d['data'] for p in t['processes'].values()}))" 2>/dev/null || true)
  [ "$SERVICES" = "api,worker" ] && break
  sleep 2
done
[ "$SERVICES" = "api,worker" ] || fail "trace $TRACE services=[$SERVICES], want api,worker"

echo "PASS: upload → queue → worker → status, dedupe, rejections, cross-service trace"
