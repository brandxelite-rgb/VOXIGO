# Proactive agent notifications

The owner-only company inbox creates notices when an agent's scheduled reminder,
briefing, or classifier job succeeds or fails. Notifications are strictly private
to the workspace. Job results remain in Tasks & schedules; the inbox stores only
a title and short pointer. Staff and public requests cannot use these endpoints.

- `GET /api/full/notifications` returns the latest 100 notices, exact unread count,
  company preferences, and any agent overrides.
- `POST /api/full/notifications/ack` with `{"id":"..."}` acknowledges one notice.
- `POST /api/full/notifications/settings` accepts any of the boolean fields
  `enabled`, `job_success`, and `job_failure`. Omit `agent` for workspace defaults,
  or specify an agent ID to override one agent. `{"agent":"...","reset":true}`
  restores inherited defaults. Workspace disable always overrides agent settings.

The jobs worker must run. It calls `features.notifications.tick(store)` even when
no new task is claimed because another worker may have committed an outcome.
Each tick transaction advances a durable cursor with the notification insert; the
unique source key also suppresses duplicates. Existing history before installation
is not backfilled. Muted outcomes do not become retroactive notifications. Keep
job outcome rows intact in this release; purging SQLite row IDs requires replacing
the cursor with a migration-safe source sequence first.

This feature sends no external mail, texts, webhook pings, or browser push.
No SMTP, WhatsApp, Slack, or other providers are needed. Operators must not
present this in-app inbox as device push.
