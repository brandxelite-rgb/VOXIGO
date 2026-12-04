# Razorpay hosted subscriptions

The server can create a Razorpay subscription and return its hosted `short_url`. The buyer completes authorization on Razorpay; Brandx does not collect card information or consider a browser redirect proof of payment. Status and entitlements derive only from the signed Razorpay subscription webhook. A Razorpay plan represents a provider-defined charge and cadence; the server also supplies the approved finite number of billing cycles.

## Setup

1. Start in Razorpay test mode with a separate staging database. Set the test key ID and key secret, account ID from your own webhook events, and a unique webhook secret:
   ```
   RAZORPAY_KEY_ID=rzp_test_...
   RAZORPAY_KEY_SECRET=...
   RAZORPAY_ACCOUNT_ID=acc_...
   RAZORPAY_WEBHOOK_SECRET=...
   RAZORPAY_PLANS_JSON={"standard":{"plan_id":"plan_...","total_count":12}}
   RAZORPAY_LIVE_ENABLED=0
   ```
   Store credentials in runtime secrets; never embed them in the browser. Subscription amounts, currencies, and cadence are defined by approved Razorpay recurring plans, not by the request body. Match plan slugs to entitlement tiers in the server's authorization configuration. Keep one billing provider per tenant at launch.
2. In the Razorpay Dashboard, register the HTTPS endpoint `POST /hooks/full/billing/razorpay`. Subscribe to available subscription authenticated, activated, charged, completed, updated, pending, halted, cancelled, paused, and resumed events. The webhook must bypass the interactive login middleware while retaining its native raw body and required headers. The code accepts HMAC-SHA256 signatures and checks the signed account, creation time, subscription ID, plan, quantity, billing cycle count, and checkout intent. Replay protection stores the Razorpay event ID and signed body digest; the latter also detects replay with a changed unsigned event-ID header.
3. Request a test checkout as an authorized workspace owner, complete identification and payment only on the hosted test link, then verify that a signed state change appears for the correct workspace. Test cancellation, pending/failed charges, duplicate delivery, and stale events. The adapter does not provide a hosted subscription-management UI or a customer cancellation route; establish a provider-side cancellation process before going live.
4. Configure live mode only after the launch checklist is satisfied. New live requests require `BRANDX_RELEASE_MODE=1`, `RAZORPAY_LIVE_ENABLED=1`, and a passing manifest at `BRANDX_SALES_EVIDENCE_FILE`. Verified live callbacks still update established subscriptions during a sales pause. Set live/test webhook secrets separately and never reuse the test database for live subscriptions. Provider onboarding, merchant eligibility, currency support, tax handling, and real payment verification are not implied by this code.

## Usage

- `GET /api/full/razorpay` gives `{configured, plans:[{id}], subscription:{plan,status,period_end}|null, requires_review}`.
- `POST /api/full/razorpay/checkout` takes `{plan, approved:true, request_id}` and returns `{url}`. The provider link is valid for approximately one hour. The server only redirects to allowlisted Razorpay hosts.
- Creating a new subscription is a single outbound attempt per reserved workspace request. A repeated request for a successfully returned URL uses the local result. If the provider times out or returns a malformed response, the attempt enters review and is not recreated automatically, because the create endpoint is not relied on for external idempotency. An operator should inspect Razorpay subscriptions for the opaque `brandx_intent` in the provider notes and reconcile against the matching intent before reopening sales for the tenant. If a matching signed event arrives, it reconciles the provider association. Do not use a new request ID to bypass an unresolved attempt.
- The `razorpay_state` entitlement projection is written only by verified callbacks. An `active` subscription is separate from authorization, paused payments, failed retries, and terminated states.

Sources: [Create a Subscription](https://razorpay.com/docs/api/payments/subscriptions/create-subscription), [Subscription webhook events](https://razorpay.com/docs/webhooks/subscriptions), [Webhook validation and duplicate deliveries](https://razorpay.com/docs/webhooks/validate-test).
