# Isolated payment MCP (review only)

Endpoint: `POST /payments/mcp/` (stateless JSON-RPC over HTTPS, MCP 2025-03-26 / 2025-06-18). Separate from `/mcp/`. No bank integration, no approval, no edit/delete, no receipt upload, no marking paid, no permissions changes. Existing payment forms, models, review and human payment workflow remain unchanged.

## Behavior

- `create_payment_request` creates a normal `PaymentRequest(kind=payment,state=pending)` and a `PaymentEvent` plus an `AuditLog` in the same DB transaction. The human manager must approve and choose an assignee using existing Staff UI. No payment operator is assigned by the assistant.
- `get_payment_request_status` returns ID, integer toman amount, state and replay indicator for requests created by this service identity only. No full IBAN, card, recipient, receipt, or bank reference in responses.
- The client must show exact recipient, IBAN, amount in **toman**, description and priority to the owner and obtain explicit confirmation. `confirm=true` is a client assertion, not independent proof of human authorization. Server-side human approval is mandatory.
- Iranian IBAN format and MOD-97 checksum are validated, including Persian/Arabic digits. This does not verify account existence or ownership.
- UUID idempotency key must be generated once per intended request and reused for retries. Same key + same normalized data returns existing ID; changed data is rejected. Identical normalized data with a new key is blocked for 24 hours. Different descriptions/priority or manual UI submissions are not globally deduplicated. The existing append-only creation event stores UUID and SHA-256 fingerprint, not raw account data. The dedicated user row is locked for all calls, so concurrent creates serialize on PostgreSQL. Soft deletion does not release a key. No schema migration.
- Audit rows record service identity, action and object ID, not request body or secret. Payment history retains the normal created event. Do not purge these creation events while idempotency is required.

## Configuration (disabled by default)

Do not put a token or real account details into GitHub, chat, logs, or a PR. Provision in an isolated staging environment first, only after explicit owner approval.

Server-owned environment variables:

- `PAYMENT_MCP_ENABLED=0` until verified; set to 1 only when authorized.
- `PAYMENT_MCP_TOKEN_SHA256`: SHA-256 hex of a fresh cryptographically random bearer token (at least 32 random bytes). No default/fallback. Never reuse the reporting/work MCP token.
- `PAYMENT_MCP_SERVICE_USERNAME`: exact dedicated Django account, active, role employee, unusable password, no admin/staff/superuser/groups/direct permissions, active profile, only `can_request_payments=True` among financial permissions. Set `can_use_sales_network=False` and other checked elevated profile flags false. Never use an executive account. Provisioning is intentionally not automated.
- `PAYMENT_MCP_MAX_AMOUNT_TOMAN`: positive integer maximum per request, chosen by owner; no default.
- `PAYMENT_MCP_ALLOWED_ORIGINS`: comma-separated exact HTTPS browser origins if required; otherwise leave empty. Server-to-server requests without Origin are allowed with bearer auth. Verify trusted TLS proxy overwrites forwarded scheme; do not expose raw Django port. Add proxy request-size and rate limits before enabling externally.

Client sends `Authorization: Bearer <secret>` over TLS and `Content-Type: application/json`. Use a client or secure gateway supporting dedicated bearer headers. Native ChatGPT connector compatibility/OAuth is not verified; if OAuth is required, use a separate scoped gateway, not the general MCP credentials. No secret is included in this PR.

## Test and release gate

Run in disposable PostgreSQL only (never production DB):

```sh
python manage.py check
python manage.py test payments.test_payment_mcp payments.tests --noinput
```

Verify the endpoint fails closed with disabled config, incorrect credentials, ordinary session, disallowed origin, HTTP, over-limit amount, invalid IBAN, missing confirmation, and unknown tool. Verify status scoping, duplicate/retry behavior, audit rollback and human approval workflow. Verify reverse proxy and client transport in staging. No merge, deploy, configuration change, live payment request, or bank action is authorized by this PR. Obtain explicit owner approval before merge/deploy/activation; disable via PAYMENT_MCP_ENABLED=0 and rotate token if needed.
