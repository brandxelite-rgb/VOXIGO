# Offline telecalling playbooks

These are local, deterministic preparation and review tools. They do not access call recordings, dial, create an outbound job, send messages, configure providers, or determine whether a call is legally permitted. In particular, a result of `eligible_for_manual_review` does not authorize a call. Use true facts supplied by the caller, CRM, or human operator and apply company policies before any actual contact.

| Skill ID | Role | Inputs | Output |
| --- | --- | --- | --- |
| `call_consent_check` | Reception | Purpose, permission basis, suppression status, permission scope match, number verification, local contact window, exact approval | Suppress, hold, or hand off for manual review, with blockers |
| `call_reception_script` | Reception | Company, agent, target department, inbound vs already approved callback | AI disclosure, intake prompts, safe handoff, privacy warning |
| `call_lead_qualification` | Sales | Known need/timeframe, confirmation flags, requested follow-up, opt-out | Discovery prompts, signal count, suggested disposition |
| `call_sales_objection` | Sales | Objection category, optional verified offer, opt-out | Acknowledgment, optional question, non-pushy next step |
| `call_followup_plan` | Sales | Disposition, permission, opt-out, agreed window, optional promise | Manual draft action or stop/hold outcome |
| `call_support_triage` | Support | Category, impact, verified identity, possible data exposure | Human routing priority and protected-data handling guidance |
| `call_qa_disposition` | Support | Boolean disclosure/security/opt-out/accuracy/next-step checks, outcome, consent flags | Five-point rubric, explicit critical flags, coaching and disposition |

The Skills Center validates permissions for the selected role separately. Its JSON input is wrapped as `{"input":"<JSON object as text>"}`. Sample objects are provided in the registry. Flags require JSON booleans, not quoted values, and duplicate JSON property names are rejected; unknown contact status holds a proposed callback. Do not include passwords, one-time codes, payment details, unnecessary personal information, or full call transcripts in worksheet inputs. The tool treats skill prompts as operator-approved templates, not external authorizations.

Tests: `python -m unittest discover -s tests -p 'test_skill_telecalling.py' -v`.
