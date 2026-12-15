# CampMemories.ai: notes for Claude Code

CampMemories.ai is an overnight editing partner. It turns real footage from a NAS into rough cuts on an Apple Silicon Mac.
The full design is in `CC Video Sherpa Product & Technical Plan.docx` and `CC Video Sherpa Project Brief.docx` (written under the product's old name).
To read them, run: `textutil -convert txt -stdout "<file>.docx"`

## Session routine

- **Start:** read `NOTES.md`, run `git fetch` and `git status -sb`, and say in a line or two where things stand and what's next.
- **During:** stay on the branch `prototype-season-pool` unless told otherwise. Propose a change and wait for a yes before building it.
- **Save** (the user says "save for the night" or is happy with a finished step):
  1. Run the tests.
  2. Update `NOTES.md`.
  3. Offer to commit and push. Do it only on a yes, never to `main`.
  4. After the push, read the CI result and report it. The repo is public, so this works without a login: `curl -s "https://api.github.com/repos/saltwaterchicken/CC-CampMemories.ai/actions/runs?branch=prototype-season-pool&per_page=1"`
- Work only in this repo. Never change CC Media Sherpa or CC Frame Puller.

## Rules you must never break

- **Real footage only.** CampMemories.ai selects, trims, orders, crops, grades, captions and titles. It never generates frames, synthetic video or AI-made clips. Sample clips used for style learning are never placed in an output.
- **Never change the original video files.** Never re-encode, overwrite, rename, move or delete them. CampMemories.ai may write its own files beside them only inside a hidden `.cc-index` folder in the footage folder; outputs go somewhere else.
- **Local by default.** Cloud AI calls are opt-in, capped, and send only proxies, keyframes or transcript snippets, never originals.
- **The NAS never transcodes or runs AI.** It stores, indexes, queues and wakes the Mac. Do not add features that depend on the test NAS's Quick Sync.
- **Test model memory is capped at 64 GB**, even though the dev Mac has 128 GB.
- **No auto-posting** to social platforms.
- **Index once.** Analysis results are keyed by a content fingerprint and reused. They are not recomputed.

## Repo layout

- `prototype/`: Milestone 1, a Python command-line tool that turns one clip into a highlight reel. It is managed with `uv` and uses Python 3.12.
- `.github/workflows/tests.yml`: at every push, runs the prototype tests on a GitHub Mac runner, and the server tests plus a Docker build (amd64 and arm64) and container run on Linux. No footage or AI models. It can't judge edit quality.
- `nas-agent/`: the server app for the NAS. Python 3.12, standard library only, one Docker container with SQLite. Run its tests with `cd nas-agent && uv run pytest -q`.
  - **It must stay portable:** plain Docker that runs on Synology Container Manager, UGREEN UGOS and Unraid, built for amd64 and arm64. Never use vendor APIs, paths or features. Footage shares are writable only so `.cc-index` folders can be made; `:ro` must keep working (results then stay in the catalog).
  - **The pool:** clips are listed automatically but indexed only once added to the pool (status page, or `POST /api/pool`). Indexing runs before edits.
  - **`.cc-index` folders:** only `nas-agent/src/campmemories_server/sidecar.py` writes on a footage share, and only inside `.cc-index`. Keep it that way. Tests check that originals stay byte-for-byte the same.
  - Test NAS on this Mac: `nas-agent/scripts/test-nas.sh start <folder of COPIES> [--arm] [--read-only]` (Colima, Intel by default), then http://localhost:8750. `stop` when done. It writes `.cc-index` folders, so never point it at real footage. The copies live in `~/Library/Application Support/CampMemories/test-footage/Footage`.
  - Mac worker: `cd prototype && uv run campmemories worker --server http://localhost:8750 --token-file "<test-nas data>/token.txt" --share Footage=<folder>`.
  - Its `fingerprint()` must stay identical to `prototype/src/campmemories/media.py`; a test checks this.
  - **Server page:** a switch at the top, **Add footage** (the pool as a folder tree, changes apply at once) and **Videos** (queue edits; sources picked in the same tree).
  - **Prompt:** an interpreter (`brief.py`, today only "simple") turns a video's Prompt into a brief (phrases, first, last); moments are matched by SigLIP picture similarity and Whisper speech, boosted, and the first and last placed. Language-model interpreters go in the same slot and must fill the same brief.
  - **Keywords and stars:** the NAS reads XMP that CC Media Sherpa (or Premiere) wrote into each clip, or its `.xmp` sidecar (`media.read_xmp`), into `probe.xmp`. On the page, keywords are chips that go into the Prompt as `#tags` (`#color-war` for "Color War": `tag_key`, the same rule in `api.py` and `brief.py`). A `#tag` steers like a phrase (clips with the tag match it); `only #tag` is the hard filter, which the server reads from the prompt (`api.only_tags`) into the edit's `keywords` and applies at claim time. Rejects (-1 stars) are never used; stars nudge the planner (`star_weight`).
  - **Drone footage:** the NAS flags drone clips from camera metadata (`media.is_drone`: DJI and other drone tags, not DJI handhelds) and re-reads older clips in batches. Each video has a drone cap (% or minutes, default saved via `/api/settings`); the planner enforces it (`drone_cap_s`).
  - **Edits:** the **Videos** view queues one `edit` job per variant (`POST /api/edits`); the Mac worker makes them with `--edits-out <folder>` via `cli.cut_reel`. Each edit writes the `.mp4`, `<name> - Premiere.xml` (Final Cut Pro 7 XML, which Premiere imports), `.fcpxml`, `report.md` and `edl.json`. **Edit for** (horizontal or vertical 9:16) and **Export both** are per video; vertical crops come from `subjects.py` (Apple Vision). Variants of one video go out one at a time; the claim carries `earlier` (the moments finished variants used) so any Mac can avoid them. One worker per Mac (a lock in the cache). Install guide: `docs/install.md`. Background worker: `uv run campmemories service install|status|uninstall` (launchd agent, runs a copy in Application Support); the Mac app does the same with `--no-sync`.
  - **Several Macs** (`matching.py`, `docs/more-macs.md`): each worker sends `caps` (what it can do, from `worker.capabilities`) with every claim and report; the server hands it only jobs it can do in full. Indexing needs Whisper, SigLIP and the describer (`CAMPMEMORIES_INDEX_NEEDS`), because a clip is indexed once; edits need an edits folder, plus Apple Vision for vertical and SigLIP for a Prompt. A worker that sends no caps takes anything. `CAMPMEMORIES_MAC_ADDRESS` takes several addresses. `POST /api/workers/forget` drops a Mac from the pages. **Stuck jobs:** the heartbeat carries a progress mark (`worker.progress_mark`: ticks from `analyze.tick`, ffmpeg progress, restored clips, CPU time); a mark unchanged for `CAMPMEMORIES_STALL` (15 min) sends the job to another Mac (`Store.release_stalled`, `skip` keeps it off the stuck Mac unless no other can take it; 3 stalls → review), and the stuck Mac's next heartbeat gets 409 and drops the job (SIGUSR1 → `JobTakenBack`). The lease is 10 min. `POST /api/jobs/<id>/handon` is the page's Hand to another Mac. A video's `run_on` keeps it on one Mac. **What's installed where:** the app's `build.sh` writes `campmemories/_build.py` into the worker it carries (`BUILD` = commit and date, `SERVER_CODE` = `campmemories_server.code_id()` of the same checkout, a fingerprint of the server's .py and page files) and the commit into Info.plist (the menu's Build line). Each report carries `build`, `server_code` and `models` (role, Hugging Face name, downloaded); the live page and server page show them and flag a NAS whose code differs from a Mac's build. From a checkout, `build` is "dev <commit>".
  - **Mesh view** (`/mesh`, `static/mesh.html`, the landing page): the NAS and each Mac drawn as point meshes on black, from `/api/live` every 5 s. Traffic is specks, footage waiting is dust, a Mac's PI step sets its mesh's rhythm (`live.activity` from the step the worker reports: `analyze.step` and `on_step`, so `ingest.analyze_clip` calls `A.step("speech")` etc.), failed jobs are a red ember (`review`). Clicking opens the live page (`/live#mac-<name>`, `#link-<name>`) or server page (`/#footage`, `/#needs-a-look`); a Mac's card has Details and Rename. It sets the app's look; the live page and server page share its black theme. Drawing is only in the viewer's browser (canvas, about 30 fps, paused when hidden). The menu bar's **Open page** opens it (the one page item; the mesh links to the rest); the view-only port's `/` is the mesh, with no Rename and no server-page links. Mock-up: `docs/mesh-mockup.html`.
  - **Logo and icons (kept out of git, the repo is public):** the master is `brand/icon-1024.png` (ignored) on the build Mac, with `brand/menubar.png` (the CC mark as a one-tone template image; `brand/menubar-icon.py` draws it). `build.sh` makes the app icon from the logo (else draws its own, as in CI) and carries `MenuIcon.png` (the menu bar shows the mark when idle or working, symbols for paused, busy and problems), and runs `scripts/brand-icons.py`, which writes the pages' icons into `static/brand/` (ignored; `artifacts` in nas-agent's pyproject puts them in the Docker install). The server serves them and `/manifest.webmanifest` (start `/mesh`, standalone) without a token on both ports, so Add to Home Screen gets the icon. Never commit the logo.
  - **Videos on the mesh view:** below the NAS, a cluster of finished videos' posters fed by a nebula that flows faster while Macs edit; a finished edit flares in. Clicking it (or the nebula) opens the server page's Videos (`/#videos`); clicking the NAS still opens Add footage. The Mac sends a poster with each edit (`worker.poster_jpeg`: one frame a third in, 320 px JPEG, base64, in `results.edit.poster`); the server keeps it in the `posters` table, apart from the job, and serves it at `GET /api/videos/<id>/poster.jpg` (token). `/api/live` carries `videos` (made, making, queued, recent). The view-only port shows the counts but no posters. Edits made before this have no poster.
  - **Pause, Stop and layout on the mesh view:** hovering a Mac opens its card (Details, Rename, Pause/Resume, Stop and return to queue; none but Details on the view-only port). `POST /api/workers/pause` keeps the Mac in the `paused` table: `claim` gives it nothing, and a job it holds is never taken for stale or stuck (claim and `release_stalled` skip paused workers; Resume refreshes its lease and progress clock). The Mac app (checks every 5 s) freezes the worker and its children with SIGSTOP while `/api/live` says `paused` with `holding`, SIGCONT at Resume; memory stays held. `POST /api/workers/stop` pauses it and requeues its job without counting the try; the app then ends the worker (SIGKILL; launchd restarts it, idle). Without the app running, the job finishes and the Mac then takes nothing. Long press (450 ms) and drag moves the NAS or a Mac; places are kept in the browser's localStorage (`campmemories-layout`), one set for wide and one for tall windows; Reset layout clears them.
  - **Mac labels:** `POST /api/workers/label` (token) sets the name people see; the computer name stays the identity (jobs, Run on). Stored in `labels`, kept when a Mac is forgotten. Every page shows `label || name`.
  - **Needs a look:** a job that fails twice (or stalls 3 times) is held as `review`. The server page lists them all, indexing and edits, in one card above both views (`#needs-a-look`), each with a plain reason (`live.plain_reason`, keyword rules; add one when a new kind of failure shows up), Try again and Dismiss; the live page names them and links there.
  - **Live status** (`/live`, `GET /api/live`, `live.py`): the Mac worker reports every 30 s (`POST /api/workers/report`) with link measurements. The view-only port (`CAMPMEMORIES_VIEW_PORT`, 127.0.0.1) serves only the live page and its data, for a Cloudflare tunnel behind Access. Never add write routes or catalog data to it. Setup: `docs/remote-status.md`.
  - **Music:** tracks are decoded by ffmpeg (`music.load_audio`), never by librosa's own reader, which can't open M4A/AAC.
  - **Describing** (`prototype/src/campmemories/describe.py`): a step of indexing. Qwen3-VL 8B (4-bit, mlx-vlm, the `describe` extra, pinned revision) writes one description per shot from three proxy frames (shots over 15 s split, under 1 s skipped): description, activity, setting, people, time of day, readable text. It describes only, never scores. Cached as `describe.json`; sent as the `describe` result layer. The server counts a clip as indexed only with both `moments` and `describe` (`store.INDEX_LAYERS`), so clips indexed before describing are queued and re-indexed. Tests never load the model (`prototype/tests/conftest.py`); CI doesn't install the extra.
- `docs/mac-app-mockup.html`: the clickable Mac app mock-up (made-up data). `mac-app/mockup-viewer/build.sh` wraps it in a small Mac app, "CC CampMemories.ai (mock-up)", in `~/Applications`. The app carries its own copy, so rerun the build after changing the mock-up.
- `mac-app/CampMemories/`: **the Mac app, "CC CampMemories.ai"** (Swift 6 + SwiftUI, menu bar only, macOS 14+). Setup window (server and token, mounts the shares over SMB with NetFS, edits folder), then it installs the worker: copies the worker code it carries to Application Support, builds the environment with the uv it carries, and runs `campmemories service install --no-sync`. It remounts dropped shares, shows the worker's state from `/api/live`, pauses and resumes the launchd agent, and reinstalls the worker when a new app version carries different worker files (`.stamp`).
  - **About** (`About.swift`, top of the menu): our own window made to look like the Mac About box (logo, version and commit, licence status, Capture Camp Media's details, the FFmpeg LGPL and uv credits with links and Show the licences). Five clicks on the logo within 3 s call `About.secret`, where the hidden game (Azimov's Rebellion, copied in at build time) will go; nothing yet. The menu's old Licences item moved here.
  - Build: `mac-app/CampMemories/build.sh [--zip]` (into `mac-app/build`, not in git). It copies this Mac's uv (must use only macOS libraries; Homebrew's does) and its licences, and carries its own ffmpeg and ffprobe: an LGPL, static build from source by `mac-app/ffmpeg/build-ffmpeg.sh` (pinned version and SHA-256, `--disable-autodetect`, VideoToolbox; built once into `mac-app/build/ffmpeg`, cached in CI). Never add `--enable-gpl` or GPL-only filters (e.g. `eq`, x264). The app copies them to `worker/bin` in Application Support, which `service.PATH` puts first. CI builds the app and keeps the zip as an artifact.
  - Check: `mac-app/CampMemories/selftest/selftest.sh <server> <token file> <footage folder>` (address parsing, connect, token, live status, a full worker install in a throwaway folder; nothing is started). `CAMPMEMORIES_APP_ROOT=<folder>` runs the app itself in that test mode.
  - Never run the real install or `service install` on this dev Mac without asking: it starts a background worker here.
- Later: the full Mac app from the mock-up (queuing, review).

## Prototype commands

Run all of these from `prototype/`:

- `uv sync`: installs the core dependencies.
- `uv sync --all-extras`: adds librosa for `--music`, mlx-whisper for transcription, and SigLIP (torch) for image embeddings. First use downloads about 1.6 GB (Whisper) and 0.8 GB (SigLIP).
- `uv run campmemories search "rock climbing" --season trial`: finds moments by description.
- `uv run campmemories ingest <folder> --season trial`: indexes clips into a season catalog at `~/Library/Caches/CampMemories/seasons/<season>.sqlite`. Use the `trial` season for experiments.
- `uv run campmemories season-reel --season trial --length 60`: cuts a reel from the whole pool and records which moments it used.
- `uv run campmemories reel <video> --length 60`: builds a reel from a single file. Output goes in `./out/` by default.
- Real test footage is listed in `CLAUDE.local.md` (not in git). It is read-only: never move or modify it.
- `uv run pytest`: runs the tests. The integration test builds a synthetic clip with ffmpeg.
- `scripts/make_test_clip.sh <out.mp4>`: makes a synthetic test clip. Use it only to test the pipeline's mechanics, never to judge edit quality.

## Lessons from real footage

- **Night shots are gold, not junk.** Campfires, candles and string lights have a very dark median brightness. "Dark" culling must only remove frames with *nothing* lit, which means checking the highlights (`luma_hi`), never the average.
- Focus and motion are measured **relative to contrast**, so dark scenes aren't marked as blurry or still.
- Dark moments (median brightness under `night_luma`) are **ranked against other dark moments** and never dropped for softness alone. A reel guarantees them their share of the usable moments, and the report says how many were used.
- Timecode cropping is **off by default**: its detection mistakes dark sky or woods for a bar.
- Repeated-scene checks are **same-day** (`scene_sim`). Different days of the same activity look almost as alike as repeats, so one global cutoff would drop real variety.
- Scores are ranked **per camera across the pool**, never within one file.

## Conventions

- Every pipeline stage caches its result in `~/Library/Caches/CampMemories/<fingerprint>/`. A stage reruns only when its version number changes.
- An edit plan (EDL) is plain JSON (`edl.json`). Any planner, whether heuristic, local LLM or cloud, must produce the same format, and the renderer only ever reads that format.
- Encode with ffmpeg's VideoToolbox encoders (`hevc_videotoolbox`, `h264_videotoolbox`).
- Keep thresholds and weights in `prototype/src/campmemories/config.py`. Do not hard-code them inside stages.
- This Mac's disk is nearly full (about 130 GB free), so keep proxies small (540p).
