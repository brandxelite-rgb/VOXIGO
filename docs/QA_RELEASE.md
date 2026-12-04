# Voxigo release quality audit

**Decision: local release checks passed; public production remains a no-go until live staging sign-off.** The product cannot be certified bug-free by this audit. Tests used synthetic data, a disposable SQLite database and a local web server. No live provider account, personal data, payment, call or message was used.

## What was exercised

| Area | Evidence and scope |
|---|---|
| Real browser, desktop and mobile viewport | Chromium automated the Studio and Operations consoles: owner login and error states, specialist and growth reports, failed-render details, disabled upload controls, real photo upload/resize/download, coding ZIP export, mocked exact-number transfer confirmation, agent creation, lead intake, quote approval, mobile navigation and sign-out. |
| Referral browser flow | An owner generated an invitation; an applicant registered; the Super Admin reviewed and approved; the applicant claimed a tenant and signed in; the referrer received its single non-cash reward. Local test mode only. |
| Video browser flow | Uploaded two synthetic MP4s via the UI, set clip timings, fade and mute, rendered using the worker, downloaded the finished file and validated square dimensions, 24 fps, audio stream and duration with ffprobe. |
| Database and workers | Tenant scoping, idempotent schema upgrade from the old store, durable queue, concurrent claims, suspension/revocation behavior, persistence, backup restore, and SQLite integrity and foreign-key checks. |
| Integrated HTTP and concurrency | 80 loopback requests with eight workers: 60 authenticated reads and 20 writes; all 20 writes verified. This is a local smoke check, not performance or capacity certification. |
| Providers and billing | Mocked provider requests and signed fixtures exercised voice, Meta status handling, OAuth, OpenAI response handling, ERP, Stripe, Razorpay, subscription limits and fail-closed release gating. No external provider connections. |
| Deployment | Parsed Compose YAML, checked shell/JavaScript sources, exercised startup ordering with a fake Docker command, and checked the release evidence guard. Docker Engine and a real deployment target were not available here. |

The complete local suite is rerunnable via `./deploy/check-local.sh`. Set `BRANDX_TEST_BROWSER=1 CHROMIUM_PATH=/path/to/chromium` to include the four UI regression scripts. Run `python3 tests/qa_load_smoke.py` for the isolated concurrency check. The QA package does not include a browser binary or provider credentials.

## Defects corrected

- **UI:** Render failure details are visible, video upload buttons reflect actual queue availability, form errors remain attached to the relevant input, duplicate submissions are prevented, and transfer confirmation shows the exact configured destination.
- **Database:** Disabled or reassigned agents no longer accept stale routing. Expired memory no longer exhausts active capacity. Expired or revoked job leases cannot commit stale results. Large structured results retain valid JSON.
- **Providers:** Voice requests reject credential-bearing redirects and malformed receipts. Disconnecting Google during a pending OAuth exchange no longer resurrects the connection. Empty OpenAI responses fail explicitly.
- **Billing:** Checkout intents retain the test/live mode; contradictory or out-of-order states fail conservatively. Signed term changes do not grant access. A stricter paid-receipt policy is available without disabling customer cancellation access.
- **HTTP and deploy:** Invalid body framing and nonfinite JSON fail safely; storage errors no longer expose internal text. Private startup rebuilds the release image before checking it. New release IDs can prevent accidental reuse of prior sales evidence.

See [frontend QA](QA_FRONTEND.md), [database QA](QA_DATABASE.md), [provider QA](QA_PROVIDERS.md), and [billing QA](QA_BILLING.md) for narrower coverage and boundaries.

## Required live go/no-go evidence

- Run the Linux/Docker installation on a private staging domain, verify actual TLS, MFA, email mapping, role changes, and reverse-proxy protection with real identity accounts.
- Register staging WhatsApp senders and regular numbers; verify delivery receipts, consent and opt-outs, real two-way audio conversation, transfer and callback completion. Never count a submitted carrier request as a completed call.
- Validate Google OAuth consent and revocation, OpenAI API access and cost limits, and the selected ERP against real provider test accounts. Verify voice/audio and media worker Docker restrictions on the deployment host.
- Exercise Stripe and Razorpay test checkout, renewal/payment failure, entitlement changes, cancellation and handling of refunds or disputes with the real provider and your support workflow. Review applicable pricing, taxes, and notices separately.
- Run a host-level load/security review, build/image scan, alerting and off-host backup/restore drill. Agree on retention and support ownership. Record each result in the actual release evidence manifest; do not fill it with simulated passes.
