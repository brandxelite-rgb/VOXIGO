# Provider contract QA

This pass used provider documentation and mocked I/O; it did not connect an account, send customer data, place a call, or verify a live deployment.

| Area | Finding and correction |
| --- | --- |
| Twilio / OpenAI Voice | Credential-bearing HTTP requests previously followed provider redirects. They now reject redirects. An empty successful OpenAI call-control response is valid; a non-object JSON response is treated as unconfirmed. A Twilio callback requires a valid Call SID before marking the call submitted. An unconfirmed receipt remains in review and the same request ID will not re-dial. |
| Voice approval and isolation | Callback requires both approval and consent and a workspace-owned active verified line. A transfer is scoped to that company's call; with the optional client `expected_target` field, a changed destination is rejected and requires re-confirmation. Transfer submitted means the provider accepted the REFER, not that a person answered. |
| Google OAuth | OAuth continuation is bound to the initiating owner and workspace. A concurrent disconnect, newer authorization attempt, or workspace suspension now prevents a previous in-flight exchange from reinstalling credentials locally. Provider cancellation or duplicate query fields fail closed; local disconnect does not revoke a remote grant. |
| OpenAI Responses | Non-object and empty/whitespace-only responses are reported as failures; such failures still count against the request budget. Suspended or foreign tenants cannot reserve or submit a model request through this adapter. |

Mock regression command: `python -m unittest discover -s tests -p test_qa_provider_contract.py -v`.

Official references:
- [OpenAI Realtime SIP](https://developers.openai.com/api/docs/guides/voice-sip?voice-api=realtime) and [webhook signatures](https://developers.openai.com/api/docs/guides/webhooks)
- [Twilio Call resource](https://www.twilio.com/docs/voice/api/call-resource)
- [Google OAuth web-server flow](https://developers.google.com/identity/protocols/oauth2/web-server)
- [OpenAI Responses create API](https://developers.openai.com/api/reference/resources/responses/methods/create)

Live staging still needs signed carrier callbacks, the expected SIP routing and active call transfer behavior, real OAuth consent/revocation, and validation of actual model capabilities with the deployment's configured account.
