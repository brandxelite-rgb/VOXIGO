# Connected apps and ERP

These are deployable adapters with mocked provider tests. No Google account was connected, no ERP record was sent, and no live third-party permission was verified while building them.

## Google

1. Install the `cryptography` dependency in the application image. The adapter uses its AES-256-GCM implementation; it fails closed without it. Generate a distinct 32-byte base64url secret as `BRANDX_CONNECTOR_VAULT_KEY` with your secret manager. Never send it in chat. Back up the key separately from the database, and don't replace it without migrating or reconnecting.
2. Create a Google OAuth **web application**, enable the required Google APIs, and register the exact callback `https://YOUR_DOMAIN/api/full/connectors/callback`. Configure `BRANDX_GOOGLE_CLIENT_ID`, `BRANDX_GOOGLE_CLIENT_SECRET` and the matching HTTPS `PUBLIC_BASE_URL`. The app's identity gateway must also keep the workspace-owner session authenticated at the callback. Google may require consent-screen and scope review, notably for Gmail, before your external customers may use it.
3. Start authorization through Company Admin or the owner-authenticated endpoint. Use only the services you need. The flow expires after ten minutes, is bound to the initiating owner and workspace, uses PKCE and a one-use state parameter, and stores only encrypted refresh credentials per workspace. Rekey/reconnect on compromise or key loss. Disconnect drops local credentials; use the Google account connection settings to revoke the provider-side app grant as well.
4. This supports bounded read-only results: Gmail message IDs and selected message metadata/snippet, up to 20 upcoming primary Calendar events, and up to 20 Drive file-metadata results. It does not send mail, edit calendars, download Drive documents, or subscribe to changes. Pagination tokens may be present but follow-up pages aren't wired into this release. Treat returned text, event titles and filenames as untrusted content. Do not pass them to tools as instructions.

| Method | Authenticated endpoint | Input/output |
| --- | --- | --- |
| GET | `/api/full/connectors` | Google and ERP status, no credentials |
| POST | `/api/full/connectors/google/start` | `{"services":["calendar","drive"]}`; returns an authorization URL |
| GET | `/api/full/connectors/callback` | Google redirects here with code/state; completes connection |
| POST | `/api/full/connectors/google/disconnect` | Disconnect this workspace locally |
| GET | `/api/full/connectors/gmail` | List message IDs, or `?id=` for metadata/snippet |
| GET | `/api/full/connectors/calendar` | Upcoming primary calendar events |
| GET | `/api/full/connectors/drive` | Recent-list endpoint, returns file metadata only |

Reference: [Google Web Server OAuth](https://developers.google.com/identity/protocols/oauth2/web-server), [Gmail message listing](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list).

## ERP

This release provides a concrete bridge contract, not an out-of-box mapping to an unspecified ERP. Configure `BRANDX_ERP_BASE_URL` as an operator-controlled HTTPS endpoint you trust and `BRANDX_ERP_SIGNING_KEY` as a separate high-entropy shared secret (at least 32 characters). Read-only endpoints on the bridge are `GET /brandx/v1/customers`, `/invoices` and `/products`; responses must be JSON objects no larger than 1 MiB. Don't return extra fields the customer won't use. The bridge receives only a lead ID, status, and summary for an approved export, via `POST /brandx/v1/leads`, and must respond with `{"id":"external-id"}` after verifying its durable write.

For every request, recompute HMAC-SHA256 over the UTF-8 newline-delimited values:

1. `X-Brandx-Tenant`
2. `X-Brandx-Time` (Unix seconds)
3. `X-Brandx-Nonce`
4. HTTP method (uppercase)
5. Request path, including any configured base prefix
6. SHA-256 of raw body as lowercase hex (empty byte hash for GET)
7. `Idempotency-Key` (empty for GET)

Use `X-Brandx-Signature` for the hex digest; compare in constant time. The ERP bridge must validate the timestamp (e.g. ±5 minutes), reject reused nonces, enforce tenant-scoped authorization, and deduplicate accepted writes by tenant plus idempotency key. Use a fixed host verified by the server operator and no redirects. An HTTP timeout is ambiguous; reconcile through ERP records, not repeated submission. A trusted hosted integration requires a separate provider scope review and test credentials on your staging ERP.

| Method | Authenticated endpoint | Input/output |
| --- | --- | --- |
| GET | `/api/full/connectors/erp?resource=customers` | Read one allowed ERP resource |
| POST | `/api/full/connectors/erp/draft` | `lead_id` gives exact payload, action ID and digest |
| GET | `/api/full/connectors/erp/actions/{id}` | Retrieve that exact payload for review |
| POST | `/api/full/connectors/erp/approve` | `id`, `digest`, `confirmed:true`; records approval, does not send |
| POST | `/api/full/connectors/erp/execute` | Same exact ID/digest and confirmation; attempts a single submission |

An approved write may end in `submitted`, `needs_review`, or remain `submitting` if the process stops mid-request. The last two require manual investigation before reissuing. The ERP signing key is shared across configured tenants, so the ERP bridge must implement tenant mapping and authorization. There is no automatic bidirectional synchronization, bulk import or invoicing.
