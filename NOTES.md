# Working notes

Decisions, status and open questions, kept current so any session can pick up where the last one left off.
This repo is public: no local paths, names, keys or footage details here. Those go in `CLAUDE.local.md`, which stays on the Mac.

## Next up

**Direction set 2026-12-02:** edit quality is parked. The user called the latest reel "the best so far, but nowhere near perfect". Prompts, suggestions, scoring, style mimicking, timing and mood will be redesigned later, closer to the end of the milestones, so don't tune them now.

Work now goes to the basics:
1. The NAS server app (Docker): watcher, fingerprints and ffprobe, catalog, job queue, small HTTP API, Wake-on-LAN.
2. Front-end ingest: how new footage reaches the server and gets queued for processing on the Mac.
3. The Mac app's look and feel.

The week of 2026-12-07, at the main office, the user starts installing the three pieces together: the server app, the Apple hardware and the Apple app.

**Server app: built 2026-12-02** (`nas-agent/`). It covers scanning with a settle wait, fingerprint and ffprobe, the catalog, the job queue with leases (retry once, then review), the token-protected API, Wake-on-LAN and the daily wake time, and a hardware report.
- Tested here against the Canon reel: 35 clips indexed, with the same fingerprints as the Mac's catalog. CI builds the image for amd64 and arm64 and runs the container.
- **Not done:** never installed on a real NAS, and no Docker on this Mac. The Mac doesn't talk to it yet; that's the next step (front-end ingest). Then the Mac app's look and feel, starting with a clickable mock-up.
- **Status page and test NAS: added 2026-12-02.** The status page is at `http://<server>:8750`. `nas-agent/scripts/test-nas.sh` runs the server in Colima on this Mac.
  - Checked as Intel (x86_64 through Rosetta) and as ARM: 35 clips indexed, the container reported healthy, and a write to the footage was refused (read-only).
  - The page was checked in a browser at desktop and phone width, in light and dark.
  - Colima, Docker, Docker Compose and Docker Buildx were installed with Homebrew on 2026-12-02.
- To publish a ready-made image (GHCR) so Unraid's own Docker page could install it without building: the user's call, not done.

## Dark clips (done 2026-12-02)

The user wants to know for sure that dark clips and dark sections get used.
- **Found 2026-12-01** (trial season: 335 moments, 72 dark, meaning median brightness under 20 of 255): 11 of the 72 were dropped before picking. The focus filter dropped 10; one frame of each showed several keepers, like a burning sign, a campfire, candles and firelit faces. The "too dark" rule dropped 1, a dim group of kids. The reel had 3 dark clips of 23.
- **Changed:** dark moments are ranked against dark moments from the same camera and never dropped for softness. Only frames with nothing visible are culled (`dark_luma` 30 to 10). A "night" pass guarantees dark footage its share of the reel (`night_share`). The report shows dark moments, how many were used, and any left out.
- **Result on the trial season:** all 72 dark moments usable, and 5 dark clips of 23 in the new reel (5 guaranteed). Not yet judged by the user.
- Limits: one night, one camera. "Dark" means median brightness, so a flat dark-coloured daytime shot also counts.

## Timecode cropping (off by default since 2026-12-02)

It cut the top off 2 of 59 trial clips that had no timecode: a daytime shot in front of dark woods, and the burning sign at night. It's now off unless `--crop-burnins` is given, and analysis runs on the full frame. The user isn't concerned with cropping for now; they can crop timecodes themselves.

## Status

- [x] Command-line prototype: ingest, season catalog, season reel, single-file reel
- [x] Burned-in timecode cropping, off by default (low priority)
- [x] Cutting to a supplied music track
- [x] Same-day repeat check and text search with SigLIP embeddings. The user has not yet judged this cut.
- [x] Branch on GitHub with CI passing (2026-12-01)
- [x] Dark clips kept and given their share (2026-12-02). The user has not yet judged the reel.
- [x] Server app for the NAS, tested here, not yet on a NAS (2026-12-02)
- [ ] Mac side of the queue
- [ ] Pull request for `prototype-season-pool` (none open on 2026-12-02)

## Decisions

- 2026-12-02: the server app must run on Synology Container Manager and on similar Docker tools, e.g. UGREEN UGOS and Unraid (the user's requirement). Plain Docker, amd64 and arm64.
- 2026-12-02 (Claude's choice, open to change): the server catalog is SQLite in one container rather than the plan's PostgreSQL, for a simpler install on every NAS. It could move to PostgreSQL behind the same API.

- 2026-12-02: park edit-quality tuning until the milestones are nearer done; build the server app, ingest and the Mac app first.

- 2026-12-01: the app considers all footage so far this season; only the current season stays online. About 3 h a day, about 35 h by season end, 4K H.264/H.265.
- 2026-12-01: the night setup has a checkbox, "Crop timecodes automatically if detected". See `docs/mac-app-night-setup.md`.
- 2026-12-01: the music reel was judged better than the first cut, which had no music.
- 2026-12-01: local paths stay out of the repo.
- 2026-12-02: work here never changes CC Media Sherpa or CC Frame Puller.

## Open questions

- The FCPXML passes Apple's format check but has never been opened in Resolve or Final Cut. Music dips may not carry over.
- Premiere needs a different XML; there is no Premiere file yet. Wanted?
- A thin Mac app ahead of the NAS work (Season, Tonight, Reel review): proposed, not approved.
- Keep the repo public or make it private? On CC Media Sherpa, a private repo on the free plan stopped CI from running.
- See also "Open questions" in `docs/footage-volume-and-hardware.md`.
