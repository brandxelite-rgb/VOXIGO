# Advanced staff toolkits

The Skill Center now includes 27 executable role-specific tools for the nine Staff roles, in addition to the 12 general skills. These tools calculate or check supplied facts; they are not unrestricted agents and they do not acquire new system permissions.

| Staff role | Specialist tools |
|---|---|
| Reception | Intake completeness, request routing, and callback readiness |
| Sales | Lead qualification score, quote margin check, and weighted pipeline forecast |
| Customer Support | Ticket severity, SLA breach check, and root-cause evidence review |
| Operations | Capacity allocation, delivery risk register, and shift/project handoff |
| Finance | Invoice reconciliation, receivables aging, and cash-flow scenarios |
| Marketing | Campaign economics, A/B experiment readiness, and content calendar capacity |
| Creative | Brief completeness, dimensions/ratio/duration validation, and storyboard review |
| People & Admin | Onboarding readiness, policy-source checks, and training capacity |
| Company Coordinator | Executive status rollup, cross-team prioritization, and approval-packet readiness |

## How to use it
1. In Company Admin, open **Skill Center** and choose an active agent.
2. The first-time selection is based on that agent’s role. Owners can select applicable specialist tools and optionally add general tools. Specialist tools for a different role cannot be assigned or run, even through the API. Existing explicit selections stay in place; if you change an agent’s role, review its saved selection and enable the new role’s tools.
3. Choose a specialist tool and click **Load example input**. Edit the JSON with your facts and click **Run skill**. Amounts are in minor currency units; a margin or probability in basis points uses 100 basis points per percentage point.
4. Or click **Schedule report** after setting time and repeat interval. Specialist reports run through `python app.py jobs-worker` and appear in **Tasks & schedules** when complete. They use the same saved input on each run, not fresh live data. Access and role are rechecked at run time; revocation prevents a queued report from executing. The existing notification preferences determine whether the owner gets an in-app notice.

The job timeline stores the submitted JSON and report. Do not submit passwords, card details, personnel records, or other private raw data. Use anonymized references and aggregates. Scheduled inputs and outputs are smaller than interactive ones. These specialist runs are local and do not send their data to an external model.

## Boundaries
No report approves or sends a quote, places a call, publishes a campaign, changes account records, makes a hiring decision, executes a payout, updates servers, or performs security scanning. Human approvals and separate external adapters remain as before. These are deterministic workflow checks, forecasts and calculations, not professional accounting, employment or security advice.
