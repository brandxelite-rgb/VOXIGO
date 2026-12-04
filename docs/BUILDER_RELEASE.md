# Billing, OpenAI models and full-stack coding

This upgrade adds to the integrated server archive. For Linux hosting, begin in [SERVER_DEPLOY.md](../SERVER_DEPLOY.md); for earlier phone/desktop/Google modules, see [LIVE_TOOLS.md](LIVE_TOOLS.md).

## Billing and plan access

Choose a configured provider in Company Admin → **Live tools → Subscription and billing**. Stripe uses hosted Checkout and Customer Portal. Razorpay uses its hosted subscription link. The browser never receives provider credentials or handles card details. A checkout redirect does not grant access. The backend attributes provider-signed events to the requesting tenant and accepted provider plan.

- See [BILLING.md](BILLING.md) and [RAZORPAY.md](RAZORPAY.md) for test keys, live safety gates, webhook destinations, provider plan mappings and operator review. Verify Razorpay account eligibility, currency, recurring billing methods and cancellation behavior with the actual provider account. No availability is promised from this source package alone.
- The optional access guard uses `BRANDX_ENFORCE_PLAN_LIMITS=1` and `BRANDX_PLAN_LIMITS_JSON`. Example only: `{"starter":{"agents":3,"number_slots":3},"business":{"agents":15,"number_slots":20}}`. Use plan codes that exactly match the provider allowlists, not provider price or product IDs. A number slot is one WhatsApp sender or one normal phone binding; an agent with both consumes two slots.
- On a staging database with release mode off, test-mode verified active/trialing events with a valid period can unlock configured limits. Production mode requires live provider evidence; test subscriptions never unlock production limits. Do not reuse staging databases or webhook secrets in production. Older Stripe records without a verified mode marker do not grant paid access until a new accepted event is recorded.
- Agent creation/activation and adding number slots are checked transactionally. If enabled, new companies have starter profiles disabled until a verified paid or trial subscription is active, and must enable their allotted agents manually. Some paid operations require an active grant and compliance with configured workspace limits. Read access, existing project export and billing access remain available. Already queued actions and previously initiated provider work are not recalled by a plan change. There is no automatic billing migration between providers; resolve pending checkout and subscriptions before switching.
- Launch remains gated: test both providers, verify tenant ownership and access boundaries, then test active, past-due, cancel and expired events in isolated staging. This code intentionally does not make real transactions during tests.

## OpenAI model integrations

See [MODELS.md](MODELS.md). Use an operator-owned OpenAI API key and explicitly configure the models available to your OpenAI project. Set separate chat and coding models per agent and request budgets per agent and company. This is an OpenAI API integration, not a connection to a personal ChatGPT account or subscription. The chat and code routes do not run host tools. The existing Prompt Studio uses the same budgeted model profile whenever a model allowlist is configured.

## Full-stack coding

In **Company Admin → AI & Coding**, choose an agent and create a Task Tracker, Lead Tracker, or Booking project. These starter apps include a responsive web UI, backend API, SQLite persistence, and tests in the project export. Review and edit source directly or request a multi-file proposal. Applying a proposal requires approval of its exact contents and the current project version. The portal never executes or deploys generated project code. Export it, review it, and run it in your own separate sandbox. See [CODING.md](CODING.md).

## Live validation

No live Stripe/Razorpay charge, OpenAI model call, or hosting deployment was verified while building this archive. Production accounts and staging validation are still required before sales.

## Agent Skill Center

Open **Company Admin → Skill Center**. Select an enabled agent, choose its allowed skills, and run a skill on the material you supply. New agents can use all installed skills until an owner limits them. Reports remain local by default. Selected draft/report types can be shared with OpenAI for refinement only after explicit opt-in. Engineering checks and defensive security reports do not use that refinement path. The audit trail records the type of skill used, not the raw material.

- **Engineering:** software-test planning and static checks; defensive secret/config review; DevOps readiness; server/log triage. See [ENGINEERING_SKILLS.md](ENGINEERING_SKILLS.md).
- **Growth:** sales qualification and follow-up drafts, campaign planning and measurement, SEO audit of supplied HTML. See [GROWTH_SKILLS.md](GROWTH_SKILLS.md).
- **Media and creative:** edit timelines and caption planning, storyboards and concept variants. See [CREATIVE_SKILLS.md](CREATIVE_SKILLS.md). The separate media worker handles its existing bounded physical MP4 edits.

These skills provide checks, plans, drafts, and recommendations. They do not publish campaigns, spend ad budgets, contact prospects, run offensive security tools, modify servers, deploy generated software, or execute arbitrary code. Documented local checks are bounded, not a substitute for a real security assessment, browser test suite, or media editor.
