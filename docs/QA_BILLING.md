# Billing release QA

## Verified locally

- Stripe checkout intents carry a persisted test/live marker before any provider call. An event or Customer Portal request from a different mode cannot reuse a recorded intent, customer, or subscription. The initialization backfill only trusts previously verified subscriptions with a recorded mode; old, unverified intents need provider review or expiration. Stripe requests do not follow redirects.
- Both providers choose the more restrictive status if two updates for one subscription have the same timestamp. Terminal states cannot be reopened by later events about the same subscription. A signed edit to a known subscription’s plan, quantity or cycle count puts the record into review and stops entitlement. A signed cancellation of that known subscription still revokes access if its terms were edited. New subscriptions require full expected terms before linking.
- Duplicate webhook deliveries do not create extra checkout calls. Stripe uses provider idempotency while Razorpay holds an ambiguous request for review instead of creating another checkout. Mock tests forbid any unmocked provider network request. There were no actual payment sessions, authorizations, charges, or cancellations in QA.
- Cross-tenant access checks, test/live projection, and concurrent active-agent/number limits apply independently of browser redirects. An unpaid owner may remove an existing number binding, but cannot replace it with a different number. Checks are server-side on guarded operations; they are not evidence that external phone or message providers have disconnected.

## Decide whether access requires a paid receipt

Default: a verified `active` or `trialing` subscription in the current mode and within its period can grant a configured tier. Active is **not** proof that an invoice was paid. For paid-only launch plans, set `BRANDX_REQUIRE_PAID_RECEIPT=1` **and** `BRANDX_ENFORCE_PLAN_LIMITS=1`. Then:

- Add `invoice.paid` to your Stripe webhook destination. The receipt must be a signed, positive-amount, paid invoice for the matching Stripe customer, subscription and pinned checkout plan. It must contain a matching plan line that covers the current subscription period. Out-of-band or zero-dollar invoices, incomplete line pages, and free trials don't open a paid entitlement. Both current `parent.subscription_details`/`pricing.price_details` and legacy shapes are supported. Supply matching subscription metadata so detached billing and lifecycle events can be associated when they arrive out of order.
- Subscribe to Razorpay `subscription.charged`. The signed event must contain a positive captured payment with invoice ID, and the matching subscription's period must cover the current entitlement window. `subscription.activated` or initial authorization alone cannot grant paid access. 
- The optional paid-only gate is deliberately conservative. When a legitimate provider invoice doesn't contain enough data to verify its line, access remains locked. Test representative proration, discount, and renewal examples before enabling it. Missing evidence is not collected by a browser confirmation or silently assumed.

## Operator boundaries

- Start Stripe and Razorpay in test mode with separate databases and separate webhook secrets. Turn on live checkout only after a launch manifest and successful provider-side tests. Pausing sales does not stop established signed callbacks.
- Stripe cancellation is performed in the provider Customer Portal if enabled. Razorpay cancellation must currently be handled through the provider or by support. For ambiguous Razorpay creates, inspect the provider notes and reconcile the matching intent; never recreate an unresolved attempt automatically.
- The code does not certify payment processor eligibility, shop tax configuration, real invoice delivery, refund or chargeback automation, financial records, or legal compliance. Refunds or disputes that do not change the underlying subscription are not inferred from these lifecycle events. Review and suspend an affected workspace manually if required.
- Treat billing status synchronization and spend limits as different controls. Test real sandbox checkout, renewals, failed payments, out-of-order delivery, cancellation, and paid entitlements before any customer use.

Reproduce: `python -m unittest discover -s tests -p test_qa_billing.py -v`; also run `test_full_billing.py`, `test_razorpay.py`, and `test_builder_integration.py`.

Sources: [Stripe subscription webhooks](https://docs.stripe.com/billing/subscriptions/webhooks), [Stripe webhook behavior](https://docs.stripe.com/webhooks), [Razorpay subscription webhooks](https://razorpay.com/docs/webhooks/subscriptions).
