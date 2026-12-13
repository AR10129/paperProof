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
wait_validated() {
  STATUS=""
  for _ in $(seq 1 120); do
    STATUS=$(curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$1" | json "d['document']['status']")
    [ "$STATUS" = validated ] && return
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
  KEY=$("${COMPOSE[@]}" run --rm -T ppctl create-tenant -name "smoke-$(date +%s%N)" 2>"$TMP/ppctl.err" \
    | sed -n 's/^api_key=//p' | tr -d '\r' || true)
  [ -n "$KEY" ] && break
  sleep 3
done
[ -n "$KEY" ] || fail "no api key from ppctl: $(tail -5 "$TMP/ppctl.err")"
AUTH=(-H "Authorization: Bearer $KEY")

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
wait_validated "$DOC"
curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$DOC" > "$TMP/doc.json"
JOBS=$(json "' '.join(j['type'] + ':' + j['status'] for j in d['jobs'])" < "$TMP/doc.json")
[ "$JOBS" = "preflight:succeeded parse:succeeded classify:succeeded extract:succeeded validate:succeeded" ] || fail "jobs: $JOBS"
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

echo "→ duplicate upload"
CODE=$(curl -sS -o "$TMP/dup.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/smoke.pdf" "$BASE/v1/documents")
[ "$CODE" = 200 ] && [ "$(json "d['deduplicated']" < "$TMP/dup.json")" = True ] || fail "dedupe: $CODE $(cat "$TMP/dup.json")"
[ "$(json "d['document']['id']" < "$TMP/dup.json")" = "$DOC" ] || fail "dedupe returned another id"

echo "→ contract with an amendment"
CODE=$(curl -sS -o "$TMP/up2.json" -w '%{http_code}' "${AUTH[@]}" -F "file=@$TMP/contract.pdf" "$BASE/v1/documents")
[ "$CODE" = 201 ] || fail "contract upload status $CODE: $(cat "$TMP/up2.json")"
CONTRACT=$(json "d['document']['id']" < "$TMP/up2.json")
wait_validated "$CONTRACT"
curl -fsS "${AUTH[@]}" "$BASE/v1/documents/$CONTRACT/result" > "$TMP/res2.json"
[ "$(json "' '.join(p['kind'] for p in d['documents'][0]['structure'])" < "$TMP/res2.json")" = "agreement amendment" ] \
  || fail "parts: $(cat "$TMP/res2.json")"
LAW="d['documents'][0]['fields']['governing_law']"
[ "$(json "$LAW['value'] + ' replaces ' + $LAW['origin']['replaces']['value']" < "$TMP/res2.json")" = "New York replaces Delaware" ] \
  || fail "governing law: $(cat "$TMP/res2.json")"
echo "  governing law: New York (amendment) replaces Delaware, flags=$(json "','.join(f['code'] for f in d['documents'][0]['flags'])" < "$TMP/res2.json")"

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

echo "PASS: upload → preflight → parse → classify → extract → validate, IR, result, amendment, pages, dedupe, rejections, cross-service trace"
