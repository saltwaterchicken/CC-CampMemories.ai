# Working notes

Decisions, status and open questions, kept current so any session can pick up where the last one left off.
This repo is public: no local paths, names, keys or footage details here. Those go in `CLAUDE.local.md`, which stays on the Mac.

## Next up

Nothing chosen. Candidates: judge the latest reel, the FCPXML check in Resolve, a Premiere file, the thin Mac app (see open questions).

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
- [ ] Pull request for `prototype-season-pool` (none open on 2026-12-02)

## Decisions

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
