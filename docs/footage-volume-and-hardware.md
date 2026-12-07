# Footage volume, the culling funnel, and hardware

*Status: Dec 1 2026. Measured numbers come from the prototype run on a 5.2 h stringout (1080p H.264) on the dev M4 Max.*

## The workload (confirmed)

| | |
|---|---|
| New footage | **about 3 h a day**, 4K H.265/H.264 |
| Pool each edit draws from | **the whole season so far**: about 5–6 h by night 2, growing to **about 35 h** by season's end |
| Retention | current season online; older seasons archived elsewhere |

These are two separate problems, and only one of them is about throughput:

1. **Indexing (throughput).** Each night only about 3 h of *new* footage needs analysis. Because analysis is done once and kept, the work per night stays flat as the season grows.
2. **Selection (search and judgment).** Every edit has to sift up to 35 h, but it sifts the **index**, not the footage. This is where the hard design work is.

## 1. Indexing load per night: comfortably inside the plan's hardware

Measured on the dev M4 Max (128 GB) with the 5.2 h Week 2 stringout, Dec 1 2026:

| Stage | Measured speed | Per night (3 h new 4K) | Notes |
|---|---|---|---|
| Read originals from NAS (≈135–180 GB) | — | 15–20 min | estimate at 160 MB/s; overlaps with proxy making |
| Proxy + 16 kHz audio | **1080p H.264: 46× (CPU decode) · real Canon 4K HEVC 4:2:2 10-bit: 8.4× (VideoToolbox decode, 4 files at once)** | **~21 min** | Single-file speeds on the Canon files: CPU 4.3×, VideoToolbox 2.4×. CPU doesn't scale with parallel jobs; VideoToolbox does. Ingest picks per format and runs 4 at a time |
| **Full ingest, measured** (35 Canon 4K clips, 8.4 min, with speech) | **4.6× real time** | ~40 min | proxies, shots, features, Whisper and catalog together |
| **Re-analysis of one layer** (35 clips, proxies reused) | 6 s | | e.g. after changing the night/dark rule |
| Shot detection | ~150× | ~1–2 min | PySceneDetect on the 540p proxy |
| Motion, sharpness, loudness | ~100× | ~2 min | |
| Speech (Whisper large-v3-turbo, MLX) | ~37× | ~5 min | full audio, no voice detection yet; one-time model download ~15 min |
| Image embeddings (SigLIP, 1 per second) | 59 clips, 0.22 h: 19 s | about 4–5 min | measured, scaled from 0.22 h |
| Faces, keyframe descriptions | — | not estimated since embeddings were split out | not built yet |
| **Total** | | **~1–1.5 h** | against an 8-hour night |
| **Re-cut a 60 s reel from the analyzed 5.2 h** | **10 s** | | the index makes new edits nearly free |

*Note:* the slow hardware decode may be specific to ffmpeg's VideoToolbox path. The Swift app should benchmark AVFoundation decode on real 4K camera files before settling on one.

**Result:** the production minimum in the plan (an M4 Pro/Max with 64 GB and a DS923+ class NAS) is **more than enough** for this workload, and no hardware upgrade is needed. The spare night time is worth more spent on **quality**: describing every shot with a vision-language model instead of only the top candidates, a larger planner model, several versions of each edit, and a self-check pass on each cut.

## 2. Storage per season: small

| | Size | Where |
|---|---|---|
| Originals (35 h × 45–70 GB/h) | **about 1.6–2.5 TB** | NAS |
| 540p proxies (35 h × ~1.35 GB/h) | **about 50 GB** | NAS, *and* a full copy fits in the Mac's local cache |
| Audio for analysis (16 kHz mono) | about 4 GB | Mac cache |
| Catalog database (moments, embeddings, transcripts, scores) | < 5 GB | NAS (PostgreSQL) |
| Finished edits | 0.5–1 GB each | NAS |

- A DS923+ with four drives in SHR-1 (for example 4 × 8 TB, about 21 TB usable) holds several seasons. Capacity isn't a concern.
- Because **a whole season's proxies fit on the Mac**, re-analysis after a model upgrade never needs to touch the NAS or the network. Re-tagging all 35 h is a single overnight job.
- *Dev Mac warning:* the dev Mac has about 130 GB free, and the 5.2 h test proxy alone takes about 7 GB. Keep an eye on it.

## 3. Selection: what has to change in the design

The prototype ranks moments **within one file**. A pool of 35 h needs a funnel:

```
35 h of footage ≈ 60,000 four-second windows
  │  Tier 0: cull (all footage, at ingest)
  │    blur, darkness/lens cap, pocket and ground shots, dead time, no subject
  │    → keep roughly 30–60%
  │  Dedup: group near-identical takes by image embedding (camp has many repeats)
  │    → keep the best take per group
  ▼
~5,000–15,000 usable moments in the season index
  │  Retrieval for this recipe: query by activity, person, day, place, spoken cue
  │    (embeddings + tags + transcript + faces)
  │  Rank with season-wide scores (comparable across days and cameras)
  │  Diversity: spread across people, days, activities; skip moments used in recent edits
  ▼
~150–300 described candidates
  │  Planner (heuristic now, LLM later) reads text descriptions, not video
  ▼
edl.json → render from originals
```

Changes this drives:

1. **Season-wide scoring.** Ranking within one clip makes a dull file's best moment score 1.0. Scores have to be normalized against the whole season, and per camera, because a GoPro and a mirrorless camera don't have the same sharpness or loudness.
2. **The culling stage becomes a first-class step** with its own report ("kept 41% of today's 3 h; 22 min was lens cap or pocket"). This is useful to the crew on its own.
3. **Image embeddings per moment** (SigLIP/CLIP class, a few milliseconds per frame) handle dedup, search ("water skiing"), and diversity. They move earlier in the build order.
4. **"Used" tracking:** each moment remembers which edits it appeared in, so the next night's reel doesn't repeat yesterday's.
5. **The prototype has to accept a folder of files** (a day's card dump), not just one file.
6. **Ingest is the cheapest time to make proxies.** The file is being read anyway when cards are offloaded, so proxies made then save reading 135–180 GB back from the NAS each night. *Card Ingest* could make the proxy as a side effect, or the Mac worker can pick the files up the moment they land.

## 4. Hardware recommendation

- **Mac:** the plan's minimum still holds (M4 Pro or Max, 64 GB). An M4 Max has two video encode engines and twice the GPU, which mostly buys more edit versions per night, not coverage. *It's a nice-to-have, not a requirement.*
- **NAS:** a DS923+ class is fine. Put the money into drives (about 2.5 TB per season, plus room to grow) rather than CPU. An SSD cache for the database is optional.
- **Network:** 2.5 GbE is enough (about 15–20 min of reads a night). 10 GbE is not needed for this volume.
- **Dev Mac:** free up disk, or point the proxy cache at an external SSD.

## What the first real run taught us (Week 2 stringout, 5.2 h → 60 s)

- **Spoken cues were too strong.** "Let's go" and "oh my god" are shouted constantly (174 cues in 5 h). They stacked onto the same moments and every pick came in through a cue. *Fixed:* cues no longer stack, "excitement" is now a small nudge, and only a spoken "CampMemories.ai, mark that" can rescue a blurry shot.
- **Picks bunched together** (four within 7 minutes). *Fixed:* a spread rule spaces picks across the pool.
- **Very short shots made sub-second flash cuts.** *Fixed:* clips are now at least 1.5 s.
- After the fixes, the 60 s reel covers six days of camp across about 19 different activities. That's a reasonable rough first pass with no AI planner yet.
- **Free metadata in filenames:** names like `2026-07-02-CL_-A_0017C117A260702_195309GE_CANON` carry the date and camera. Ingest should parse these to get day and camera grouping.
- Stringouts have filenames burned into the picture, so they're only good for testing. Production runs should use the source clips.

## What the season-pool trial taught us (one Canon reel + a second camera, 59 clips over 5 days)

- **The first darkness rule threw away the best night footage.** Campfire, candle-lit "E" and string-light shots have a median brightness under 20, so the rule culled them. *Fixed:* "dark" now means nothing in frame is lit, judged by the highlights. Focus and motion are measured relative to contrast. The culled share went from 76 of 219 windows down to 1.
- Requiring one pick per day stops quiet days from vanishing (July 23 got none before the fix).
- Reuse tracking works: a second reel skipped the 26 moments the first had used, while still drawing on new parts of the same clips.
- **Weak spot:** repeated shots of one long scene (a speech at the evening ceremony) get past the simple visual fingerprint because the framing drifts slightly. SigLIP embeddings now handle this: on the trial pool, same-day repeats (similarity 0.85 or more) in a 23-clip reel fell from 8 pairs to 1.
- The first cut had no music and felt flat. Cutting to a supplied track was judged better.

## Open questions

- How long is a season (how many shooting days to reach 35 h)? This matters for how often to archive.
- Do days have natural units such as sessions, cabins or activities? Tagging those at ingest makes retrieval much stronger.
- Should the same moment be allowed in several edits (a daily recap *and* a season reel), or never repeated?
