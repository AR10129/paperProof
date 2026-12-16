#!/usr/bin/env bash
# Fills a running stack with the made-up documents in demo/documents, and prints a login.
#   --key-file F   also write an API key to F (for web/record_demo.py)
set -euo pipefail
cd "$(dirname "$0")/.."
BASE=${PP_BASE_URL:-http://localhost:8000}
PPCTL=(docker compose -f deploy/docker-compose.yml --env-file .env run --rm -T ppctl)
value() { sed -n "s/^$1=//p" | tr -d '\r'; }

echo "Creating a tenant for the demo"
OUT=$("${PPCTL[@]}" create-tenant -name demo 2>/dev/null)
TENANT=$(value tenant_id <<<"$OUT")
KEY=$(value api_key <<<"$OUT")
EMAIL="demo-${TENANT: -6}@example.com"
EMAIL=${EMAIL,,}
PASSWORD=$("${PPCTL[@]}" create-user -tenant "$TENANT" -email "$EMAIL" -role admin 2>/dev/null | value password)
[ -n "$KEY" ] && [ -n "$PASSWORD" ] || { echo "Could not create the tenant. Is the stack running (make up)?" >&2; exit 1; }
if [ "${1:-}" = --key-file ]; then (umask 077; printf '%s' "$KEY" > "$2"); fi

for f in demo/documents/*.pdf; do
  echo "Uploading $(basename "$f")"
  curl -fsS -o /dev/null -H "Authorization: Bearer $KEY" -F "file=@$f" "$BASE/v1/documents"
done
echo "Reading the documents (a minute or two)"
N=$(ls demo/documents/*.pdf | wc -l)
for _ in $(seq 1 120); do
  DONE=$(curl -fsS -H "Authorization: Bearer $KEY" "$BASE/v1/documents" | grep -oE '"status":"(needs_review|finalized|failed[a-z_]*)"' | wc -l || true)
  [ "$DONE" -ge "$N" ] && break
  sleep 3
done
if [ "$DONE" -lt "$N" ]; then echo "$DONE of $N are done, the rest follows."; fi

URL=$BASE
if [ -n "${CODESPACE_NAME:-}" ]; then URL="https://$CODESPACE_NAME-8000.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}"; fi
printf '\n  Open      %s\n  E-mail    %s\n  Password  %s\n\n' "$URL" "$EMAIL" "$PASSWORD"
