# Media Studio and telecalling release

## Media Studio
In Company Admin → **Media Studio**, select an enabled agent and supply media you’re authorized to edit. Uploads, jobs, and results are scoped to the company and selected agent. The software creates a new downloadable file and never publishes or overwrites the source.

- **Photos:** JPEG and PNG; crop, rotate, resize, adjust brightness and contrast, and convert format. The worker strips inherited metadata from the export. See [PHOTO_TOOLS.md](PHOTO_TOOLS.md) for limits and CLI.
- **Videos:** Trim and combine MP4 clips in order, choose vertical/square/landscape, crop or pad, set an output frame rate, and control audio levels and fades. See [VIDEO_TOOLS.md](VIDEO_TOOLS.md) for limits and worker setup.
- **Review tools:** The Creative and Marketing specialist kits now include photo export checks, video delivery checks, asset capacity planning, and short-form hook readiness.

In the Linux server configuration, set `BRANDX_ENABLE_AGENT_WORKSPACE=1` and `BRANDX_ENABLE_VIDEO_TOOLS=1` in `.env.release` for multi-clip video work. Start the restricted workers alongside your HTTPS deployment:

```sh
docker compose --env-file .env.release -f compose.release.yaml --profile media-studio up -d --build portal photo video
```

The isolated render services have no network, caps or provider API secrets. Treat untrusted files as a security boundary: apply image updates, app-level upload limits, worker resource controls, quotas and retention; prefer stronger infrastructure isolation for public rendering. The application and workers still share the SQLite data volume in this single-host release. Neither bundled Docker worker was run against a live production server.

## Telecalling skills
Under **Skill Center**, choose a Reception, Sales or Support agent. Each role gets its relevant additional telecalling playbooks by default unless an owner has saved a custom selection. Click **Load example input**, enter supplied facts, and run the playbook. These local checks cover consent, opening scripts, lead qualification, objections, support triage, call QA and follow-up. See [TELECALLING_SKILLS.md](TELECALLING_SKILLS.md).

No call is placed, no call recording is created, and no contacts are messaged by the playbooks. A real callback remains a separate owner-approved operation in Live tools; provider setup and any applicable consent rules still apply.
