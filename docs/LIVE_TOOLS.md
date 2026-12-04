# Integrated live-tools release

The Company Admin portal now has **Live tools**. All new controls are tenant-scoped and owner gated. Production API mutations keep origin protection. Only the provider's signed voice and Stripe callbacks bypass interactive login.

| Capability | Source and setup | Verification boundary |
|---|---|---|
| Two-way regular-number voice, human transfer, callback | [VOICE](VOICE.md): Twilio PSTN to OpenAI Realtime SIP, owner-triggered transfer, explicitly consented callback | Local mocked requests/signatures only. No real call, human pickup, spoken transfer or carrier was verified. |
| Agent desktop | [WORKSPACE](WORKSPACE.md): per-agent noVNC/Xfce container template and operator binding | Live desktop deployment and gateway not tested. No unbounded AI mouse/keyboard access. |
| Public research and video edits | Bounded, read-only HTTPS research; FFmpeg trim and mute MP4 | No general web operator, website form submission, creative editing suite, or bypass of site protections. |
| Google business apps | [CONNECTORS](CONNECTORS.md): OAuth access to Gmail metadata, Calendar events, Drive metadata | Read-only; real app consent, token exchange and scopes need provider testing. No email sending or scheduling writes. |
| ERP | Signed, bounded external resource reads and an approval-gated lead export | External ERP must implement the documented adapter contract. Not a full vendor-specific ERP sync. |
| Notifications | [NOTIFICATIONS](NOTIFICATIONS.md): durable in-app task outcomes, unread and opt-in preferences; tab-open browser alerts | No browser-off web push, emails, text alerts or external sends. |
| Billing | [BILLING](BILLING.md): provider-hosted Stripe subscriptions and customer portal, verified state callbacks | Tests use synthetic events only. Do not enable live keys until actual release evidence passes. No direct card storage. |

### Run optional workspace processing
On a reviewed deployment, set `BRANDX_ENABLE_AGENT_WORKSPACE=1`, then:

```sh
docker compose --env-file .env.release -f compose.release.yaml --profile agent-workspace up -d portal research media
```

Apply network policy to isolate the research worker from private endpoints. Media has no network. Desktop gateway and desktop images are operator provisioned separately. Fresh release app and media containers run as numeric UID/GID **10001**. To upgrade an existing data volume, first make and test a backup, then stop all writers in an approved window and migrate a copy's file ownership for these containers; do not automatically chown or overwrite a live volume.

### What to prove before sales
Use an isolated test workspace, configure actual verified numbers, and connect provider test accounts. Verify caller AI disclosure, two-way interruption and handoff, signed consented callback, separate agent desktop access, safe browsing, authorization and token revocation, approval-gated ERP export, inbox updates, hosted checkout and cancellation, and a backup restore. Test missing credentials, disconnected accounts, provider timeouts, duplicate webhooks, access isolation, and rollback. Save real evidence for each launch gate. The package does not log into provider accounts, deploy itself, send live messages, place live calls or charge a card when built.
