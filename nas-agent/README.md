# CampMemories.ai server app

The part of CampMemories.ai that lives on the NAS. It's one small Docker container that:

- **watches** the footage shares for new clips, waiting until a copy has finished;
- **fingerprints** each clip and reads its details with ffprobe, so a moved, renamed or copied file is never analyzed twice;
- **lets you choose what goes in the pool**: a folder tree like Finder's list view, where a tick adds a folder (and everything in it) to the pool;
- **keeps the season catalog** and the Mac's analysis results, and a copy of them in a hidden `.cc-index` folder beside the clips;
- **runs the overnight job queue** the Mac works through, indexing first and edits second. A job retries once, then waits for review;
- **wakes the Mac** at a set time when there's work waiting;
- **answers the Mac** over a small HTTP API on port 8750, protected by a token.

It **never transcodes, never runs AI, and never changes your video files.** (A separate, optional add-on container may later read video Prompts with a language model on NAS boxes with enough memory; this server container stays AI-free.) The only files it writes on a footage share are inside hidden `.cc-index` folders. To forbid even that, mount the share read-only (`:ro`); results then stay in the catalog only.

## Runs on

It's plain Docker with no vendor features, built for both processor types:

| NAS | Docker tool | Notes |
|---|---|---|
| Synology DSM 7.2+ | Container Manager | Intel/AMD models such as the DS420+ and DS923+ |
| UGREEN UGOS Pro | Docker app | DXP models (Intel) |
| Unraid | Docker Compose Manager plugin, from Community Apps | Including Unraid installed on UGREEN hardware |
| Any Linux machine | Docker with Compose | |

The image is built for `amd64` (Intel/AMD) and `arm64` (ARM). CI checks both builds and runs the container on every push. **It hasn't yet been installed on a real NAS.**

## Install

You need the `nas-agent` folder on the NAS, for example in `docker/campmemories-server`.

1. Open `compose.yaml` and change the lines marked `CHANGE`:
   - **Footage share:** the left side of the footage line is your share's path on the NAS. Add one line per share, each under `/footage/<name>`. Add `:ro` to a line only if CampMemories.ai must not write `.cc-index` folders there.
   - **Data folder:** the left side of the `/data` line is where the catalog and token are kept. Back this folder up with the NAS.
   - **Time zone and Mac address:** used for the nightly wake-up.
2. Create the project:
   - **Synology:** Container Manager → Project → Create. Set the path to the `nas-agent` folder, choose "Use existing docker-compose.yml" (or paste the file), then Next and Done.
   - **UGREEN:** Docker → Project → Create, with the same folder and file.
   - **Unraid:** install "Docker Compose Manager" from Community Apps, then Docker → Compose → Add New Stack. Paste the file and change `build: .` to the full path of the `nas-agent` folder.
3. The first build takes a few minutes, because it downloads Python and ffprobe. After that it starts on its own whenever the NAS does.
4. **Token for the Mac app:** it's in `token.txt` in the data folder, unless you set `CAMPMEMORIES_TOKEN` yourself.

Check it from the Mac with `curl http://<nas-address>:8750/health`. It should answer `{"ok": true, ...}`.

## Status page

Open `http://<nas-address>:8750` in any browser. It asks once for the token, then shows:
- clips and hours found, the pool, and the job queue;
- **a folder tree for the shares** (the **Add footage** view): open folders with their arrows; tick a folder or clip to add it to the pool, untick to take it out (unticking something inside a ticked folder keeps the rest of that folder). Each folder shows its clips, hours and how many are indexed; each clip its state. This stands in for the Mac app's browser until that's built;
- each footage folder and the last scan;
- the newest clips and which analysis each has;
- files it couldn't read, the wake-up schedule, and the NAS's hardware.

It refreshes every 10 seconds. The page itself contains no data: everything it shows comes from the API, using the token.

## Tonight's videos

The status page also queues edits: title, length, 1–5 variants, description, prompt, source folders from the pool, and an optional music track. Each video's variant A is made before any B. The Mac worker makes them when started with `--edits-out <folder>` (usually a NAS share for edits, mounted on the Mac). Full install steps, NAS and Mac app: [docs/install.md](../docs/install.md).

## Live status, from anywhere

`http://<nas-address>:8750/live` is a phone-friendly page that refreshes every 5 seconds. It shows:
- whether the Mac is connected and what it's doing;
- the Mac ↔ NAS link: response time and speeds, with a 6-hour graph;
- ingest, edits, the container's uptime and disks;
- problems, at the top.

For the team to open it away from the LAN, a Cloudflare tunnel publishes the view-only port (8751) behind Cloudflare Access, which emails a one-time code. Setup: [docs/remote-status.md](../docs/remote-status.md).

## The pool and `.cc-index` folders

Every clip on the shares is listed and fingerprinted, which takes about a second each, but **only clips added to the pool are indexed**. A folder in the pool also takes clips copied into it later.

Indexing runs on the Mac (`campmemories worker`, below). For each clip, the Mac makes a 540p proxy and the analysis, and sends both back. The server keeps them in two places:

```
2026-07-09 Woods Vid/
  A001_C003.MP4                ← never changed
  .cc-index/
    A001_C003.MP4.json         ← fingerprint and analysis (about 30 KB)
    A001_C003.MP4.proxy.mp4    ← 540p proxy (a few MB)
```

- **Beside the footage:** the `.cc-index` folder travels with the clips when a folder is copied or moved.
- **In the catalog:** the same results, filed by fingerprint, for fast searches across the whole pool.
- **They cover for each other:**
  - A copy that lost its `.cc-index` folder gets one written from the catalog, without the Mac doing anything.
  - A new or older catalog takes results from `.cc-index` folders instead of indexing again. This happens when the server starts and before anything is queued.
  - A deleted `.cc-index` file is written again at the next scan.
- **Safety:** only the server writes `.cc-index` folders. It writes nowhere else on a share, never follows a link out of one, and saves each file under a temporary name before putting it in place. Tests check that every original stays byte-for-byte the same.
- **The job queue:** indexing always runs before edits.

## The Mac side

On the Mac, the prototype's `campmemories worker` command works through the index jobs. It needs the share mounted on the Mac (Finder → Go → Connect to Server):

```bash
cd prototype
uv run campmemories worker --server http://<nas-address>:8750 --token-file token.txt \
    --share Footage=/Volumes/Footage --season 2026
```

- `--share` tells it where each server share is mounted on this Mac. Repeat it for each share.
- It stops when the queue is empty, or keeps waiting with `--watch`.
- Each clip is also added to the Mac's own season catalog, so `campmemories season-reel` can use it.
- A clip whose fingerprint doesn't match, or that it can't find, is reported to the server, which retries it once and then holds it for review.

## Test NAS on a Mac

To try the server app without a NAS, `scripts/test-nas.sh` runs the same container in a small Linux machine on the Mac, using Colima. It runs as Intel by default, like most NAS models, or as ARM with `--arm`. The heavy work stays on the Mac, as it would with a real NAS.

**Point it at a folder of copies, not your originals:** it writes `.cc-index` folders there. Add `--read-only` to test a read-only share.

```bash
brew install colima docker docker-compose docker-buildx     # once, about 140 MB
cd nas-agent
scripts/test-nas.sh start "/path/to/a/folder/of/copies"      # first start takes a few minutes
scripts/test-nas.sh token                                    # for the status page
open http://localhost:8750
scripts/test-nas.sh stop                                     # when done; the catalog is kept
```

- **Writing:** the folder is writable so `.cc-index` folders can be made. With `--read-only`, it's shared into Linux read-only and mounted read-only again in the container.
- **Where its data lives:** the catalog and token are in `~/Library/Application Support/CampMemories/test-nas`.
- **Disk:** the Linux disk is capped at 20 GB.
- **No Wake-on-LAN:** the test NAS uses a published port instead of host networking, so it can't wake the Mac.

## Good to know

- **New footage** shows up within about two minutes of a copy finishing. The scan runs every 60 s, and a file must stay the same size for 30 s first.
- **Deleted or moved footage:** a clip whose file disappears is marked missing, not deleted, and its analysis is kept. If a share is empty or unmounted, nothing is marked missing.
- **NAS system folders are skipped:** `@eaDir`, `#recycle`, `#snapshot`, hidden files and folders (including `.cc-index`), and macOS `._` files.
- **File owner:** the container runs as root, so `.cc-index` folders belong to root on the NAS. Finder over SMB still shows and copies them normally.
- **Wake-on-LAN:** the Mac needs "Wake for network access" turned on in System Settings, and a wired connection. The container uses host networking so the wake packet can reach the Mac.
- **Synology:** turn off Synology Photos indexing on the footage shares, so it doesn't compete for the NAS's processor.

## Settings

All of these are environment variables in `compose.yaml`.

| Variable | Default | What it does |
|---|---|---|
| `CAMPMEMORIES_FOOTAGE` | `/footage/*` | Folders to watch. `/*` means every folder mapped under `/footage` |
| `CAMPMEMORIES_DATA` | `/data` | Catalog and token |
| `CAMPMEMORIES_PORT` | `8750` | API port |
| `CAMPMEMORIES_TOKEN` | made on first start | The password the Mac sends |
| `CAMPMEMORIES_MAC_ADDRESS` | none | The Macs' Ethernet MAC addresses, for Wake-on-LAN; several separated by commas |
| `CAMPMEMORIES_INDEX_NEEDS` | `speech,vision,describe` | What a Mac must have to index (see [More than one Mac](../docs/more-macs.md)); empty lets any Mac index. Without `describe`, clips count as indexed without shot descriptions |
| `CAMPMEMORIES_WAKE_AT` | none | Daily wake time, e.g. `23:00`, or several, e.g. `23:00, 11:00`. At each, it wakes the Macs only if jobs are waiting |
| `CAMPMEMORIES_WAKE_BROADCAST` | `255.255.255.255` | Broadcast address for the wake packet |
| `CAMPMEMORIES_EDITS` | none | The edits share inside the container (`/edits` in `compose.yaml`, mounted read-only). Set, the Videos page offers **Save MP4** for each finished video: a signed link that lasts about 6 hours, so it works on a phone without the token |
| `CAMPMEMORIES_COOLDOWN_VIDEOS` | `5` | Moments used by the last this-many videos are less likely in a new one (`0` = off) |
| `CAMPMEMORIES_SCAN_INTERVAL` | `60` | Seconds between scans |
| `CAMPMEMORIES_SETTLE` | `30` | Seconds a file must stay unchanged before it's indexed |
| `CAMPMEMORIES_VIEW_PORT` | off | View-only live page for a Cloudflare tunnel (`8751` in `compose.yaml`) |
| `CAMPMEMORIES_VIEW_HOST` | `127.0.0.1` | Who can reach the view-only port. Leave it so only the tunnel on the NAS can |
| `TZ` | UTC | Time zone for the wake times |

## Development

```bash
cd nas-agent
uv sync
uv run pytest -q
CAMPMEMORIES_FOOTAGE=~/some/folder CAMPMEMORIES_DATA=/tmp/campmemories uv run campmemories-server
```

The API is listed at the top of `src/campmemories_server/api.py`. The catalog is one SQLite file. PostgreSQL, which the plan mentions, can replace it later behind the same API, so the Mac side wouldn't change.
