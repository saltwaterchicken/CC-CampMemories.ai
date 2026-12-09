# CampMemories.ai

An overnight editing partner. CampMemories.ai turns real footage on a NAS into rough cuts on an Apple Silicon Mac by morning, and it never generates footage.
The design lives in the two `.docx` files here and in [docs/](docs/).

## Status: prototype with a season pool

`prototype/` is a command-line tool:
- it indexes footage **once** into a season catalog
- it cuts reels from **the whole season so far**

```
ingest:  each new clip ─► proxy (4 at a time) ─► burn-in bars ─► shots ─► motion / focus / brightness
                       ─► loudness ─► speech + spoken cues ─► image embeddings ─► candidate moments ─► season catalog (SQLite)
cut:     season catalog ─► score per camera across the pool (night footage against night footage)
                       ─► cull black frames and blurry daylight ─► pick:
                             best of each day first · dark footage gets its share · same-day repeats of a scene skipped · ≤2 per clip
                             · fair share per day · nothing used in the last 3 edits
                       ─► edl.json ─► render from the ORIGINALS (4K HEVC) + reel.fcpxml + report.md
```

### Quick start

```bash
cd prototype
uv sync --all-extras                                     # speech, music and vision are optional extras
uv run campmemories ingest /path/to/todays/cards --season 2026 # run after each day's card dump
uv run campmemories season-reel --season 2026 --length 60      # cut from everything so far
uv run campmemories status --season 2026                       # hours per day and camera
```

Other commands:
- `campmemories search "rock climbing" --season 2026` lists the closest moments by picture. It always lists something, so weak matches mean it found nothing.
- `campmemories reel <file>` cuts one file with no season.
- `--days 2026-07-01,2026-07-02` limits a reel to certain days.
- `--music song.mp3` cuts on the beat to a track you supply. `--camp-sound duck|low|mute` sets the camp audio under it.
- `--allow-reuse` lets a reel repeat recently used moments.
- `--crop-burnins` crops burned-in timecode bars if it finds them. It's off by default, because it can mistake a dark sky or dark woods for a bar.

Each reel folder has `reel.mp4`, `reel.fcpxml` (for Final Cut or Resolve), `edl.json` and `report.md`. The report shows the pool, what was culled, picks per day, and why each clip was chosen. All tuning values are in `prototype/src/campmemories/config.py`.

### What it reads from filenames
- `2026-07-09-ES_0105.MP4`: date and shooter (ES)
- `A_0052C615H260807_201130LX_CANON.MP4`: Canon camera A, date and time of day
- DSC_, IMG_, GX…, DJI_: camera brand

Metadata creation time (converted from UTC) fills in what the name doesn't have.

### Server app (`nas-agent/`)

A small Docker container for the NAS. It watches the footage shares, fingerprints new clips, and lets you choose what goes in the pool from a browser page. It keeps the season catalog and the overnight job queue, and wakes the Mac. Each clip's proxy and analysis are kept in the catalog and in a hidden `.cc-index` folder beside the clip; the video files themselves are never changed. It runs on Synology, UGREEN and Unraid. See [nas-agent/README.md](nas-agent/README.md).

On the Mac, `campmemories worker` takes the index and edit jobs from the server, analyzes each clip or makes the edit, and sends the results back. Several Macs can share one server: each says what it can do (Whisper, SigLIP, Apple Vision, an edits folder) and gets only jobs it can do in full. See [docs/more-macs.md](docs/more-macs.md).

### Mac app (`mac-app/CampMemories/`)

**CC CampMemories.ai** is a menu-bar app that sets a Mac up as the worker with no Terminal steps: server and token, mounting the footage and edits shares, and installing the worker in the background. It then shows what the worker is doing, keeps the shares mounted, and can pause it. Install guide for both parts: [docs/install.md](docs/install.md).

### Not built yet
- Search by person.
- Faces (Apple Vision), voice detection before Whisper, audio-event classifiers.
- An LLM planner and style profiles.
- The full Mac app from the mock-up (queuing and reviewing videos on the Mac).
