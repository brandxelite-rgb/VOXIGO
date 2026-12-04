# Deterministic growth skills

These skills process **provided text only**. No provider keys are required.
Nothing contacts a lead, creates an ad, publishes copy, spends money, updates a
CRM, loads a webpage, or makes claims about live search rankings.

All use `features.skill_growth.run(skill_id, payload)`.

| Skill | Required input | Optional fields | Output |
| --- | --- | --- | --- |
| `sales_playbook` | `input`: brief or discovery notes | `context`, `goal`, `audience` | Evidence signals, qualification questions, a suggested pipeline stage, exit criteria, and a draft for approval. |
| `marketing_campaign` | `input`: a campaign or offer brief | `context`, `goal`, `audience` | Channel plan, copy starters, measurement criteria, privacy/consent and approval checklist. |
| `seo_audit` | `input`: HTML or plain text | `context`, `url` | Severity-sorted on-page findings, titles/descriptions/canonicals/robots, headings, links, images, language/alternates, JSON-LD syntax and detected types. |

Input is bounded at 180,000 characters. The page URL, if supplied, is used only
for local comparison and URL resolution. No requests are sent. Omitted image
alt attributes are reported; explicit empty alt attributes are not treated as
missing because they can be intentional for decorative images. Checks are
review prompts, not ranking factors or legal conclusions.

The SEO audit does not verify HTTP response codes, redirect chains, robots.txt,
XML sitemaps, JavaScript rendering, metrics, off-page links, or Search Console
data. It does not validate JSON-LD schema properties or rich-result eligibility.
Use [Google’s SEO Starter Guide](https://developers.google.com/search/docs/fundamentals/seo-starter-guide)
as context for reviewing the output.

Run tests with `python -m unittest discover -s tests -p 'test_skill_growth.py' -v`.
