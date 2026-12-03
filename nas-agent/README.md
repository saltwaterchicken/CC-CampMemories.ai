# CC Video Sherpa server app

The part of Sherpa that lives on the NAS. It's one small Docker container that:

- **watches** the footage shares for new clips, waiting until a copy has finished;
- **fingerprints** each clip and reads its details with ffprobe, so a moved, renamed or copied file is never analyzed twice;
- **keeps the season catalog** and the Mac's analysis results;
- **runs the overnight job queue** the Mac works through. A job retries once, then waits for review;
- **wakes the Mac** at a set time when there's work waiting;
- **answers the Mac** over a small HTTP API on port 8750, protected by a token.

It **never transcodes, never runs AI, and can't change footage**: the footage shares are mounted read-only.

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

You need the `nas-agent` folder on the NAS, for example in `docker/sherpa-server`.

1. Open `compose.yaml` and change the lines marked `CHANGE`:
   - **Footage share:** the left side of the footage line is your share's path on the NAS. Keep `:ro`. Add one line per share, each under `/footage/<name>`.
   - **Data folder:** the left side of the `/data` line is where the catalog and token are kept. Back this folder up with the NAS.
   - **Time zone and Mac address:** used for the nightly wake-up.
2. Create the project:
   - **Synology:** Container Manager → Project → Create. Set the path to the `nas-agent` folder, choose "Use existing docker-compose.yml" (or paste the file), then Next and Done.
   - **UGREEN:** Docker → Project → Create, with the same folder and file.
   - **Unraid:** install "Docker Compose Manager" from Community Apps, then Docker → Compose → Add New Stack. Paste the file and change `build: .` to the full path of the `nas-agent` folder.
3. The first build takes a few minutes, because it downloads Python and ffprobe. After that it starts on its own whenever the NAS does.
4. **Token for the Mac app:** it's in `token.txt` in the data folder, unless you set `SHERPA_TOKEN` yourself.

Check it from the Mac with `curl http://<nas-address>:8750/health`. It should answer `{"ok": true, ...}`.

## Status page

Open `http://<nas-address>:8750` in any browser. It asks once for the token, then shows:
- clips and hours found, and the job queue;
- each footage folder and the last scan;
- the newest clips and which analysis each has;
- files it couldn't read, the wake-up schedule, and the NAS's hardware.

It refreshes every 10 seconds. The page itself contains no data: everything it shows comes from the API, using the token.

## Test NAS on a Mac

To try the server app without a NAS, `scripts/test-nas.sh` runs the same container in a small Linux machine on the Mac, using Colima. It runs as Intel by default, like most NAS models, or as ARM with `--arm`. The heavy work stays on the Mac, as it would with a real NAS.

```bash
brew install colima docker docker-compose docker-buildx     # once, about 140 MB
cd nas-agent
scripts/test-nas.sh start "/path/to/a/footage/folder"        # first start takes a few minutes
scripts/test-nas.sh token                                    # for the status page
open http://localhost:8750
scripts/test-nas.sh stop                                     # when done; the catalog is kept
```

- **Footage stays read-only:** the folder is shared into Linux read-only, and mounted read-only again in the container.
- **Where its data lives:** the catalog and token are in `~/Library/Application Support/CCVideoSherpa/test-nas`.
- **Disk:** the Linux disk is capped at 20 GB.
- **No Wake-on-LAN:** the test NAS uses a published port instead of host networking, so it can't wake the Mac.

## Good to know

- **New footage** shows up within about two minutes of a copy finishing. The scan runs every 60 s, and a file must stay the same size for 30 s first.
- **Deleted or moved footage:** a clip whose file disappears is marked missing, not deleted, and its analysis is kept. If a share is empty or unmounted, nothing is marked missing.
- **NAS system folders are skipped:** `@eaDir`, `#recycle`, `#snapshot`, hidden files and macOS `._` files.
- **Wake-on-LAN:** the Mac needs "Wake for network access" turned on in System Settings, and a wired connection. The container uses host networking so the wake packet can reach the Mac.
- **Synology:** turn off Synology Photos indexing on the footage shares, so it doesn't compete for the NAS's processor.

## Settings

All of these are environment variables in `compose.yaml`.

| Variable | Default | What it does |
|---|---|---|
| `SHERPA_FOOTAGE` | `/footage/*` | Folders to watch. `/*` means every folder mapped under `/footage` |
| `SHERPA_DATA` | `/data` | Catalog and token |
| `SHERPA_PORT` | `8750` | API port |
| `SHERPA_TOKEN` | made on first start | The password the Mac sends |
| `SHERPA_MAC_ADDRESS` | none | The Mac's Ethernet MAC address, for Wake-on-LAN |
| `SHERPA_WAKE_AT` | none | Daily wake time, e.g. `23:00`. It wakes the Mac only if jobs are waiting |
| `SHERPA_WAKE_BROADCAST` | `255.255.255.255` | Broadcast address for the wake packet |
| `SHERPA_SCAN_INTERVAL` | `60` | Seconds between scans |
| `SHERPA_SETTLE` | `30` | Seconds a file must stay unchanged before it's indexed |
| `TZ` | UTC | Time zone for the wake time |

## Development

```bash
cd nas-agent
uv sync
uv run pytest -q
SHERPA_FOOTAGE=~/some/folder SHERPA_DATA=/tmp/sherpa uv run sherpa-server
```

The API is listed at the top of `src/sherpa_server/api.py`. The catalog is one SQLite file. PostgreSQL, which the plan mentions, can replace it later behind the same API, so the Mac side wouldn't change.
