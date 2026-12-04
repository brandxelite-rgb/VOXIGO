# Configurable text and coding models

The model adapter uses the [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) with a server-configured key. Its chat and coding profiles can differ for each enabled agent in a company. It generates text only: it equips the model with no browser, shell, network, write, or other tools. Any code it emits is untrusted and needs review before use. This integration is not the Codex product itself.

## Operator configuration

- `OPENAI_API_KEY`: configure through the server's secrets mechanism, preferably an operator-owned scoped project's credential. `OPENAI_API_KEY_FILE` can point to a mounted secret via the release settings helper. Never paste the key in the portal or commit it.
- `BRANDX_OPENAI_MODELS`: comma-separated list of the exact Responses-compatible model IDs available to that operator project. This adapter has no hard-coded default and is disabled without this list and a credential. The first entry becomes the default for agents without a saved preference.
- `BRANDX_OPENAI_AGENT_DAILY_REQUESTS`: maximum per agent per UTC day, default 20 (range 1–500).
- `BRANDX_OPENAI_TENANT_DAILY_REQUESTS`: maximum across this adapter per company per UTC day, default 100 (range 1–1,000).

These are transactional **request** quotas, not dollar caps. Failed, interrupted, and uncertain requests count; there is no automatic retry. Provider-reported input/output token metrics are persisted when available. Use separate provider-side project limits and billing alerts, and review how other code paths or voice features use credentials outside this adapter. The database usage ledger stores identifiers, model, attempt status, token counts and timestamps, not the request or response text. The fixed endpoint is HTTPS and redirects are rejected. Requests set `store:false`; this does not promise zero retention. If an operator opts in to memory for a request, up to four relevant saved notes can be included as bounded reference data. Don't enable memory or submit protected customer source/documents without a valid permission and data-handling policy.

## Owner API

| Method | Endpoint | Input |
| --- | --- | --- |
| GET | `/api/full/models` | Returns configured models, tenant profiles and current UTC-day request/token totals. |
| POST | `/api/full/models/settings` | `agent`, `chat_model`, `coding_model`, `daily_requests` |
| POST | `/api/full/models/generate` | `agent`, `message`, `task` = `chat` or `code`, optional `memory` = `true` |

The internal builder interface is `complete(store, tenant, agent, message, task='code', memory=False)`, returning `text`, `model`, and `usage`. Messages are capped at 12,000 characters; chat and code output requests are capped at 1,200 and 2,400 tokens, respectively. Incomplete or refused responses are reported as unavailable rather than presented as finished text. For approved calls, the actual API/model support, run costs and project configuration still require a live staging test; the included tests use mocked calls only.

Further reference: [OpenAI production best practices](https://developers.openai.com/api/docs/guides/production-best-practices).
