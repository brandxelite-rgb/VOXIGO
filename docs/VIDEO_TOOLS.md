# Advanced video editing

This is a real, opt-in MP4 renderer for owner-authorized jobs. It trims and
merges up to six uploaded clips, re-frames them against an export aspect,
applies per-clip volume or mute and optional visual/audio fades, and produces
one downloadable H.264/AAC MP4. There is no arbitrary shell execution,
third-party media access, or automatic publishing.

## Set up an isolated worker

Set `BRANDX_ENABLE_VIDEO_TOOLS=1` in the portal and on the video worker. The
worker needs access to the shared application SQLite database volume and a
patched FFmpeg distribution with ffprobe, libx264 and AAC support. Use the
optional `deploy/video-worker.Dockerfile` with the application database's
matching numeric UID:GID. Run with no network, dropped capabilities and no
Docker socket or host file mounts:

```sh
docker build -f deploy/video-worker.Dockerfile -t brandx-video .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=150m \
  --pids-limit 64 --memory 1g --cpus 1 \
  --user "APP_UID:APP_GID" -v "BRANDX_DATA_VOLUME:/data" \
  -e BRANDX_DB=/data/brandx.sqlite3 -e BRANDX_ENABLE_VIDEO_TOOLS=1 brandx-video
```

Replace the uppercase placeholders before running. The process entry point is
`python -m features.video_tools --db /data/brandx.sqlite3 work --forever`;
`--once` processes at most one job and exits. It does not need API keys.
Treat all media as untrusted. Use stronger host isolation for public ingestion,
and scan/pin the built image digest. The container image was not run in local
checks; the FFmpeg binary and actual worker Python code were run locally.

## API

All routes require tenant-owner authorization. Upload the finished source MP4s
with the existing workspace upload API `POST /api/full/workspace/upload`,
using the same agent for every clip.

- `GET /api/full/video`: returns configuration and recent jobs.
- `POST /api/full/video`: submits an edit plan. Example:

```json
{
  "agent":"AGENT_ID",
  "aspect":"vertical",
  "fit":"fill",
  "fps":24,
  "clips":[
    {"asset":"FIRST_ID","start_seconds":0.2,"duration_seconds":4,"volume":0.5,"fade_in":0.3,"fade_out":0.3},
    {"asset":"SECOND_ID","start_seconds":1,"duration_seconds":6,"volume":0}
  ]
}
```

- `GET /api/full/video/download?job=JOB_ID`: authenticated MP4 bytes after
  the job state is `done`. Job list includes the normalized plan and a result
  with the dimensions/size and download endpoint; failed jobs include a
  readable error.

Output shapes are `landscape` (960×540), `vertical` (540×960), and `square`
(720×720), at 24 or 30 fps. `fill` crops at center. `pad` preserves the
original frame and adds black bars as needed. Fades fade each clip to or
from black/silence; they are not crossfades. Missing audio is filled with
silence so clips can be joined without mismatched tracks.

Each uploaded source is capped at 16 MiB. Each trim is 0.25–45 seconds,
total output is at most 90 seconds, and output size is capped at 24 MiB.
Keep source uploads until the output is done. These limits, a worker time
limit, MP4-only demuxing with external data references disabled, and protocol
restrictions reduce resource and network exposure. The renderer probes input
and output, strips source metadata and never passes user command strings to
FFmpeg. Tenant assets/results remain in SQLite until the documented quotas
and retention cleanup apply. Do not upload confidential or copyrighted
footage without authorization.

## Local verification

Run `python -m unittest discover -s tests -p test_video_tools.py -v`.
With FFmpeg installed, tests generate synthetic files, render a crop/merge
with fades and volume settings, verify the silent portion by decoding PCM,
and fully decode the output MP4. Tests also exercise padding, a silent source,
invalid inputs, and cross-tenant/cross-agent asset rejection.
