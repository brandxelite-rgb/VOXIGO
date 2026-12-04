# Agent desktops, research and media

## Enable owner-facing jobs

Set `BRANDX_ENABLE_AGENT_WORKSPACE=1` in the portal after reviewing the isolation controls. The same tenant owns every uploaded asset, rendered clip, research result, and desktop binding. The portal has no Docker socket or arbitrary shell facility.

Run a research worker with access to the same SQLite volume:

```sh
BRANDX_DB=/data/brandx.sqlite3 python -m features.workspace work --forever --kind research
```

Limit this worker's egress to DNS and public TCP/443 at the network boundary as defense in depth. URLs are restricted to HTTPS port 443, with all resolved addresses required to be public. The code connects to the validated address directly and checks TLS against the original host; it does not follow HTTP redirects or load browser subresources. Optional crawling follows at most two same-host links. This is a constrained web research fetcher, not unrestricted autonomous browser transactions. No credentials, cookies, JS, forms or uploads are used.

Build the media worker with `docker build -f deploy/workspace-media.Dockerfile -t brandx-media .`. Run it as the portal database user with `--network none --cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp:size=80m --memory=768m --cpus=1 --pids-limit=80` and only the app's database volume mounted at `/data`. Set `BRANDX_DB=/data/brandx.sqlite3` and use the matching numeric UID and GID via `--user`. Mount no Docker socket or host files. Treat media as untrusted; patch FFmpeg and prefer a separate worker host or stronger isolation for public uploads. Each job trims up to 60 seconds of an MP4 and optionally removes audio. Source files are capped at 16 MiB and output at 12 MiB. No stock media, voice effects, arbitrary codec filters or generated music are included.

## Operator-managed desktops

The optional Dockerfile starts a Linux/Xfce desktop with xterm and noVNC. Create one container, dedicated writable home volume, and unique VNC password file **per agent**. Perform on a private Docker host:

1. Build `docker build -f deploy/workspace-desktop.Dockerfile -t brandx-agent-desktop .`. Review, scan and pin the resulting image.
2. Use your approved VNC tooling to create an x11vnc-compatible password file. It is a second layer only; require SSH or an independently authenticated TLS desktop gateway. The runtime user UID 10001 must have read access to the file.
3. On container creation use an agent-specific volume mounted at `/home/desktop`, the password file mounted read-only at `/run/secrets/agent-vnc-pass`, and a distinct loopback-only port such as `-p 127.0.0.1:7601:6080`. Use a restricted network that cannot reach other tenants, metadata, or production services, and enforce egress isolation at the host firewall. Apply `--cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp:size=256m --pids-limit=128 --memory=1g --cpus=1`. Do not expose the desktop/VNC port publicly.
4. Use an approved SSH tunnel or authenticate to your private desktop gateway. The noVNC interface is at `/vnc.html`. Never put a VNC password or credentials in a URL. If the gateway is HTTPS, set `BRANDX_DESKTOP_ALLOWED_HOSTS=desktop.example.com` and bind a reviewed URL: `python -m features.workspace --db /data/brandx.sqlite3 bind-desktop TENANT AGENT 'https://desktop.example.com/workspaces/ID'`.

A desktop URL is an owner-visible link, not a credential. The gateway must check access on every connection; masking or guessing URLs is not access control. The app does not control desktop input itself, create remote VMs, or automatically authorize AIs to issue mouse/keyboard actions. Deployment images and a live desktop gateway need validation on a real Docker host.

## API

- `GET /api/full/workspace`: status, bounded job history, and desktop links.
- `POST /api/full/workspace`: enqueue `{agent,kind:"research",url,follow:true}` or `{agent,kind:"media",asset,start_seconds,duration_seconds,mute:true}`.
- `POST /api/full/workspace/upload`: upload `{agent,index,chunk,final}` and include returned `asset` with each subsequent part. Non-final parts must be exactly 128 KiB before base64 encoding. A file upload begins with MP4 header and total cannot exceed 16 MiB.
- `GET /api/full/workspace/download?job=ID`: owner-only rendered MP4 bytes.

Jobs use a durable lease and never retry a remote action or issue outbound writes. Unfinished uploads and job results have tenant quotas; operators should apply a documented cleanup and retention schedule. Payload content, results and file data remain in the SQLite store until cleanup; include this in backup, security and privacy reviews.
