#!/usr/bin/env bash
# End-to-end smoke test against a running stack (`make up` first).
# Checks: seed tenant and user → upload → worker processes → scored and routed → dedupe → review in a
# browser session until the document is final → webhook sender → rejections → one trace spanning api
# and worker in Jaeger.
# Scratch files go to a fresh OS temp dir (a few hundred bytes; left for the OS to clean).
set -euo pipefail

BASE=${PP_BASE_URL:-http://localhost:8000}
JAEGER=${PP_JAEGER_URL:-http://localhost:16686}
PROMETHEUS=${PP_PROMETHEUS_URL:-http://localhost:9090}
COMPOSE=(docker compose -f deploy/docker-compose.yml --env-file .env)
PY=$(command -v python3 || command -v python)
json() { "$PY" -c "import sys,json; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
TMP=$(mktemp -d)
wait_result() {
  STATUS=""
  for _ in $(seq 1 120); do
    STATUS=$(curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$1" | json "d['document']['status']")
    case "$STATUS" in needs_review|finalized) return;; esac
    case "$STATUS" in failed*) fail "document failed: $STATUS: $(curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$1")";; esac
    sleep 1
  done
  fail "status stuck at $STATUS"
}

echo "→ readiness"
for _ in $(seq 1 60); do
  curl -fsS "$BASE/readyz" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS "$BASE/readyz" >/dev/null || fail "api not ready"

echo "→ seed tenant"
# Retried: right after `compose up` the one-off ppctl container can fail transiently.
# `|| true` keeps set -e/pipefail from exiting silently before fail() reports why.
KEY=""
for _ in 1 2 3; do
  "${COMPOSE[@]}" run --rm -T ppctl create-tenant -name "smoke-$(date +%s%N)" 2>"$TMP/ppctl.err" \
    | tr -d '\r' > "$TMP/tenant" || true
  KEY=$(sed -n 's/^api_key=//p' "$TMP/tenant")
  [ -n "$KEY" ] && break
  sleep 3
done
[ -n "$KEY" ] || fail "no api key from ppctl: $(tail -5 "$TMP/ppctl.err")"
AUTH=(-H "Authorization: Bearer $KEY")
TENANT=$(sed -n 's/^tenant_id=//p' "$TMP/tenant")
EMAIL="smoke-$(date +%s%N)@example.com"
PASSWORD=$("${COMPOSE[@]}" run --rm -T ppctl create-user -tenant "$TENANT" -email "$EMAIL" -role admin 2>"$TMP/ppctl.err" \
  | sed -n 's/^password=//p' | tr -d '\r')
[ -n "$PASSWORD" ] || fail "no user from ppctl: $(tail -5 "$TMP/ppctl.err")"

# Real PDFs with a text layer (unique per run so dedupe is tested from scratch): an invoice, and an
# agreement followed by its amendment.
"$PY" - "$TMP" "$(date +%s%N)" <<'PYEOF'
import sys
folder, tag = sys.argv[1], sys.argv[2]
NL = bytes([10])


def pdf(path, pages):
    """pages: lists of lines; "" leaves a gap, as between paragraphs."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, lines in enumerate(pages):
        text = "BT /F1 12 Tf 72 720 Td " + " ".join(f"({t}) Tj 0 -16 Td" for t in lines) + " ET"
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objs.append(b"<< /Length %d >>" % len(text) + NL + b"stream" + NL + text.encode() + NL + b"endstream")
    out, offsets = bytearray(b"%PDF-1.4" + NL), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj" % i + NL + o + NL + b"endobj" + NL
    xref = len(out)
    out += b"xref" + NL + b"0 %d" % (len(objs) + 1) + NL + b"0000000000 65535 f " + NL
    out += b"".join(b"%010d 00000 n " % off + NL for off in offsets)
    out += b"trailer" + NL + b"<< /Size %d /Root 1 0 R >>" % (len(objs) + 1) + NL
    out += b"startxref" + NL + b"%d" % xref + NL + b"%%EOF" + NL
    open(f"{folder}/{path}", "wb").write(bytes(out))


pdf("smoke.pdf", [[
    "INVOICE", "", "Smoke Test Widgets Ltd", "", f"Invoice No: INV-{tag[-8:]}", "",
    "Invoice date: 2026-05-13", "", "Total due: 125.00",
]])
pdf("contract.pdf", [[
    "MASTER SERVICES AGREEMENT", "",
    "This Agreement is entered into as of March 4, 2019 between Northwind Inc., a Delaware",
    f"corporation, and Contoso {tag[-6:]} LLC, a Texas limited liability company. Each party shall keep",
    "the confidential information of the other party confidential.", "",
    "1. Liability. In no event shall either party's aggregate liability arising out of this",
    "Agreement exceed the total amount of fees paid in the twelve months before the claim.", "",
    "2. Governing Law. This Agreement shall be governed by the laws of the State of Delaware.", "",
    "In witness whereof the parties have executed this Agreement.",
], [
    "AMENDMENT NO. 1 TO MASTER SERVICES AGREEMENT", "",
    "This Amendment is made as of June 1, 2020 and amends the Master Services Agreement between",
    "the parties, which shall otherwise remain in full force and effect in accordance with its terms.", "",
    "1. Section 2 of the Agreement is amended and restated as follows: This Agreement shall be",
    "governed by the laws of the State of New York.", "",
    "In witness whereof the parties have executed this Amendment.",
]])
PYEOF

echo "→ upload"
CODE=$(curl -sS -o "$TMP/up.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/smoke.pdf" "$BASE/v1/documents")
[ "$CODE" = 201 ] || fail "upload status $CODE: $(cat "$TMP/up.json")"
DOC=$(json "d['document']['id']" < "$TMP/up.json")
TRACE=$(json "d['document']['trace_id']" < "$TMP/up.json")
echo "  document=$DOC trace=$TRACE"

echo "→ wait for the pipeline"
wait_result "$DOC"
curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$DOC" > "$TMP/doc.json"
JOBS=$(json "' '.join(j['type'] + ':' + j['status'] for j in d['jobs'])" < "$TMP/doc.json")
[ "$JOBS" = "preflight:succeeded parse:succeeded classify:succeeded extract:succeeded validate:succeeded score:succeeded" ] || fail "jobs: $JOBS"
[ "$(json "d['pages'][0]['page_kind']" < "$TMP/doc.json")" = native_text ] || fail "page kind: $(cat "$TMP/doc.json")"
echo "  status=$STATUS jobs=[$JOBS]"

echo "→ IR"
CODE=$(curl -sS -o "$TMP/ir.json" -w '%{http_code}' "${AUTH[@]}" "$BASE/v1/documents/$DOC/ir")
[ "$CODE" = 200 ] || fail "IR status $CODE"
[ "$(json "d['ir_version']" < "$TMP/ir.json")" = 1.0 ] || fail "IR version"
json "' '.join(b['text'] for b in d['blocks'])" < "$TMP/ir.json" | grep -q "Total due: 125.00" || fail "IR text missing"
echo "  parser=$(json "d['parser']['name']" < "$TMP/ir.json") blocks=$(json "len(d['blocks'])" < "$TMP/ir.json")"

echo "→ result"
CODE=$(curl -sS -o "$TMP/res.json" -w '%{http_code}' "${AUTH[@]}" "$BASE/v1/documents/$DOC/result")
[ "$CODE" = 200 ] || fail "result status $CODE"
[ "$(json "d['documents'][0]['doc_type']" < "$TMP/res.json")" = invoice ] || fail "type: $(cat "$TMP/res.json")"
[ "$(json "d['documents'][0]['fields']['total_amount']['value']['amount']" < "$TMP/res.json")" = 125.00 ] \
  || [ "$(json "d['documents'][0]['fields']['amount_due']['value']['amount']" < "$TMP/res.json")" = 125.00 ] \
  || fail "amount: $(cat "$TMP/res.json")"
echo "  type=invoice flags=$(json "','.join(f['code'] for f in d['documents'][0]['flags'])" < "$TMP/res.json")"

echo "→ CSV"
curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$DOC/result?format=csv" > "$TMP/res.csv"
grep -q ",invoice,1 to 1,invoice_number,,INV-" "$TMP/res.csv" || fail "csv: $(cat "$TMP/res.csv")"

echo "→ duplicate upload"
CODE=$(curl -sS -o "$TMP/dup.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/smoke.pdf" "$BASE/v1/documents")
[ "$CODE" = 200 ] && [ "$(json "d['deduplicated']" < "$TMP/dup.json")" = True ] || fail "dedupe: $CODE $(cat "$TMP/dup.json")"
[ "$(json "d['document']['id']" < "$TMP/dup.json")" = "$DOC" ] || fail "dedupe returned another id"

echo "→ contract with an amendment"
CODE=$(curl -sS -o "$TMP/up2.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/contract.pdf" "$BASE/v1/documents")
[ "$CODE" = 201 ] || fail "contract upload status $CODE: $(cat "$TMP/up2.json")"
CONTRACT=$(json "d['document']['id']" < "$TMP/up2.json")
wait_result "$CONTRACT"
curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$CONTRACT/result" > "$TMP/res2.json"
[ "$(json "' '.join(p['kind'] for p in d['documents'][0]['structure'])" < "$TMP/res2.json")" = "agreement amendment" ] \
  || fail "parts: $(cat "$TMP/res2.json")"
LAW="d['documents'][0]['fields']['governing_law']"
[ "$(json "$LAW['value'] + ' replaces ' + $LAW['origin']['replaces']['value']" < "$TMP/res2.json")" = "New York replaces Delaware" ] \
  || fail "governing law: $(cat "$TMP/res2.json")"
echo "  governing law: New York (amendment) replaces Delaware, flags=$(json "','.join(f['code'] for f in d['documents'][0]['flags'])" < "$TMP/res2.json")"

echo "→ questions"
# ask QUESTION DOCUMENT → $TMP/answer.json. The index is built beside the pipeline, so it may be a moment late.
ask() {
  for _ in $(seq 1 60); do
    CODE=$(curl -sS -o "$TMP/answer.json" -w '%{http_code}' "${AUTH[@]}" -H 'Content-Type: application/json' \
      -d "{\"question\":\"$1\",\"document_ids\":[\"$2\"]}" "$BASE/v1/questions")
    [ "$CODE" = 409 ] || break
    sleep 2
  done
  for _ in $(seq 1 60); do # 202: the worker is still loading its models
    [ "$(json "d.get('status')" < "$TMP/answer.json")" = pending ] || break
    sleep 2
    curl -fsS "${AUTH[@]}" "$BASE/v1/questions/$(json "d['id']" < "$TMP/answer.json")" -o "$TMP/answer.json.new"
    mv "$TMP/answer.json.new" "$TMP/answer.json"
  done
}
ask "What is the governing law?" "$CONTRACT"
[ "$(json "d['status'] + ' ' + d['answer'] + ' p' + str(d['citations'][0]['places'][0]['page'])" < "$TMP/answer.json")" = "answered New York p2" ] \
  || fail "answer: $(cat "$TMP/answer.json")"
ask "Who won the football world cup?" "$CONTRACT"
[ "$(json "d['status'] + str(len(d['citations']))" < "$TMP/answer.json")" = not_found0 ] || fail "refusal: $(cat "$TMP/answer.json")"
echo "  governing law: New York, page 2; a question without an answer is refused"

echo "→ sign in, review, finish"
# The cookie is taken from the header: curl does not send a Secure cookie back over http.
printf '{"email":"%s","password":"%s"}' "$EMAIL" "$PASSWORD" \
  | curl -fsS -D "$TMP/login.headers" -o /dev/null -H 'Content-Type: application/json' --data-binary @- "$BASE/v1/session" \
  || fail "login"
COOKIE=$(sed -n 's/^[Ss]et-[Cc]ookie: \([^;]*\);.*/\1/p' "$TMP/login.headers" | tr -d '\r')
SESSION=(-H "Cookie: $COOKIE" -H 'Content-Type: application/json')
# .invalid never resolves (RFC 2606): enough to see that the sender runs and records the failure.
HOOK=$(curl -fsS "${SESSION[@]}" -d '{"url":"https://smoke.invalid/hook"}' "$BASE/v1/webhooks" | json "d['id']")
[ "$(curl -fsS "${SESSION[@]}" "$BASE/v1/review/queue" | json "d['total'] >= 1")" = True ] || fail "review queue is empty"
CODE=$(curl -sS -o "$TMP/page.png" -w '%{http_code} %{content_type}' "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT/pages/1.png")
[ "$CODE" = "200 image/png" ] || fail "page image: $CODE"
# Correct the governing law, accept the rest, sign off.
curl -fsS "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT/result" | "$PY" -c "
import json, sys
d = json.load(sys.stdin)['documents'][0]
for name, f in d['fields'].items():
    if f['route'] != 'needs_review':
        continue
    if name == 'governing_law':
        body = {'action': 'edit', 'value': 'State of New York'}
    elif f['value'] is None:
        body = {'action': 'not_present'}
    else:
        body = {'action': 'accept'}
    print(f['id'], json.dumps({**body, 'version': f['version']}, separators=(',', ':')))
" | tr -d '\r' > "$TMP/decisions"
while read -r ID BODY; do
  curl -sS -o "$TMP/review.json" -w '%{http_code}' "${SESSION[@]}" -d "$BODY" "$BASE/v1/extractions/$ID/review" > "$TMP/code" < /dev/null
  [ "$(cat "$TMP/code")" = 200 ] || fail "review $ID $BODY: $(cat "$TMP/review.json")"
done < "$TMP/decisions"
curl -fsS "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT/result" > "$TMP/res3.json"
if [ "$(json "d['status']" < "$TMP/res3.json")" = needs_review ]; then
  SUB=$(json "d['documents'][0]['id']" < "$TMP/res3.json")
  curl -fsS -o /dev/null "${SESSION[@]}" -d "{\"version\":$(json "d['documents'][0]['version']" < "$TMP/res3.json")}" \
    "$BASE/v1/sub-documents/$SUB/sign-off" || fail "sign-off"
  curl -fsS "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT/result" > "$TMP/res3.json"
fi
[ "$(json "d['status']" < "$TMP/res3.json")" = finalized ] || fail "after the review: $(cat "$TMP/res3.json")"
[ "$(json "$LAW['review']['state'] + ': ' + $LAW['review']['original'] + ' -> ' + $LAW['value']" < "$TMP/res3.json")" \
  = "corrected: New York -> State of New York" ] || fail "correction: $(cat "$TMP/res3.json")"
echo "  $(wc -l < "$TMP/decisions" | tr -d ' ') decisions, document finalized"

echo "→ webhook sender"
ATTEMPTS=0
for _ in $(seq 1 30); do
  ATTEMPTS=$(curl -fsS "${SESSION[@]}" "$BASE/v1/webhooks/$HOOK/deliveries" | json "max([x['attempts'] for x in d['deliveries'] if x['last_error']] or [0])")
  [ "$ATTEMPTS" -ge 1 ] && break
  sleep 1
done
[ "$ATTEMPTS" -ge 1 ] || fail "no webhook attempt was recorded"

echo "→ delete a document"
CODE=$(curl -sS -o /dev/null -w '%{http_code}' -X DELETE "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT")
[ "$CODE" = 202 ] || fail "delete got $CODE"
CODE=$(curl -sS -o /dev/null -w '%{http_code}' "${SESSION[@]}" "$BASE/v1/documents/$CONTRACT/result")
[ "$CODE" = 404 ] || fail "a deleted document still answers: $CODE"
sql() { "${COMPOSE[@]}" exec -T postgres psql -U postgres -d paperproof -tAc "$1" < /dev/null | tr -d '\r'; }
PURGED=""
for _ in $(seq 1 60); do
  PURGED=$(sql "SELECT status || ' ' || (output->>'files') FROM jobs WHERE type = 'retention' AND input->>'document_id' = '$CONTRACT'")
  case "$PURGED" in succeeded*) break;; dead*) fail "deletion failed";; esac
  sleep 1
done
case "$PURGED" in "succeeded "[1-9]*) ;; *) fail "files were not deleted: $PURGED";; esac
LEFT=$(sql "SELECT (SELECT count(*) FROM chunks WHERE document_id = '$CONTRACT') + (SELECT count(*) FROM sub_documents WHERE document_id = '$CONTRACT')")
[ "$LEFT" = 0 ] || fail "$LEFT rows of the deleted document are left"
# In the worker: what the storage lists, and whether it can be read without a key.
"${COMPOSE[@]}" exec -T worker python - "$TENANT" "$CONTRACT" "$DOC" <<'PYEOF' || fail "storage"
import socket, sys
from paperproof_worker.blob import BlobStore
from paperproof_worker.config import Config

c = Config.from_env()
store = BlobStore(c.s3_endpoint, c.s3_access_key, c.s3_secret_key, c.s3_bucket)
tenant, deleted, other = sys.argv[1:]
assert store.list(f"tenant/{tenant}/documents/{deleted}/") == [], "files of the deleted document are left"
assert store.list(f"tenant/{tenant}/documents/{other}/"), "the other document lost its files"
for port in (8888, 9333, 8080, 18888):
    try:
        socket.create_connection(("s3", port), 2).close()
    except OSError:
        continue
    raise SystemExit(f"storage answers without a key on port {port}")
PYEOF
echo "  ${PURGED#succeeded } files and all text removed; the other document is untouched"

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

echo "→ metrics of the worker and the api"
for Q in 'sum(pp_jobs_total{type="score",outcome="succeeded"})' 'sum(pp_job_duration_seconds_count{type="parse"})' \
  'sum(pp_pages_total{kind="native"})' 'sum(pp_document_duration_seconds_count)' \
  'sum(pp_fields_total{doc_type="invoice"})' 'max(pp_stats_up)'; do
  N=0
  for _ in $(seq 1 30); do # sent every 15 s, read every 15 s
    N=$(curl -fsS -G --data-urlencode "query=$Q" "$PROMETHEUS/api/v1/query" | json "int(float((d['data']['result'] or [{'value': [0, 0]}])[0]['value'][1]))")
    [ "$N" -ge 1 ] && break
    sleep 2
  done
  [ "$N" -ge 1 ] || fail "nothing in Prometheus for $Q"
done

echo "PASS: upload → preflight → parse → classify → extract → validate → score → review → final, IR, result, amendment, questions, pages, dedupe, deletion, webhook, rejections, cross-service trace, metrics"
