# Photo editing

Photo Tools is a local, queue-based image processor. A company owner uploads a photo within an authorized agent workspace, submits a bounded edit list, and downloads the output from the same company and agent. The worker does not access a provider, remote URL, shell, or the user's filesystem paths. Agent photos and jobs are stored in the deployment's SQLite database. The authenticated portal must apply its normal origin checks to state-changing requests.

## Operator setup

Install the supported Pillow dependency (tested with Pillow 13.0.0). In a non-root worker container sharing the application's database volume, start:

```sh
python -m features.photo_tools --db /data/brandx.sqlite3
```

Run this worker without network access. On a local staging instance `--once` processes at most one pending job for a smoke test. The router initializes the photo tables for normal portal operation; the worker also initializes them at startup. Worker crashes are covered by a short lease and capped attempts. Without a running worker, jobs remain queued. The authenticated data endpoints remain tenant- and agent-scoped; the worker skips suspended tenants and disabled agents.

Inputs are single-frame JPEG or PNG, up to 8 MiB, 4,096 pixels per side, and 12 million pixels total. Chunks are base64 with a maximum of 160 KiB decoded bytes. The uploader must honor the expected byte length and advance the exact offset. Images that fail to decode, exceed limits, or request a crop outside the current bounds are rejected. Exports are JPEG or PNG, at most 8 MiB. PNG keeps transparency; JPEG uses white as the background. EXIF orientation is applied, then the export is re-encoded from clean pixels without original metadata (including EXIF/comment/text fields). For best results upload color-managed pixels that already use your intended color space; embedded profiles are not preserved or converted. Before launch, validate backup encryption, retention, and reset procedures because private input and output bytes are in the SQLite volume and backups. Deleting an asset removes its associated job history, but encrypted historical backups follow your deployment's own retention schedule.

## Owner API

| Method | Path | Input and result |
| --- | --- | --- |
| GET | `/api/full/photo?agent=...` | Lists `assets`, `jobs`, and dependency `available`. Job properties: `id`, `source`, `output`, `format`, `state`, `error`, `created`. |
| POST | `/api/full/photo/upload` | `{agent,mime,bytes}` → `{id,chunk_bytes,received,expected}`. MIME must be `image/png` or `image/jpeg`. |
| POST | `/api/full/photo/chunk` | `{agent,id,offset,data}`, with `data` standard base64 → next `received` offset. |
| POST | `/api/full/photo/seal` | `{agent,id}` → source state `ready` when bytes and type signature match. Decoding happens in the worker. |
| POST | `/api/full/photo/jobs` | `{agent,asset,operations,format}` with `png` or `jpeg` → queued job ID. |
| GET | `/api/full/photo/download?agent=...&id=...` | The ready job's `output` asset ID returns image bytes. Raw source uploads aren't downloadable from this endpoint. |
| POST | `/api/full/photo/remove` | `{agent,id}` deletes an asset if no queued or running job references it. |

Up to eight ordered operations are permitted. Format-only export uses `{"type":"convert"}`. Edit shapes:

- Crop: `{"type":"crop","x":10,"y":20,"width":640,"height":480}` (zero-based coordinates, relative to the image after prior operations).
- Resize: `{"type":"resize","width":640,"height":480}` (exact output size; choose matching aspect ratio if desired).
- Rotate: `{"type":"rotate","degrees":90}` (counterclockwise; multiples of 90° between −270° and 270°).
- Brightness / contrast: `{"type":"brightness","factor":1.2}` or `{"type":"contrast","factor":0.9}`; valid 0.1–3.0.

The tests execute actual Pillow transforms and verify file type, dimensions, metadata removal, queue state, input bounds, and tenant/agent isolation. They do not deploy a worker or run against live customer images.
