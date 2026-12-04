# Voxigo | AI Company SaaS

**Voxigo** is the application; Brandx Elite Tech Solutions is the company. Existing `BRANDX_*` settings, tenant IDs, data and API URLs are unchanged for upgrades.

**QA audit:** [docs/QA_RELEASE.md](docs/QA_RELEASE.md) lists real browser coverage, fixes and required live sign-off.

**Media & Telecalling release:** [docs/MEDIA_TELECALLING.md](docs/MEDIA_TELECALLING.md) covers real photo/video exports, the worker services, and local call playbooks.

**Specialist staff:** [docs/ROLE_SKILLS.md](docs/ROLE_SKILLS.md) describes the 27 new role-specific tools, assignment rules, and scheduled reports.

**This update:** [docs/BUILDER_RELEASE.md](docs/BUILDER_RELEASE.md) covers Stripe/Razorpay billing, paid plan limits, per-agent OpenAI API models, the coding workspace, and the Skill Center.

**Live provider modules:** [docs/LIVE_TOOLS.md](docs/LIVE_TOOLS.md) lists the installed voice, workspace, Google, ERP, notification and Stripe capabilities, their configuration, and their remaining validation. Earlier pilot notes below describe the baseline; use the new guide for feature scope.

**Server deployment:** read [SERVER_DEPLOY.md](SERVER_DEPLOY.md) first. Windows commands below are for local testing, not internet hosting.

## Start on Windows

Install Python 3.11+. Extract the ZIP and open PowerShell in the `brandx-production` folder.

```powershell
py -3 app.py init brandx "Brandx Elite Tech Solutions"
py -3 app.py serve
```

Enter a random owner token at the prompt. Open http://127.0.0.1:8080 and select **Company or staff**. No paid services are required for the local CRM, classifier, prompt storage, or memory features. Set OpenAI credentials only for live model previews. Use a copy of your pilot database first if upgrading an existing install; v2 adds tables without dropping prior records.

## Three panels

- **Platform super admin:** provision separate company workspaces, generate a distinct owner access token once, authorize provider numbers, suspend, and reactivate workspaces. It sees counts and tenant metadata, not tenant lead text or memory. Enable this panel with a distinct platform token set in the terminal before startup:
  ```powershell
  $env:BRANDX_SUPER_ADMIN_TOKEN = (py -3 -c "import secrets; print(secrets.token_urlsafe(32))")
  $env:BRANDX_SUPER_ADMIN_TOKEN
  py -3 app.py serve
  ```
  Copy the token privately, then select **Platform super admin** in the portal. For live deployments, inject this and other secrets through a secret manager, not terminal display.
- **Company admin:** configure each agent; inspect, add, edit or forget agent memories; create prompt versions; preview draft or published skills; train/test/activate classification models; issue and revoke restricted staff access. The **Operations console** handles leads, quote approvals, contact authorization and earlier channel workflows. It has a separate login with the same owner credential.
- **Staff workbench:** view leads assigned to the one designated agent and update their status. Staff do not have memory, prompt, training, provider, or platform access.

## Memory, prompt versions and actual machine learning

**Memory** is intentionally owner-curated, separate per agent, and editable. An expiry hides a note after the configured date; Forget deletes the note from the live database. If enabled in the model preview, the six highest matching notes can be included as reference. Deleting a record does not remove prior backup copies or undo provider processing.

**Prompt studio** supports draft instructions, desired-output examples, selecting the exact draft for a test, explicit publication, and archiving. Publishing is not equivalent to changing an LLM's weights. Preview output has no external action permissions. Live preview and public web research require provider configuration and have not been verified with a live account.

**Machine learning** is a real supervised text classifier trained separately for each agent. It uses token frequencies and multinomial Naive Bayes, with independent training and evaluation splits. Training creates a stored version. The held-out score/confusion matrix helps an owner decide whether to activate or roll back. Predictions are suggestions, not automatic handoffs. An uncertain model abstains. To try it:

| Label | Split | Example |
| --- | --- | --- |
| sales | training | quote estimate pricing design |
| sales | training | design pricing proposal quote |
| support | training | outage broken login password |
| support | training | password broken error login |
| sales | evaluation | design quote today |
| support | evaluation | broken login again |

Add each row through **Machine learning**, train a version, activate it, then classify `please quote a design`. A tiny dataset only shows that the pipeline functions; do not treat its score as a business accuracy estimate. Removing an example affects future training, not already-trained versions, which retain token counts. Do not enter personal data in training examples.

## Verification and launch status

Run `py -3 -m unittest discover -s tests -v` (Windows) or `python3 -m unittest discover -s tests -v` (macOS/Linux). Tests cover tenant access boundaries, staff revocation, workspace suspensions, agent memory and draft preview, model persistence and inference, and signed inbound channel requests against a local HTTP server. No live provider credentials are required for tests. Modern panels are served locally; full browser automation requires a working Chromium installation. Retain the release gates in RELEASE.md before onboarding real customers. Hosted billing, desktop VMs, realtime two-way calls, and a production ERP integration are not part of this build.

---

# Previous pilot functionality
A self-contained, multi-workspace pilot. The portal has nine default staff roles. A company can add more agents, set their display name, built-in role, permission tier, voice preset, avatar, and one unique WhatsApp sender and/or ordinary call number per agent. Tenants and incoming channel ownership are distinct. Platform operators provision workspaces and verify which numbers each may bind. This source is not a production release.

## Start on Windows
Install Python 3.11 or newer. Extract the ZIP. In PowerShell, change into the extracted `brandx-saas` folder:

```powershell
py -3 app.py init brandx "Brandx Elite Tech Solutions"
py -3 app.py serve
```

At initialization, enter a private, random owner token at least 24 characters long. To generate one independently: `py -3 -c "import secrets; print(secrets.token_urlsafe(32))"`. Then open http://127.0.0.1:8080 and sign in with that token. Use a different random token to initialize a second company. Do not share tokens in chat. Use `python3` instead of `py -3` on macOS/Linux.

### Try the whole flow without paid accounts
1. Add a Sales agent. Set a name, voice, and avatar. Leave phone bindings blank.
2. Use **Preview sound** for browser speech or **Test an agent → Simulate incoming message** to create a demo lead. Public business roles can create leads.
3. Reassign the lead in the portal and draft a quote. Example: 15000 minor units is AED 150.00.
4. Read the exact quote and approve that version. Revise it and verify approval resets.
5. Inspect Activity. No demo lead can trigger a real WhatsApp send.

### What works and what does not
- **Portal:** add, rename, enable and disable agents; role selection and public/staff/owner tiers; built-in avatar choices; voice selection and browser preview; audit history. Tuned avatars, voice-cloning, billing, self-service signup, SSO/MFA and custom-role authoring are not included.
- **Data:** SQLite in WAL mode with tenant-scoped queries, required verified channel ownership, persistent lead/quote/audit data, and deduplication. A single host can run the portal and sender; use PostgreSQL and load testing before horizontal scaling. The operations console remains owner-only. Staff have their own scoped workbench.
- **WhatsApp:** inbound signed text webhooks, routing by the receiving phone-number ID, private number contact allowlists, and approval-gated quote sending from an enabled Sales number. Outbound quote sending requires a recent message to that same Sales number; there is no marketing template flow. Submitted means accepted by the provider API, not delivered; delivery reconciliation is still required. No live provider account was tested.
- **Normal calls:** signed Twilio webhooks, per-number agent identity and voice, and one-turn speech capture into a lead. This is not bidirectional natural conversation, does not transfer to a human, and is not a realtime SIP voice agent. Treat public call intake as a pilot only. No live calls were tested. The sound is a preset, not a clone; browser preview can differ from the carrier voice.
- **Model:** optional OpenAI text preview from the protected admin portal. It has no tools and does not automatically send messages or change ERP records. It falls back to an explicit offline mode. No live model request was tested.
- **Behind the portal:** basic shared CRM/ERP workflow only, not a connection to your existing ERP. A per-tenant browser/desktop computer, media renderer, autonomous task scheduler, and full third-party tool system are not implemented in this package.

### Optional live configuration
Review Meta’s terms for your actual business use. Verify each provider number separately, then have the platform operator allow it for exactly one workspace before the owner can bind it:

```
python3 app.py allow-channel brandx whatsapp <META_PHONE_NUMBER_ID>
python3 app.py allow-channel brandx phone <INTERNATIONAL_E164_NUMBER>
```

Export secrets before launching the portal. For Meta: set `META_APP_SECRET`, `META_VERIFY_TOKEN`, subscribe the app to the account, and set webhook URL to `https://YOUR_HOST/hooks/whatsapp`. For approval-gated sends only, also set `META_GRAPH_TOKEN`, configure a supported `META_GRAPH_VERSION`, and run `python3 app.py worker` against the same database. Never connect live send credentials to a shared test environment. If delivery is uncertain, reconcile provider records rather than retrying automatically. The worker deliberately does not resend an uncertain quote.

For Twilio voice, set `TWILIO_AUTH_TOKEN` and `PUBLIC_BASE_URL` to the exact HTTPS origin that Twilio uses; configure the number’s inbound call webhook as POST to `/hooks/voice`. For an optional model preview, export `OPENAI_API_KEY` and a text-capable `OPENAI_MODEL` available to your account. Preview input may be sent to the configured provider; do not enter customer secrets.

The included non-root Dockerfile and Compose file are a single-host deployment starting point, not a public production deployment. Run `docker compose run --rm portal init brandx "Brandx"` once, then `docker compose up --build portal`. The port is bound to localhost by default. Do not expose Python’s built-in HTTP server directly to the internet. See RELEASE.md for required release gates.

### Test
`python3 -m unittest discover -s tests -v` tests against an actual localhost HTTP server with synthetic provider requests. The suite uses no live provider account.

### Provider references
- Meta WhatsApp webhooks: https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint
- Twilio Gather: https://www.twilio.com/docs/voice/twiml/gather
- Twilio signature verification: https://www.twilio.com/docs/usage/security
- OpenAI Responses: https://developers.openai.com/api/reference/resources/responses/methods/create

## Per-agent workspaces, learning and computers
- The portal stores separate text/Markdown files for each agent. This is storage, not a VM. It also supports training drafts with instructions and examples, owner publication, and archiving. Publishing a newer version with the same skill name retires the earlier version. Published skills are used in the optional model preview; this is behavior configuration, not a change to the model's weights.
- Set `ENABLE_WEB_SEARCH=1` and configure an eligible model and API key to let the owner explicitly enable public web search for a model preview. The app displays source links when returned. Search does not bypass logins, geographic restrictions or platform rules. See https://developers.openai.com/api/docs/guides/tools-web-search.
- The optional operator-only machine launcher supplies a dedicated Linux container and persistent work volume per agent, with network off, a read-only root filesystem, resource limits and no model-controlled shell. This is a headless computer, not a full desktop VM or an automated provisioning service. The portal's text files and this Linux volume are not synchronized. Do not mount the Docker socket into the portal. On a Docker host where this database is available, build `docker build -t brandx-agent-machine:pilot -f Dockerfile.machine .`, look up the agent ID in the workspace API, and run `python3 machine.py brandx AGENT_ID start`. Use `status`, `stop`, `resume`, or `terminal` with the same workspace and ID. Prefix with `--dry-run` to review the planned command first. Live Docker execution was not tested in the build environment.
- Before enabling any agent-controlled execution or general browsing, isolate untrusted workloads in stronger VM or microVM boundaries with permissioned egress, action approval and audit logs. Before any actual fine-tuning, govern data permissions, separate examples from the evaluation set, and use a rollbackable model registry.

## V3: Company referrals and agent tasks

**Referral flow:** In Company Admin, open **Referrals**, generate the link and send it yourself to an invited company. They submit company name, requested slug and contact email, and save the private claim token displayed once. In Super Admin, review the verified business details manually and approve or reject. After approval, the applicant pastes the claim token on the join page and claims their new workspace. The owner token is displayed once. The referrer earns 100 non-cash points on successful activation, once per signup. There is no payout, redemption, billing credit, identity verification service, or email notification. Existing codes can be rotated. Set `BRANDX_DISABLE_REFERRALS=1` to pause public signups and claims without disabling review. Before enabling on the public internet, add verified email, privacy/retention handling, fraud review, HTTPS, monitoring and limits at the trusted proxy. Backend rate limits use the actual TCP peer address and can affect multiple users behind one shared proxy; don't trust arbitrary forwarded headers.

**Agent tasks:** Open another PowerShell in the project folder and run `py -3 app.py jobs-worker` while the portal is live. In Company Admin → **Tasks & schedules**, pick any enabled agent and schedule an internal reminder, assigned-lead briefing, or inquiry classification (requires an active classifier). Optional repeat intervals begin at five minutes. Pause, resume or cancel jobs and see results in the timeline. Different workers can claim different jobs; SQLite leases stop ordinary double claims and abandoned read-only jobs can be reclaimed. No background messages, remote computer actions, or paid integrations are triggered by these jobs. A full runtime must remain online for jobs to run.

## Dot-style feature coverage

- **Implemented locally:** separate agent profiles, company/staff/super admin portals, configurable prompts and voices/avatars, owner-approved memory, model training and evaluation for inquiry classification, scheduled internal work, task history, leads and approvals, referrals and audit logs.
- **Provided as adapters or operator tools, not live verified:** WhatsApp and ordinary phone intake, approval-gated WhatsApp quote submission, public web search and model preview, and optional headless Linux environments per agent.
- **Not implemented as full equivalents:** live interruptible voice calls and outbound calling, personal desktop or VM control, general-purpose app connectors, delegated open-ended agent work, file/media creation, proactive push notifications, merchant payments and purchases, and production identity/billing. General-purpose AI on WhatsApp remains subject to Meta rules. This is runnable source, not a full Dot clone or a production-certified SaaS.
