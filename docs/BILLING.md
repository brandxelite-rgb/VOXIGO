# Hosted Stripe subscriptions

This module implements Stripe-hosted Checkout in subscription mode and the hosted Customer Portal. Brandx does not collect card data or accept a price ID from the browser. Only an authenticated workspace owner can request a URL, and the owner must explicitly approve each request. Visiting a URL is not confirmation of a payment; verified Stripe webhooks determine the tenant's displayed subscription state. This version records subscription status but **does not enforce SaaS entitlements or access gates**; define and test those rules before a paid rollout. No live transactions were exercised while building the adapter.

## Configure and test

- Use your Stripe **test mode** first, with a separate staging database. Do not reuse a test billing database for live-mode customers. In Stripe, create recurring Prices and configure the hosted Customer Portal. Initially leave plan switching **off**; this build requires the subscription to retain exactly the one price approved at checkout. Configure your renewal, cancellation, refund, tax, and invoice policies separately.
- Set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICES_JSON` (e.g. `{"starter":"price_..."}`) and the exact HTTPS `PUBLIC_BASE_URL`. The optional `STRIPE_API_VERSION` defaults to `2025-02-24.acacia`; test both the API and Stripe webhook versions before deploying.
- Register `POST /hooks/full/billing/stripe` with events `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, and `customer.subscription.deleted`. Keep the raw body intact. The public webhook route must bypass interactive sign-in but checks the signature before parsing. A hosted redirect is restricted to Stripe's own checkout/portal domains; custom Stripe-hosted domains are not configured here.
- Complete a test checkout on Stripe, verify that the expected tenant changes state, open the hosted portal, and cancel. Verify duplicate webhook delivery, rejected statuses, a wrong signature, a wrong plan, and revoked owner credentials. Use restricted Stripe permissions where possible. Do not use real payment details for tests.
- New live Checkout requests are deliberately rejected unless `STRIPE_LIVE_ENABLED=1` **and** `BRANDX_RELEASE_MODE=1`, with a passing manifest at `BRANDX_SALES_EVIDENCE_FILE`. This configuration is not proof of readiness, merchant eligibility, legal/tax coverage, or compliance. In release mode a sales pause does not switch off signed webhooks or hosted management for an already-linked customer; existing customers still need to cancel or manage their subscriptions.

## API

- `GET /api/full/billing`: `{configured, portal_available, plans:[{id}], subscription:{status,plan,period_end}|null}`.
- `POST /api/full/billing/checkout`: `{plan,approved:true,request_id}` returns `{url}`. Send the same stable request ID when retrying the same confirmed action. Only one pending checkout can be created per workspace per 45-minute window.
- `POST /api/full/billing/portal`: `{approved:true,request_id}` returns `{url}`. A webhook-verified Stripe customer must already be linked.
- `POST /hooks/full/billing/stripe`: public signed webhook endpoint, replay timestamp tolerance five minutes.

[Checkout API](https://docs.stripe.com/api/checkout/sessions/create) · [Customer Portal API](https://docs.stripe.com/api/customer_portal/sessions/create) · [Webhook signature verification](https://docs.stripe.com/webhooks/signature)
