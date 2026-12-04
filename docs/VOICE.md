# Regular-number AI calls, transfers, and callbacks

## What is implemented

A signed Twilio Programmable Voice webhook answers an ordinary phone number and routes it to OpenAI Realtime via TLS SIP. The caller hears an AI disclosure; OpenAI Realtime then manages spoken turns, speech synthesis, and interruption handling. The app uses the portal’s verified per-agent phone channel; an expiring opaque SIP header links each carrier call to a single Realtime call. No raw call recording or transcript is saved by this integration. Set provider retention and disclosures separately.

A workspace owner can submit an active call transfer to the exact preconfigured agent destination. The app issues an OpenAI SIP REFER. A submitted REFER is not a confirmation that a person answered. Callback requests require the owner to confirm consent for the exact target and explicitly approve the action. The app creates a Twilio call with signed routing metadata in its TwiML. A successful Twilio submission does not establish that the recipient answered. This feature does not automatically cold-call leads, auto-transfer on spoken requests, record calls, or retry an ambiguous paid call.

## Provider setup

- Assign the workspace a verified number in the platform dashboard, and bind it to an agent. Verify that it is provisioned and permitted by Twilio as the inbound route and outbound caller ID; the app verifies the mapping, not real carrier ownership. Define permitted destination prefixes narrowly. Phone caller ID alone must not be treated as identity; do not allow sensitive business disclosures based on it.
- Configure that Twilio number’s **A Call Comes In** webhook to HTTPS POST `/hooks/full/voice/carrier`. In Twilio and any intermediaries, confirm support for TLS SIP, custom SIP headers, REFER and desired PSTN routing. Twilio sends the documented `X-Twilio-Signature` and account ID, which are checked against the exact public URL and form body.
- Use the OpenAI project indicated by `VOICE_OPENAI_PROJECT` and its server API key. Configure a project webhook for `realtime.call.incoming` at HTTPS POST `/hooks/full/voice/openai`. Set its Standard Webhooks signing secret. Make the two explicit paths public at the reverse proxy, but do not bypass authentication for the agent settings or owner APIs.
- Use staging with a real carrier number to check identity, standard-webhook signatures, SIP header propagation, routing region, call quality and costs, observed answers, disconnect behavior, transfer and callback consent. Tests in this repository mock provider calls. No actual carrier, transfer, callback or audio was verified.

## Environment

```dotenv
PUBLIC_BASE_URL=https://staging.example.org
VOICE_ENABLED=0
VOICE_OPENAI_PROJECT=proj_REPLACE
VOICE_OPENAI_WEBHOOK_SECRET=whsec_REPLACE
VOICE_REALTIME_MODEL=SELECT_AN_APPROVED_REALTIME_MODEL
VOICE_SIP_REGION=global
OPENAI_API_KEY=
VOICE_TWILIO_ACCOUNT_SID=
VOICE_TWILIO_AUTH_TOKEN=
VOICE_TRANSFER_PREFIXES=
VOICE_CALLBACKS_ENABLED=0
VOICE_CALLBACK_PREFIXES=
VOICE_MAX_INBOUND_HOUR=120
```

Set secrets via deployment secret injection. SIP region values are `global`, `eu` or `in` according to carrier/openAI placement; they do not determine compliance on their own. Prefix lists are comma-separated international prefixes, empty by default. Set flags to `1` only after staging and an explicit launch decision. Inbound attempts default to a limit of 120 per workspace per hour; callbacks are limited to 10 per hour and call legs are capped at 15 minutes. Stored records distinguish submitted API requests from successful human connections. Review provider receipts before any retry.

Official references: [OpenAI SIP](https://developers.openai.com/api/docs/guides/voice-sip?voice-api=realtime), [OpenAI webhook signing](https://developers.openai.com/api/docs/guides/webhooks), [Twilio SIP TwiML](https://www.twilio.com/docs/voice/twiml/sip), [Twilio outbound calls](https://www.twilio.com/docs/voice/api/call-resource#create-a-call-resource).
