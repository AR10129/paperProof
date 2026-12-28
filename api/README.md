# API

`KEY` is an API key (`make seed`). All paths are under `http://localhost:8000`.

| | |
|---|---|
| `POST /v1/documents` | upload a file (`-F file=@invoice.pdf`) |
| `GET /v1/documents` · `GET /v1/documents/{id}` | list · status, jobs and pages |
| `GET /v1/documents/{id}/ir` | text and layout; 409 until parsed |
| `GET /v1/documents/{id}/result` | fields, evidence, line items, flags; `?format=csv` for a table |
| `DELETE /v1/documents/{id}` | delete with everything read from it (scope `admin`) |
| `GET /v1/review/queue` · `POST /v1/extractions/{id}/review` | review (scope `review:write`) |
| `POST /v1/questions` · `GET /v1/questions/{id}` | ask · fetch the answer |
| `PUT /v1/settings` | retention, hiding of personal data, "only on our own machines" |

## Uploads

PDF, PNG, JPEG, TIFF and DOCX. Type, size, page count and image dimensions are checked before anything is stored, and
the same file is stored once per tenant. A file that cannot be read ends in `failed_encrypted`, `failed_corrupt`,
`failed_limits` or `failed_unsupported_language`, with the reason in `status_reason`.

## Questions

```bash
curl -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' http://localhost:8000/v1/questions \
  -d '{"question": "When does the agreement expire?", "document_ids": ["doc_..."]}'
```

Without `document_ids` all documents are searched; `doc_type`, `counterparty`, `date_from` and `date_to` narrow it down.
The answer is a quote with page and box, or "Not found in the provided documents." After 20 seconds without an answer the
API returns 202: ask `GET /v1/questions/{id}` again.

## Webhooks

`X-PaperProof-Signature` is `t=<unix time>,v1=<hex>`, where the hex is the HMAC-SHA256 of `<t>.<raw body>` with the
secret shown when the webhook was created. Refuse old times, and expect the same `X-PaperProof-Delivery` more than once.

## Language model

`PP_EXTRACTOR=llm` with `--profile llm` extracts with a language model instead of the rules; `.env.example` explains how to
connect one. The worker reaches it through a proxy that forwards to that one address.

## Without `make`

```powershell
Copy-Item .env.example .env   # first time only
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build --wait
docker compose -f deploy/docker-compose.yml --env-file .env run --rm ppctl create-tenant -name dev
docker compose -f deploy/docker-compose.yml --env-file .env run --rm ppctl create-user -tenant ten_... -email you@example.com -role admin
```

Also running: Jaeger on port 16686, Prometheus on 9090, Grafana on 3000 (`admin`, password in `.env`).
