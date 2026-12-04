# Versioned full-stack coding workspace

Create a project for an enabled agent from one of three runnable offline templates:
**Task tracker**, **Lead tracker**, or **Booking tracker**. Each generates a browser
frontend, Python HTTP API, SQLite persistence, and its own README. Generate, edit,
and export projects in one tenant; projects are never shared between companies.
The scenarios provide create/list/state-transition/delete workflows. They are
starter apps, not public deployments or turnkey CRM/booking systems.

## Run the exported app

Download and unzip it into an empty folder, read the generated README, and review
the code before running anything that you or a model changed. Run
`python server.py` with Python 3.10+ and open the loopback URL it prints.
No paid provider or dependencies are required for the templates. Run unfamiliar
code in a disposable user-controlled environment, not against operational data.
The starter server deliberately binds to loopback; never expose it to the public
network or present it as an independently production-ready application.

## AI edits

The configured coding-model adapter is optional. To use it, explicitly authorize
the model call and pick the specific source files it may see. The feature does
not include environment variables, portal memory, secrets from this server, or
the actual tenant's database. Do not put credentials, private customer data,
or secrets in the prompt or project files. Selected source and prompts are sent
to the configured provider under your account terms. The model receives a list
of project file paths and only the user-selected file contents.

Model responses must provide complete proposed replacement file contents in an
array, not executable commands. They never apply by themselves. Inspect the
preview before using the explicit approval action. Approval includes the immutable
proposal SHA-256 hash and its version; an edit made in the meantime invalidates
the approval. Applying a proposal changes stored source only; it does not execute,
preview, deploy, post, or grant the generated code any tool access. Manual
owner-authored edits also require the current version.

## HTTP API

All routes require company-owner authorization, and file changes use UTF-8 text.

| Method/path | Payload or behavior |
|---|---|
| GET `/api/full/coding` | Project list and templates. |
| POST `/api/full/coding` | `{agent,name,template}`; templates: `tasks`, `leads`, `bookings`. |
| GET `/api/full/coding/project?id=ID` | Current project, editable source, and recent review proposals. |
| POST `/api/full/coding/edit` | `{project,version,changes:[{path,content}]}`. |
| POST `/api/full/coding/propose` | `{project,version,prompt,allow_provider:true,paths:[...]}`; returns immutable `proposal`, `content_hash`, and `changes`. |
| POST `/api/full/coding/apply` | `{project,proposal,version,content_hash,approved:true}` after owner review. |
| GET `/api/full/coding/download?id=ID` | ZIP of current source ready for user-controlled export. |

No shell runner, automatic deployment or production hosting is provided. Paths
must be relative source/document paths; archives do not include host files.
Quotas apply per tenant and project. Workspace database and backups contain
project source; include code data in your retention, access, and provider reviews.
