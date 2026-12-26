# Working notes

Decisions, status and open questions, kept current so any session can pick up where the last one left off.
This repo is public: no local paths, names, keys or footage details here. Those go in `CLAUDE.local.md`, which stays on the Mac.

## Next up

**Fades from and to black (2026-12-26).** Two dropdowns in the Videos form (Off, 0.5, 1, 2 s), saved together as the default for new videos (`fade_default`), copied by Copy to a new video. `prototype/.../fades.py`.
- **In the video:** the length stays; the last frame is fully black; a fade longer than a shot carries on across the cut. An end card stays bright on top of the black (the user's choice). Sound fades with the picture; music never faster than its usual 1.5 s, and 3 s under an end card.
- **Premiere and Final Cut:** opacity and level keyframes on the clips themselves, so they can be changed or deleted. The Premiere file opens with a timeline (the user, 2026-12-26). Final Cut's file is checked against Apple's own DTD but not opened.
- **Old Mac apps** don't get these videos (the `fades` capability).
- **ffmpeg trap:** `fade` uses 16 for black, which is dark grey in full-range footage, so the picture goes to normal range first. The same step now runs before an end card, whose filters label the picture as normal range.

**Premiere files with an "&" came in empty (fixed 2026-12-26).** The user's exports with an end card opened as an empty project in Premiere 26.2, with no error. Cause, found by changing one thing at a time in a failing file: an "&" in a path, written `%26` as in any web address (the card's file name had one). Written `&amp;` it opens, so `render.premiere_url` does that for footage, music and cards. The transparency tag, position, link and timecode made no difference. An "&" in a name alone wasn't tried; names get "and" to be safe (`premiere_name`), and so does the copy in the edits folder's "End Cards".
- **Confirmed by the user in Premiere:** a real export with the card, a test with the card and fades, and a test with footage in a folder with an "&" all open with a timeline.
- **Videos already made** need new Premiere files; these can be written from each video's `edl.json` without rendering again.
- **Music offline on other Macs:** the exports point to the music in the working Mac's own cache. Fix idea: keep a copy in the edits share, as end cards already do.

**Uninstaller missed the AI models' big files (2026-12-26).** The user saw "The AI models · 7 MB" in the Uninstall window. huggingface_hub 2.x keeps big files in one store for all models (`hub/blobs`), with only links in each model's folder, so the window counted the links and would have left about 8 GB behind. Now the linked files are counted and go to the Trash too, except any another model's folder also links to; if the store's layout mark isn't the one we know, it's left alone (`Uninstall.sharedModelFiles`). It also finds files left by an uninstall made before this. Checked on made-up folders and by measuring this Mac's real ones; a real uninstall hasn't been run.

**End cards (2026-12-26, pushed as bff9a64).** The user wanted the logo animation from their older videos on new edits: step 1 was making that card once (a white ProRes 4444 clip, kept outside this repo), step 2 a panel where any user uploads their own alpha-channel clip. Built: an End cards panel on the Videos page and an End card dropdown in the form (`nas-agent/.../endcards.py`, `prototype/.../endcard.py`).
- **Library:** the `endcards` folder in the server's data folder; upload on the page or drop files in with Finder, delete only in Finder. `.mov` with alpha or a still `.png`. "Name - Vertical" beside "Name" is its version for vertical videos; without one the card is scaled to fit. No transparency gives a warning, not a refusal. No card unless a default is set.
- **In the video:** the card ends with the video, which keeps its length. The final shot is held under it as far as its own footage goes (at most half the video), taking the time from the shots just before; with music, whole slots are joined so cuts stay on the beat. No freeze frames. Sound fades out over the last 3 s; the card's own sound is mixed in. Premiere and Final Cut files carry it as a separate track, from a copy in the edits folder's "End Cards".
- **Old Mac apps** don't get these jobs (the `endcard` capability): both Macs need the new app before a video with a card is made.
- **ffmpeg traps, both tested:** `overlay` converts the *footage* when the two layers' colour tags differ, so both get the first clip's tags; ffmpeg 8+ skips `unpremultiply` unless the picture is labelled premultiplied.
- **Not checked:** opening the exports with a card in Premiere or Final Cut (both are valid XML); a card on real footage.

**Uninstaller and Claude (cloud AI) (2026-12-23, pushed as 9832184).**
- **Uninstall CC CampMemories.ai…** (menu bar; `Uninstall.swift`, `UninstallView.swift`, modelled on CC Media Sherpa's): three ticks, each with its size and the exact items: the app; the worker, its settings and caches (the launchd agent is stopped first; Application Support, `~/Library/Caches/CampMemories`, logs, preferences); our AI models only (Whisper, SigLIP, Qwen3-VL 8B; other apps' models in the Hugging Face folder stay). Everything goes to the Trash. Never the NAS, footage, `.cc-index`, finished videos or the shares, and the Mac stays on the server's list (the user forgets it from the mesh view, their choice). Checked by the self-test on a fake home folder; never run for real on the dev Mac.
- **Claude (cloud AI), the user's own key (not selling tokens for now):** one place to enter the Anthropic API key, the Mac app's Settings → Cloud AI (checked with Anthropic, then kept on the NAS for every Mac; the NAS never shows it again). A monthly cap, $25 to start (the user's figure). Per video, a Claude tick on the Videos page with a cost estimate; Claude (a) reads the Prompt with the local reader's instructions and checks, and (b) picks and orders the moments, from text only (`prototype/.../cloud.py`). The planner still applies its rules to Claude's picks (drone limit, near-duplicates, music cuts, length) and fills any gap. Each call's cost is sent to the NAS at once (`/api/cloud/usage`); the NAS gives Claude to a claimed video only with a key and at least $0.75 left. Anything that fails (no key, cap, network, refusal) makes the video locally and the report's "Claude (cloud)" section says why. Model: Claude Opus 5.5, effort medium for the Prompt, high for the plan; server-side refusal fallbacks on. Not yet tried with a real key: the first real run is the user's (it costs money). Needs the NAS and both Macs updated (the Mac app installs the new `cloud` extra, Anthropic's official Python SDK).

**Save MP4 and the report heading (2026-12-20, pushed as a50c4af).** The user wanted to save finished videos on a phone (over Tailscale, http address) without mounting shares. Built: a Save MP4 link per finished variant (MP4 only), signed so it needs no token, lasting about 6 hours, streamed from the edits share mounted read-only in the container; the same on Synology, UGREEN and Unraid apart from the share's path in `compose.yaml`. On an iPhone over http it lands in Files (then Share, Save Video). The user's NAS needs the two new compose lines (CAMPMEMORIES_EDITS and the edits volume) added by hand. Also a Copy to a new video button (fills the form from a queued video, for more versions than 5 variants) and own folders per video, so a same-day, same-title copy no longer overwrites the first one's files (it happened once). Folders made before have no mark, so a video half-made during the update may put its later variants in "(2)". Also: reports said the Prompt "doesn't steer the cut yet", left over from before Prompt matching; the heading is now plain "## Prompt".

**Music library and audio fields (2026-12-18, pushed as e8d10e7).** The user kept re-uploading the same tracks ("The Dance" was on the NAS 5 times, all the same bytes). Now: a Music dropdown of the NAS's music folder (Finder additions show up), uploads keep their names and aren't copied twice, and the old random-named files are renamed and de-duplicated at the server's start (previewed on a copy of the real folder: 10 files become 5 songs). The user chose: the existing `music` folder, rename the old files, delete only in Finder. Also: "Camp sound under music" is now "Scene's sounds from clips", it and Music come before Most drone footage, and Muted is the default. Needs the NAS and both Macs updated (the Mac fetches tracks by name now).

**Repeated clips: proxies and a cooldown (2026-12-17).** The user saw two GoPro recordings in almost every edit. Causes: each was in the pool twice (the original and a ProRes proxy in another week's Proxies folder, so two fingerprints on two days); close-up speech triggered cue boosts and full Prompt matches by speech; long clips allow more picks; and separate videos never avoided each other's moments. Fixed the two the user approved: (1) edits leave out a proxy whose original is among their clips (`nas-agent/.../proxies.py`, rules in its docstring; on the 2026 catalog it pairs 1,111 proxies, about 6.5 h (18 more after a fix the same day: names ending in an underscore, like ES__Proxy.mov for ES_.MP4), every pair checked against the rules; file size was dropped as a rule because the GoPro proxies are bigger than their HEVC originals, and length within 0.1 s because short generic names like CL_L repeat across days); (2) a cooldown: moments the last 5 other videos used keep 40% of their score. Left alone on purpose (the user: "a very unusual case"): the speech and cue boosts. **First real run (Goofy FUN! A–E):** 1,121 proxies left out, the GoPro recordings in 2 of 5 variants once each (originals), no recent moment reused. Proxies still used there have no original in the pool, which is right. **Not needed:** skipping proxies at indexing. The user (2026-12-17): in real use proxies probably won't be sent to the NAS at all; the test footage has them. The edit-time check stays as a safety net.

**Tonight (2026-12-16) at the Mac mini: why it never woke on its own.** The NAS wakes the Macs (Wake-on-LAN at `CAMPMEMORIES_WAKE_AT`, only if jobs are waiting then); the Mac app doesn't schedule wakes. The NAS's compose file has one MAC address, which isn't the MacBook's, so it should be the mini's. Check on the mini:
1. System Settings › Network › Ethernet › Details › Hardware: the address matches the one in the compose file.
2. The mini is on a **wired** connection (Wi-Fi generally doesn't wake from the packet).
3. System Settings › Energy: "Wake for network access" is on.
4. The NAS container was recreated after the address went in (saving the file isn't enough).
5. The server page's Wake-on-LAN lines: "Last sent" after a night with jobs queued at 23:00. "Never" = the NAS side; a time with the mini still asleep = the Mac side.
6. Any other M2 to wake needs its own Ethernet address added (comma-separated).
- **Fixed in the worker (2026-12-16):** a Mac woken by the packet often wakes only briefly and sleeps again, and the idle worker looked for work only every 60 s, holding the Mac awake only during a job. Now the idle wait runs in 5 s steps and notices a wake (macOS's uptime clock stops during sleep, the wall clock doesn't); it then holds the Mac awake 5 min (timed `caffeinate`) and asks for work at once (`worker.idle_wait`, `hold_awake`). Needs the new app build on the mini.
- **Not changed:** the NAS checks the queue only at 23:00, so work queued later that night waits for the next night.
- **Several wake times (2026-12-16):** `CAMPMEMORIES_WAKE_AT` takes several, e.g. `"23:00, 11:00"` (`wake.wake_times`; `next_wake` picks the soonest). At each, the NAS wakes the Macs only if jobs are waiting. The NAS needs the new server code and its container rebuilt.

**NAS rule changed 2026-12-15 (Prompt interpreter only).** The user: the Mac mini (16 GB) is the only Mac reliably on the network; the MacBook Pro (128 GB) rarely is. So the Prompt interpreter may run on the NAS, in an **optional add-on container** (separate from the server container, which stays AI-free and portable), on NAS boxes with enough memory: the summer DXP2800 (Intel N100, 4 cores, no usable GPU) will get the spare 32 GB module (Intel lists 16 GB as the N100's maximum; check it's stable). Indexing and describing stay on the Macs (they run fine on a 16 GB Mac). The editor brain (choosing and ordering shots) isn't part of this decision.
- **Both workflows stay options for end users:** the interpreter on a Mac, or on the NAS. The setup wizard asks what's on the network and turns the NAS add-on on or off.
- **Measuring:** first on the 128 GB MacBook (quality and speed of each candidate model; downloads need the user's OK each time), then on the DXP2800 once it's online (speed on the N100's CPU, and how much it slows file serving to the Macs while it thinks). My rough guesses before measuring: a Prompt takes ~1-2 min with an 8-12B model and ~5-10 min with a 27B on the N100.

**Prompt interpreter: Qwen3-VL 8B chosen (2026-12-17, the user's yes), on the Macs.** The user's blind review of round 3 (11 Prompts, results in `samples/prompt-tests/review-round3-results.json`):

  | Model | Good | OK | Wrong | Best |
  |---|---|---|---|---|
  | Qwen3-VL 8B | 9 | 1 | 1 | 9 |
  | Gemma 4 12B | 2 | 6 | 3 | 1 |
  | Qwen3.6-35B-A3B | 1 | 8 | 2 | 0 |
  | Qwen3.8-27B | 1 | 10 | 0 | 1 |

  The 8B won 9 of 11 (its one Wrong, #8, went to the 27B; #16 to Gemma). What set it apart, in the user's words on #1: no "couldn't" padding. It wrote 4 Couldn't promise items and 0 Couldn't use over the 11, against 24 and 17 for the 35B. Its weak spots are in the machine checks, not the user's eye (8 check fails against 2 to 4 for the others): a camp-name keyword put in "only" (#5), keywords not asked for, including big-weekend on a color-war Prompt (#2), a boys/girls filter not flagged as unpromisable (#6), a named event left out of Look for (#17). **So the code must guard what the 8B misses:** "only" comes from the server's own reading of the Prompt (`api.only_tags`), never from the model; a keyword is kept only if the Prompt names it or its words; people filters (boys, girls, names) always get a Couldn't promise line from code. It runs on every Mac already (~44 s a Prompt on the mini, 6.7 GB). The NAS add-on and the 32 GB module aren't needed for this; the rule stays allowed for later. **Part 1 built (2026-12-17):** the editor reads Prompts with the 8B (the page's default interpreter, "Language model"): guards (the ones above, plus from a real run: broad keywords weigh 0.5, strict Avoid only with "never", a boys/girls Avoid is never strict, stock slow-motion/style warnings dropped), retry once, Simple as the fallback, one reading per video (cached on the Mac), Avoid, the video's pace, the Shape's parts with their shares and paces, and the report's "How your Prompt was read". 9-12 s a Prompt on the M4 Max. The command line has `--interpreter model --title --description` too. **First run on real footage (a 30 s night reel from a copy of the 2026 season catalog):** it works end to end, but shows two edit-quality gaps. (1) A soft Avoid by picture is loose: "no flashlights" matched every campfire shot, so a soft Avoid now only lowers a moment it matches more strongly than anything asked for, and only on a strong match (`avoid_min_rel`). (2) The Shape orders the picks but doesn't choose them: the picks came from high motion and sound, with 1 of 8 shots matching "campfire". A likely fix: each Shape part picks its own share of moments from what fits it. Edit quality was parked, so ask before tuning. **Not yet:** mood doesn't choose music; footage hints are only listed in the report. **Part 2 (not started):** "Check my Prompt" on the server page, and footage hints confirmed there before they filter. Then a real test on footage from the NAS.

**Prompt interpreter history (2026-12-15):**
- **Downloads waiting for the user's OK** (on the 128 GB MacBook, for the test): `mlx-community/Qwen3.8-27B-4bit` (16.1 GB, Apache-2.0, the yardstick) and `lmstudio-community/gemma-4-12B-it-MLX-4bit` (6.8 GB, Apache-2.0, fits the mini or the NAS), plus the `mlx-lm` package. The describer Qwen3-VL 8B (already on both Macs) is the no-download small option. Recommendation: download both; if the small one reads Prompts as well as the 27B (blind test), the interpreter runs on the mini and the NAS add-on stays a later option. 32 GB matters more for the editor brain, decided later.
- **Brief version 3 (agreed 2026-12-15):** Shape (ordered parts, share of length, pace; from the mood when the Prompt gives none), Look for (weighted phrases, mapped to keywords where they fit), First / Last, Avoid (soft unless "never"), Mood and pace (fixed list: calm, upbeat, energetic, emotional, funny, epic), Only (#tags), Footage hints (dates, weeks, places; suggested, confirmed on the page before filtering), Assumed (into the report), Couldn't promise (people filters, names, slow motion), Couldn't use (words not about the footage). The interpreter reads Title, Description and Prompt, and is given the NAS keyword list.
- **Four format questions, answered 2026-12-15:** 1. **Optional preview + report:** a "Check my Prompt" button on the form shows the reading (seconds on a Mac, a minute or two on the NAS); skipping it is fine; the report always explains the reading too. 2. **Names: try speech, flag it:** favour moments where the name is heard, and say under Couldn't promise that faces aren't recognised. 3. **The form wins:** length, shape and similar settings come from the form; the report notes when the Prompt or Description asked for something else. 4. **No shape given: shape from the mood:** pick a shape from the Description and mood ("competitive" builds to a peak, "cozy" stays gentle); with no clue, a build-up that ends on a strong moment.
- **Test set saved 2026-12-15:** the user's 18 Prompts (17 written, plus #18, a deliberate copy of Volleyball with the Tennis Description as a clash test) and the keyword list with counts, in `samples/prompt-tests/prompts.json` (not in git; it names the camp's keywords). Worth adding later: a strict "only #tag" and its plain-word version, a "never", a person's name, a very short Prompt.
- **First bench run (2026-12-15, on the MacBook, M4 Max):** `prototype/bench/interpret_bench.py` with `campmemories/interpret.py` (brief v3 instructions and checks), 18 Prompts x 3 runs (run 1 greedy, runs 2-3 at temperature 0.7); results in `samples/prompt-tests/runs/` (not in git). `--rescore` re-checks saved answers without a model.

  | Model | Peak memory | s per Prompt (M4 Max) | Clean briefs | Checks, greedy run | Checks, all runs |
  |---|---|---|---|---|---|
  | Qwen3-VL 8B (on the Macs already) | 5.6 GB | 8.7 | 28/54 | 33/44 | 95/132 |
  | Gemma 4 12B | 8.1 GB | 14.0 | 47/54 (3 not JSON) | 36/44 | 103/132 |
  | Qwen3.6-35B-A3B | 21.1 GB | 5.7 | 46/54 | 37/44 | 116/132 |
  | Qwen3.8-27B (yardstick) | 17.7 GB | 28.8 | 50/54 | 40/44 | 118/132 |

  Misses shared by most: "funny moments, achievement" in the Description not turned into things to look for (#3), "evenings" not a footage hint (#9), broad keywords (#campers) weighted high (#2), Tennis taken as a strict "only" (#15). The 8B makes up moods ("cozy", "competitive") and turns the camp-name keywords into "only". Next: tune the instructions once, rerun, then the user judges blind. The mini (M2, ~100 GB/s vs 546) should be about 5x slower; 35B-A3B doesn't fit it.
- **Round 2 (2026-12-15), tuned instructions** (Description cues, time-of-day hints, keywords marked "broad", "only" only on only/just/nothing but, nearest of the six moods, stricter JSON). Round 1 kept in `samples/prompt-tests/round1/`, round 2 in `round2/`.

  | Model | Clean briefs (r1 → r2) | Checks, greedy (r1 → r2) | Checks, all runs (r1 → r2) |
  |---|---|---|---|
  | Qwen3-VL 8B | 28 → 43 | 33 → 34 | 95 → 98 |
  | Gemma 4 12B | 47 → 41 (13 not JSON) | 36 → 32 | 103 → 84 |
  | Qwen3.6-35B-A3B | 46 → 50 | 37 → 38 | 116 → 113 |
  | Qwen3.8-27B | 50 → 54 | 40 → 39 | 118 → 115 |

  Tuning fixed the format, not the judgment. Gemma's broken JSON is unclosed lists: in the real interpreter, retry once on invalid JSON or force valid JSON while generating (llama.cpp grammars; an MLX logits processor). Left for the user's blind review: `samples/prompt-tests/review.html` (greedy round-2 briefs, A-D shuffled per Prompt; the answer key is `review-key.json`). Some checks are judgment calls (#15 "only #tennis" for Tennis Highlights may be what the user wants).
- **Blind review by the user (2026-12-15), round-2 greedy briefs** (results in `samples/prompt-tests/review-results.json`; Gemma's #18 had no usable answer, unrated):

  | Model | Good | OK | Wrong | Picked best |
  |---|---|---|---|---|
  | Qwen3-VL 8B | 10 | 5 | 3 | 5 |
  | Gemma 4 12B | 7 | 5 | 5 (+1 no answer) | 2 |
  | Qwen3.6-35B-A3B | 9 | 5 | 4 | 5 |
  | Qwen3.8-27B | 8 | 7 | 3 | 6 |

  No model is clearly better: the Wrong ratings are spread across Prompts, not one model. By the agreed rule (the smallest model that can't be told apart from the yardstick) that's Qwen3-VL 8B, already on every Mac (5.6 GB, fits the mini, no new download). But every model is Wrong on 3-5 of 18, so the gains are in the instructions and the brief, not size. Seen in the 8B: forcing weak keyword matches ("rope burning" → a camp-name keyword, "sports" → #gym), inventing subjects not asked for (#2: big weekend, waterfront), dropping #volleyball on #16. #2 was Wrong for three of four (only Gemma, which kept every #tag as a thing to look for, was Good).
- **The user's reasons for Wrong (2026-12-15), to fold into the instructions:** (1) don't attach a keyword unless the phrase is about it (#2: "headed to bed" became #tent, "nature" became a camp-name keyword); keep every #tag the user wrote as a thing to look for. (2) Different named events are different things: big weekend and color war are two themed weekends ("song and cheer" became #big weekend). Later feature idea: an optional note per keyword on the NAS so the model knows what each one means. (3) Couldn't promise / Couldn't use only for what was actually asked; no stock lines, no form settings. (4) Don't add energy or extras not asked for (#10: "high energy", "text overlays"); "wayfinding for shy kids" means gentle and varied (arts, archery). (5) "not editorial" belongs in Avoid (the user liked that), even for a style. Liked: shape shares, mood and pace in #2 B; a competitive video ending on celebration (#5 A).
- **Round 3 (2026-12-15), the user's five rules added** (checks now 57 per run, re-scored round 2 for comparison). Greedy-run checks, round 2 → 3: Qwen3-VL 8B 43 → 46, Gemma 4 12B 44 → 46 (7 of 54 not JSON), Qwen3.6-35B-A3B 47 → 53 (6.7 s, 21.5 GB), Qwen3.8-27B 50 → 54 (33 s, 18.1 GB). The rules helped the big models far more. Short blind review of the 11 Prompts that had a Wrong: `samples/prompt-tests/review-round3.html` (key `review-round3-key.json`).
- **Measured on the Mac mini (M2, 16 GB, 2026-12-15):** Qwen3-VL 8B with the round-3 instructions, through the worker's own Python (mlx-vlm), 18 Prompts once: median 43.5 s per Prompt, max 69 s, peak 6.7 GB, all valid JSON, 46/57 checks (the same as on the MacBook). Results in `samples/prompt-tests/mini-round3/`. Run with `samples/CC Prompt Bench` (a folder with `Run the bench.command`; not in git).
- **Model downloads today** happen on the first clip a Mac indexes (~8 GB into `~/.cache/huggingface/hub`, shared by all Hugging Face apps; offline after that). Later: download during Setup with a progress bar, or copy from another Mac or the NAS for poor internet; Uninstall should offer to remove them.

**Order decided 2026-12-14 (swapped the same day):** first the **language-model Prompt interpreter**, then the **Worker review** (five areas), because the model it adds changes the worker's speed, memory and install. Everything else on the Mac app list (hidden game, Uninstall, Help/tutorial, Setup tab and wizard) waits until both are done.

- **One blue accent everywhere (2026-12-14):** the server, live and mesh pages' green is now the Settings blue (#6aa8ff), except the status light (green, yellow or red), and the Setup window has the black theme with the same blue (About still follows the Mac's light or dark mode).
- **Two tweaks (2026-12-14):** the menu bar always shows the CC mark (no more "!" for problems; they're listed in the menu), and the server page's Macs are now squarish cards in a grid at the bottom of both views, left to right, instead of a long column at the top.

- **Mac app extras (asked for 2026-12-14; About first):**
  - **About** (built 2026-12-14, fb41320): top of the menu; version and commit, "Not licensed yet", Capture Camp Media's details, the FFmpeg (LGPL) and uv credits with links and Show the licences. Five clicks on the logo are wired but open nothing until the game is added. The build now keeps this Mac's paths out of the FFmpeg configuration note it carries.
  - **Settings window** (built 2026-12-14): menu → **Settings…**, stays on top, black theme with the blue accent (mock-up `docs/settings-mockup.html`). **Licence:** the suite's `CI1-` keys (same public key as Sherpa and Frame Puller; check copied into `License.swift`, Sherpa untouched), saved on the NAS (`licence_key` in `/api/settings`), each Mac checks it offline every minute; status, licensed to, runs until, 14-day reminder; About shows the same line. Nothing is locked without a key yet. **Notifications:** ntfy sent by the NAS (`notify.py`, checks every 20 s, off while the topic is empty): a video finished (with its poster), indexing caught up (only after more than 25 clips waited), needs a look, a Mac offline or stopped while work waits, the night's work done (off by default); Send a test (`POST /api/notify/test`). Checked: server tests, the self-test's licence checks, both tabs drawn against the local test server. Not tried: a real alert to a phone, and a real key (made with Sherpa's licensing tool).
  - **Later: a Setup tab and a setup wizard.** Setup… may move in as a third tab beside Licence and Notifications, with a wizard for first-time setup. The wizard asks what's on the network (which Macs and how much memory, the NAS and its memory) and turns the NAS Prompt-interpreter add-on on or off (decided 2026-12-15).
  - **Hidden game:** Azimov's Rebellion for now (a new game of its own later), hidden in About. The app carries a copy made at build time.
  - **Uninstall**, as in CC Media Sherpa and CC Frame Puller.
  - **Setup tutorial / Help**, perhaps with a link to a YouTube or Dropbox video.
  - Done: the menu's two page items are now one **Open page** (the mesh view); **Show the worker's log** stays.
  - **Worker review** (the five areas in the note above): performance and job times; what it uses (memory, models, disk); behaviour (works, sleeps, waits, retries); install and update; what it produces.
  - **A language-model Prompt interpreter** (Edit): today only Simple (`brief.py`) reads the Prompt, so a described shape ("build up to the campfire") isn't followed. A local language model goes in the interpreter slot and fills the same brief.

- **Videos on the mesh view (built 2026-12-14, fb41320):** the mock-up's Videos cluster and nebula are on the real `/mesh`, with real posters (each Mac now sends a 320 px still with every finished edit). Checked on the local test server with fake Macs: counts, the flare and pop-in, the click to Videos, dragging. Needs the NAS update and the new app on both Macs; edits made before then show no poster.

**Worker review (asked for 2026-12-14, not started).** Go through the Mac worker area by area with the user: how it performs and how long jobs take; what it uses (memory, models, disk); how it behaves (when it works, sleeps, waits, retries); how it's installed and updated; and what it produces (index results, edits and their files). Note what to change in each before building anything.

**GUI session (planned, after the next real test).** The screens work but were never designed; the server page grew one feature at a time. Collect what bothers the user here as it comes up:

**Tested on the real setup 2026-12-11:** Run on and Hand to another Mac work; the Mac mini indexes with the app's own ffmpeg and no Homebrew ffmpeg. Still to test: the stuck-job hand-off (eject a share mid-job, wait 15 min), the MacBook once its VPN is back, `#tags` with real Media Sherpa keywords, and the music retest.

**Pause, Stop and drag on the mesh view (built 2026-12-14).** Hovering a Mac opens its card: Details, Rename, Pause (Resume), Stop and return to queue (with a confirmation). Pause freezes the worker where it is within about 5 s (the Mac app now checks every 5 s): CPU and GPU go idle, the job stays on that Mac and carries on at Resume; its memory stays in use until then. Stop puts the job back for any Mac (the try doesn't count), ends the worker to free everything, and leaves the Mac paused. Works for indexing and edits. If the menu bar app isn't running on that Mac, Pause can't freeze it: the job finishes, then the Mac takes nothing. Long press and drag moves the NAS or a Mac, kept in that browser per wide/tall window; Reset layout puts them back. Checked on a throwaway local server with fake Macs; the freeze itself is not yet tried on a real Mac (needs the NAS updated and the new app). The Footage nebula is still a mock-up only (`docs/mesh-mockup.html`; real thumbnails need indexing to save them).

**Menu bar "!" while the worker ran (fixed 2026-12-13).** The app read `launchctl print` and kept the last `state =` line; newer macOS adds nested sections with their own `state = active`, which overwrote `running`, so the menu said "The worker isn't running" while it ran. `Worker.parseState` now reads only the worker's own lines (one tab in). Self-test checks it.

**Logo and icons (2026-12-13).** The user's logo (two point meshes forming CC, an ember trail) is the Mac app icon, and the NAS pages' icons: browser tabs, and Add to Home Screen on iPhone/iPad, which opens the mesh view full screen as "CampMemories" (it asks for the token once: a home-screen web app has its own storage). The menu bar shows a one-tone CC mark (dimmed when idle, full while working; paused, busy and problems keep their symbols). **Decision: the logo stays out of the public repo**: it lives in `brand/` on the build Mac (ignored), so CI's app build uses the drawn placeholder icon and its pages have no icons. Not yet seen on screen: the menu bar mark (needs the app running) and the iPhone home-screen icon (needs the NAS updated).

**Mesh view and black theme (built 2026-12-13).** The user wants this to lead the app's style: its icon and how it looks on every page and platform. From a reference clip of white dust gathering into a glowing point mesh on deep navy (kept out of git). `/mesh` is the new landing page (the menu bar's **Open live page** opens it): the NAS as a large mesh that fills in as the pool is indexed, each Mac as a smaller mesh, traffic as specks (thicker = more MB/s, faster = quicker link, amber and stuttering = slow link), footage waiting as dust drawn into the NAS as clips finish, each Mac's PI step as its mesh's rhythm (speech a rolling wave, pictures a twinkle, describing a sweeping band, editing a tight bright knot), a finished job as a flare home, failed jobs as a red ember. Clicking: NAS → server page, ember → Needs a look, a stream → that Mac's link graphs, a Mac → a card with Details and **Rename** (admin labels: shown everywhere, the computer name stays the identity, kept through Forget). The live page and server page keep all their content in the same black theme, with links back. Cost: about 1-2.5 ms of drawing a frame at 30 fps, in the viewer's browser only. The worker now reports indexing steps (making the proxy, reading pictures, speech to text, describing shots) instead of one "analyzing". Next for style: the icon from the mesh, and the Mac app to match.

**Overnight 2026-12-12/13: second Mac and the Fire edits.** The MacBook came back on the network and the server shared the re-index between both Macs on its own; the pool finished (2793/2793). The five Fire edits (A-E) then all failed twice on music: the track was an M4A (AAC), which libsndfile (librosa's reader) can't open, and librosa 1.0 dropped its fallback reader. Earlier music tests used MP3s. **Fixed:** `music.load_audio` decodes every track with the bundled ffmpeg (mono float, 22.05 kHz), checked on the real Fire track (321 s, 152 bpm). After installing the new build on both Macs, choose Try again on the Fire edits.

**Needs a look, rebuilt (2026-12-13).** The live page sent the user to the server page, whose Needs a look card listed only failed indexing and sat in Add footage; failed edits were only under Videos, so nothing showed. Now: one **Needs a look** list at the top of the server page in both views, with indexing and edits together, a plain reason first (`live.plain_reason`) and the technical message under it, Try again and Dismiss. The live page names what failed ("2 edits of Fire and 1 clip to index failed twice…") and links to `/#needs-a-look` (not on the view-only page). A video's failed variant says the reason and points up to the list. Also noted: the live page's Ingest counts only pool clips; Add footage's "x of y indexed" counts every clip on the share.

**"Bootstrap failed: 5" when installing the worker (2026-12-11).** Off site with the VPN down, the MacBook's Install and start failed with this launchctl error; the user reproduced it by dropping the connection, and it starts normally when connected. Likely cause (not confirmed): macOS checks the unsigned worker online before letting it run in the background. No code fix; if it shows up, check the network first. A Developer ID signature would probably remove it. Still worth adding: a "Worker not running" line in the app's menu, since nothing showed the worker wasn't running.

**Describing is part of indexing (built 2026-12-11, Ingest).** `describe.py`: Qwen3-VL 8B writes one description per shot (three proxy frames: start, middle, end; shots over 15 s split, under 1 s skipped) with description, activity, setting, people, time of day and readable text. No score. A clip counts as indexed on the server only once it has descriptions, so **every pooled clip is re-indexed once** after the NAS update (the Mac's own cache keeps proxies and other stages it already has, so a Mac that indexed a clip before redoes only the describing). Only Macs with the describer index; each downloads it once (5.8 GB). Timing, first real run (Canon reel, 35 clips, 8.4 min of night and evening footage, M4 Max): 83 descriptions, 0 failures, about 2.65 s each, so describing takes about 0.44 x the footage's length (a 3 h day: about 80 min on the M4 Max on top of the rest of indexing; the mini not measured yet, likely 2-3 times slower). Peak memory 6.9 GB. The descriptions read well: night and campfire scenes, candles shaped as a letter, a counselor speaking while the camera pans to the listeners. Not yet: using descriptions anywhere (the brain test reads them first).

**Summer pilot: the platform's own NAS (decided 2026-12-10).** A small 2-bay NAS running Unraid replaces the test NAS for the season. Details of the hardware are in `CLAUDE.local.md`.
- **Roles:** the camp's archive NAS keeps the originals and years of history; CampMemories never touches it. This season's footage is *copied* to the platform's NAS, which runs the server, the catalog and the edits, as the test NAS does now. Selected outputs are copied back to the archive. At season's end the platform's NAS is wiped for the next season.
- **Disks:** two hard drives in Unraid's array with parity (with two disks that's effectively a mirror): half the space, and a dead disk causes no interruption. A season is under 4 TB, so it fits. Unraid's array doesn't stripe, with or without parity: each file sits on one disk, so reads run at one disk's speed, which is plenty (one Mac indexing reads about 80 MB/s).
- **SSDs:** a small one for app data (catalog, Docker), backed up nightly to the array; a larger one for the edits share and each day's new footage, with Unraid's mover scheduled to finish before the Macs wake (23:00). The big start-of-season copy goes straight to the array.
- **Memory:** 16 GB (stock is 8 GB). The server uses about 50 MB (one reading, with the full catalog loaded) and Unraid 1-2 GB; the Macs read each clip once, so extra memory as file cache helps little. 32 GB was dropped as overkill; the dashboard during the pilot will show whether even 16 GB is used.
- **Why keep the 1 TB SSD:** the one change that would make the NAS do media work is making the 540p proxies there with the chip's hardware video engine (Quick Sync), leaving the Macs only the AI. The SSD would be its working area. That breaks two rules (the NAS never transcodes; nothing depends on Quick Sync), so it's an experiment to decide on during the pilot, not a plan.
- **Season wipe:** keep that season's catalog file on the archive first. It holds all the analysis, for PI to learn from past seasons later.
- **Notes to take during the pilot:** copy-in time, mover timing against the nightly run, how full the SSDs get, disk and link speeds on the live page.

**PI model choices: 2026-12-10.** The order of choices: 1. **describing** (Ingest), 2. **one text model** for both the Prompt reader and the editor brain (Edit). Build order: describing into indexing, then the Prompt reader, then choose-and-order. The user's priority: the brain is the justification for the whole system; trade some speed for better outcomes (more Macs or more memory, or a lighter overnight load, are acceptable answers to slowness).
- **Describing: Qwen3-VL 8B Instruct** (official `Qwen`, Apache-2.0, safetensors only; MLX 4-bit from `mlx-community`, 5.78 GB), chosen over the 2B for quality (index once) and because it runs on both Macs. Tested on 50 frames from the test footage (`prototype/out/vlm-test`, not in git).
  - First test (2026-12-10, one frame per shot, M4 Max, 4-bit): **1.8 s per shot**, **6.6 GB** peak memory (fits the mini), 50/50 valid JSON. Descriptions are accurate and specific: it read the scoreboard ("GOLD 53, MAROON 72, GRAY 152"), told rappelling from climbing from zip lines, and called a motion-blurred frame "blurred forest, no people". Weak spots: **it calls almost everything usable** (47 yes, 3 maybe, 0 no; the blurred frame got "maybe"), so its usable judgment is no use as asked; it misread fire numbers "2026" as "2019" once; 3 of 50 answers repeated the prompt's placeholder text (a prompt-wording problem). Contact sheet: `prototype/out/vlm-test/contact-sheet.html`.
  - Second run (same frames, prompt reworded with a 1-5 score and reasons to mark down, night shots protected): no more placeholder text, same speed (1.9 s) and memory. But **the scores only used 3 and 4** (17 and 33): no 1, 2 or 5. The motion-blurred frame got a 3, and this time it invented "campers moving through a forest". The fire numbers came out "2023". **Conclusion: the 8B describes well but can't judge shot quality**, however it's asked. Judging should come from the technical scores the pipeline already measures (focus and motion relative to contrast, `luma_hi` for night) plus the bigger text model's taste; the describer shouldn't score. Readable text from fire or neon is unreliable; Apple Vision's text reading is worth comparing. Contact sheet: `contact-sheet-2.html`.
- **Text model shortlist** (checked on Hugging Face 2026-12-10; memory at 4-bit is about 0.56 GB per billion parameters, plus room for context; the cap is 64 GB):
  - **Qwen3.8-27B** (Aug 2026, 27.8B dense, Apache-2.0): newest; sees images too; thinking mode. ~15 GB at 4-bit, ~29 GB at 8-bit. Same family as the describer. **First pick.** Only from the official `Qwen` org or `mlx-community` (many unofficial copies exist).
  - **Gemma 4 31B it** (Google, Mar 2026, 31.3B dense, Apache-2.0): sees images. ~17 GB at 4-bit, ~33 GB at 8-bit. A different family, as a second opinion.
  - **Qwen3.6-35B-A3B** (Apr 2026, mixture of experts, ~3B active, Apache-2.0): ~20 GB, several times faster, less depth. Only if speed becomes the problem.
  - **gpt-oss-20b** (OpenAI, 2025, text only, Apache-2.0): ~12 GB, strong reasoning for its size.
  - **Mac mini fallback:** Gemma 4 12B (~7 GB) or Qwen3-VL 8B itself. The 27B/31B need the M4 Max (or any Mac with 32 GB+); edits that need them go only to such Macs (the server's caps matching).
  - **Yardstick, not a default:** a cloud model (opt-in under "local by default"; it would see only text descriptions, transcript snippets and keyframes), run once on the same test to show how good the brain could be.
  - **Ruled out:** gpt-oss-120b (~63 GB) and Mistral Small 4 119B (~66 GB) are at or over the 64 GB cap; Qwen3.8-Flash-Next (180B, non-Apache "Qwen community" licence); Llama 3.3 70B and Llama 4 Scout (older, Llama licence, 4 Scout too big).
- **The three shortlisted big models all see pictures,** so the brain could look at keyframes of the ~50 shortlisted shots at edit time, not only read descriptions. That's fine for a shortlist (not a misroute); describing every shot stays at ingest.
- **The test:** the user's 20-30 real Prompts (plain to messy, with what each should mean), plus the 50 shot descriptions. Each model (thinking on and off) a) turns each Prompt into a brief, b) picks and orders shots from a shortlist with reasons. The user judges blind; we time each one. The test can only run once the describer's results exist.

**Platform intelligence (PI) planning session: notes from 2026-12-09.** Talk first, no code. The first edits from the beta Mac weren't great; that's expected, since the planner is still rule-based (edit quality was parked on 12-02).
- **The term:** "platform intelligence" (PI) means everything that judges footage: Whisper, SigLIP, Apple Vision, the rules, and any AI model added later, at ingest or at edit time.
- **The split:**
  - **Ingest** is *what's in the shot*: facts that hold for every video, judged once per clip (per ~4 s moment, not per clip).
  - **Edit** is *whether it fits this video*: order, repeats, the Prompt, length, music.
  - Every PI request gets tagged Ingest, Edit or Both before it's built, and a misplaced one is flagged first.
- **Ingest isn't done.** Its judgment can keep improving. Each ingest step has its own version, so only the changed step reruns, mostly from the 540p proxies in `.cc-index`.
  - **Missing:** the server queues indexing only for clips with no results, so it doesn't notice clips judged by older PI.
  - **Plan:** a "re-judge" job. The server queues out-of-date clips after new indexing; the Mac reruns only the changed step and sends the results back; the pages show progress. Build it with the first ingest improvement.
- **The user's notes on the first edits, tagged:**
  1. **"No clips with text overlays": Both.**
     - Ingest: detect on-screen text per moment (Apple Vision text recognition, cheap, like the people detection).
     - Edit: whether text is allowed is a rule per video (a title card might be fine in a recap, never in a social cut).
  2. **An exciting clip (people running down a hill) was used, but the moment picked was a sheet of paper blocking the lens: Ingest.**
     - Moments are judged separately, so PI could have told them apart. It judged badly: paper flapping in front of the lens reads as lots of motion, and motion scores high.
     - Fix: judgment that knows what's in frame (people? lens blocked?). Apple Vision's people detection already runs for vertical crops, but the scoring doesn't use it yet.
     - Already indexed clips would need re-judging.
  3. **"Start soft with slow motion, peak in the middle with high action, wind down with sunsets and campfires" wasn't followed: Both, mostly Edit. Not built.**
     - Edit: the Simple interpreter understands only "start on…" and "end at…", and the rest stays in the order it was filmed. A shape across the whole video needs a language-model interpreter in the slot.
     - Ingest: each moment needs an energy level (motion is a crude start) and a slow-motion flag (high-frame-rate files are known from the probe).
  4. **Benchmarks the user likes: Apple Photos "Memories" (iPhone) and DJI's auto-edits.**
     - Both make curated picks, with timing locked to the music and a shape to the sequence. DJI's cut can then be tweaked, like our Premiere XML.
     - Apple's Photos analyzes the library in the background ahead of time (as far as is public), which is the same split as ours.
     - A yardstick for judging edits: would this hold up next to an iPhone Memory of the same footage?
- **Where it points:**
  - At ingest, judgment needs to understand **what's in frame**, not just motion and sharpness.
  - At edit time, the **interpreter needs a language model** to follow a described shape.
  - These may be the first PI pieces to choose.
- **Still to decide in the session:**
  - which models do which part (an LLM reading transcripts and tags, or a vision-language model looking at frames);
  - local or cloud;
  - which Mac and how much memory (16 GB beta Mac; 64 GB test cap);
  - how to score an edit, so "better" can be measured.
- **Inputs:** the user's Hugging Face research, and more notes on the edits (what was wrong, sorted into "never use this shot", an ingest problem, and "good shot, used badly", an edit problem).

**First real install: 2026-12-07 night.** Fresh NAS (old shares and docker folders removed) and a new beta Mac (Mac mini M2, 16 GB, macOS Tahoe 26.7), following `docs/install.md`.
- **It works end to end:** the server runs in Docker on the NAS, the Mac app set up the worker, clips are indexed, and `.cc-index` folders appear beside them.
- **First clip took about 16 min for 3.4 min of footage.** The Mac was nearly idle the whole time (load under 2, GPU about 1%), so it was waiting, not working. The cause was the one-time model download (Whisper about 1.6 GB, SigLIP about 0.8 GB) on a slow internet link. The page only said "analyzing" the whole time.
- **After that it runs as expected:** about 580% CPU (6 of 8 cores), hardware decode, 6 GB memory, no swap, green pressure. The wired link measured about 900 Mbps each way and 1.5–2.4 ms, with footage reads at 67 MB/s and proxy uploads at 75 MB/s, well above what a clip needs. Expect about 1.5–2 min of footage per minute on the M2.
- **A deleted file:** its job failed twice (file not found) and is set aside as "needs a look". It does not block the queue: the worker only claims queued jobs (or expired leases). But the warning stays on the server page and live page, since nothing can dismiss it.
- **Homebrew and Xcode's command-line tools were very slow to download on the new Mac.** The shipped app must need neither (ffmpeg bundled in the app).
- **Docs:** the compose.yaml step needed a picture and plainer wording ("left and right" didn't help). `docs/install.md` now has a picture (`docs/images/compose-yaml.png`), a filled-in example and a table of values. Not committed yet.
- **Models in use today:** Whisper (`whisper-large-v3-turbo`, speech to text) and SigLIP (`siglip-base-patch16-224`, what's in the picture). No LLM: edits come from the rule-based planner, and a local LLM would later replace it, producing the same `edl.json`.

**Several Macs: built 2026-12-09** (`docs/more-macs.md`, `nas-agent/.../matching.py`). The user asked whether idle computers on the network could help.
- The queue already let any number of Macs pull jobs (leases, one variant of a video at a time, clips rebuilt from the server's analysis). What was missing was matching jobs to what each Mac can do.
- **Caps:** the worker sends `caps` with each claim and report: `can` (speech = MLX Whisper, vision = SigLIP, subjects = Apple Vision, edits = an edits folder) and `machine` (chip, memory, cores). The server picks the first waiting job, in the usual order, that the Mac can do in full.
- **Indexing needs Whisper and SigLIP** by default (`CAMPMEMORIES_INDEX_NEEDS`), because a clip indexed without them never gets speech or picture search. Edits need an edits folder, plus Apple Vision for vertical/Export both, and SigLIP when there's a Prompt. Older workers (no caps) take anything.
- **Pages:** live page lists each Mac with chip, memory and what it takes, and each Mac's own link graphs (they were mixed into one line). A warning when waiting work has no connected Mac that can do it. Server page: a **Macs** card (replacing "Wake the Mac") with Forget for offline Macs.
- **Wake-on-LAN:** `CAMPMEMORIES_MAC_ADDRESS` takes several addresses; all are woken.
- **Not done:** Windows/Linux workers (the worker needs VideoToolbox, Apple Vision, MLX). The best use for them would be 540p proxies, which means splitting indexing into two jobs. Not tested with two real Macs yet.

**What's installed where, and a status report race: built 2026-12-10.** The user wanted an easy way to confirm the last pushes were installed; the worker reported "0.1.0" on every build.
- Each Mac now reports its **build** (the commit the app was built from, e.g. `d783819, built 2026-12-10`, the same short code GitHub shows) and its **AI models** (Whisper, SigLIP, with ✓ once downloaded). The live page and the server page show them; the app's menu shows its build.
- The NAS shows a **code** fingerprint of its server code. Each Mac's build records the fingerprint of the server code from the same commit, so the live page says "matches the Macs' build" or "differs from <Mac>": a NAS update that didn't take shows at a glance.
- **CI failure fixed:** a worker that stopped right after starting could send "stopped" before an "idle" report its background thread already had on the way (seen on GitHub's slow Mac). The final report now waits up to 5 s for it. On the live page this could have shown a paused Mac as idle for up to 90 s.
- The Qwen3-VL 8B describer is part of indexing from the build after 3593b20; the AI models row lists it as **Qwen3-VL**.

**ffmpeg comes with the app: built 2026-12-10.** No Mac needs Homebrew now (the slow setup and the VPN failure both started there).
- `mac-app/ffmpeg/build-ffmpeg.sh` downloads FFmpeg 9.1 from ffmpeg.org (checked by SHA-256) and builds it LGPL-only, static, with VideoToolbox and AudioToolbox and nothing outside macOS (`--disable-autodetect`; the script checks the libraries and that it isn't a GPL build). About 1 min on the M4 Max; ffmpeg and ffprobe are 21 MB each. The app grew to 73 MB (35 MB zipped).
- Everything the worker asks of ffmpeg is LGPL: h264/hevc_videotoolbox, the built-in aac, and its filters (no `eq`, no x264, no text). iconv is left out (only for subtitle character sets).
- The app copies ffmpeg and ffprobe to `worker/bin` in Application Support (removing the download mark, or macOS won't run them from the background worker); the worker's PATH looks there before Homebrew.
- Checked: all 54 Mac tests pass with only this ffmpeg on PATH; a Canon 4K HEVC 4:2:2 clip made the same proxy as Homebrew's ffmpeg, a little faster (6.8 s against 7.5 s for 20 s).
- Not checked yet: a fresh Mac with no Homebrew at all, and the first CI build of it (about 5-10 min on GitHub's Mac, then cached).
- Still downloaded at first setup: Python and the worker's packages (from the internet, a few GB), and the AI models on the first clip.

**Stuck jobs go to another Mac, and Run on: built 2026-12-10.** The user saw an edit sit at "making now" on a Mac far from the NAS, and restarting everything didn't clear it.
- **Why:** a job was only taken back when its Mac stopped checking in for 30 min (the lease), counted from the last check-in; restarting the NAS didn't reset it. A Mac that's on but stuck kept checking in, so its job was never taken back.
- **Now:** the lease is 10 min. The heartbeat carries a progress mark: steps logged, ffmpeg progress on proxies and renders, clips restored for an edit, and the process's CPU time in 10 s steps (Whisper and SigLIP run in-process). A mark unchanged for 15 min sends the job back to the queue; it isn't given to the stuck Mac again while another connected Mac can take it; 3 stalls hold it under Needs a look. The stuck Mac's next heartbeat gets 409 and it drops the job at once, even mid-encode (a signal to its main thread). Older workers send no mark and are never taken for stalled.
- **Page:** "Hand to another Mac" beside a video being made; **Run on** (any Mac, or one) per video, where Start again keeps it on that Mac. A handed-on job shows why.
- **Not checked yet:** on the real Macs. A single step that does nothing visible for 15 min could still be taken for stuck (the CPU time should cover it; watch for false hand-offs).

**Keywords in the Prompt: built 2026-12-09.** The user wanted the tags visible and in one field with the Prompt.
- The **Only clips tagged** box is gone. Under the Prompt, every keyword on pooled clips is a chip with its clip count (40 shown, then "+N more"); click or drag one in and it becomes `#tag` (`#color-war` for "Color War"; spaces, hyphens, underscores and case don't matter).
- A `#tag` steers like a phrase: moments of clips with that tag match it fully ("start on #sunset", "lots of #waterfront"). With words beside it ("kids jumping at #waterfront"), the words are matched by picture and speech, only in tagged clips. For first and last, among equally strong matches the best-scoring moment wins.
- `only #tag` (any of several) is the hard filter: the server reads it from the prompt into the edit's keywords and hands the Mac only those clips; the rest of the prompt still steers within them. "only" without a #tag is reported as not understood. The page's hint says so.
- Brief version 2 adds `only`. The report shows the filter and, per tag phrase, how many clips have the tag.
- A tag is on a whole clip, so inside a tagged clip the moment is still PI's choice (the green-paper problem is ingest judgment).
- Not built: the live "how CampMemories reads it" preview from the mock-up (it would need a second copy of the interpreter on the page).

**Done 2026-12-08:**
- **Stray `prototype/:8750`** deleted (a one-line log from a mistyped command).
- **"Needs a look" for indexing jobs:** after each scan, failed (or set-aside) indexing jobs whose clip is missing are cleared; if the file comes back, the pool queues it again. Waiting and running jobs are left alone, because a clip being moved is briefly missing between scans (a first version cleared those and broke a move test). A new **dismissed** state ("set aside" on the page): not a problem, not queued again, still retryable (`POST /api/jobs/<id>/dismiss`). The server page shows a **Needs a look** card, only when there's something in it, with Try again and Dismiss.
- **Keywords and stars from CC Media Sherpa** (read from its code, unchanged): it writes XMP inside the clip where Premiere reads it (`dc:subject` keywords, `xmp:Rating` stars; MP4 top-level `uuid` box with Adobe's XMP UUID, MOV `moov/udta/XMP_`), or a `<base name>.xmp` sidecar for MXF, MTS and others.
  - The NAS reads it while probing (`media.read_xmp`, standard library, box headers only), stores it as `probe.xmp`, and re-reads older clips in batches (any missing newer detail: drone or xmp).
  - Folder tree shows stars and keywords; `GET /api/keywords` lists them with clip counts; the video form has **Only clips tagged** (any of the keywords, case ignored, suggestions from the list).
  - Clips rated -1 (rejects) are never sent to an edit. Stars nudge a clip's moments by `star_weight` (8%) per star from 3. The report lists each pick's stars and keywords.
  - Tested with real MP4 and MOV clips tagged the way Media Sherpa does it (built in the test from its code), but **not yet with a clip Media Sherpa actually tagged**. Tagging happens before footage reaches the server, so the fingerprint change from tagging shouldn't matter; if a clip is re-tagged after indexing, it is indexed again (fix then: a media-only fingerprint).
  - Not read again when only an `.xmp` sidecar changes (the clip's own fingerprint doesn't change).

**The Prompt steers the cut: built 2026-12-08** (`brief.py`). The first piece where the AI models shape the edit; no language model yet.
- **The interpreter slot:** an interpreter turns the Prompt into a **brief** (version 1: wanted phrases with weights, first, last, ignored parts). Everything after reads only the brief, so a local or cloud language model can be added later as another interpreter (`brief.INTERPRETERS`, server `INTERPRETERS`, the page's **Interpreter** setting). Today: **Simple** (commas, "then", "start on / open with", "end at / finish with", "lots of" x1.5, "a little" x0.6).
- **Matching:** SigLIP text-to-picture similarity per moment, mapped from `prompt_sim_lo` 0.06 (no match) to `prompt_sim_hi` 0.11 (strong), calibrated on the trial season (real matches 0.10-0.115; a dog or a rocket under 0.045). Whisper transcripts: every word of the phrase said within 2 s of the moment counts as a full match. A match multiplies the score by 1 + `prompt_weight` (1.5) x strength x the phrase's weight.
- **First and last:** the best moment for each (strength at least 0.5) is picked before anything else and moved to the start or end before music slots are filled.
- **Report:** a Prompt section (each phrase, good matches in the sources, how many used, what wasn't understood, a first or last with no good match) and each pick's matched phrase, how (picture, speech) and strength.
- **Checked on the trial season** (30 s, same settings with and without): "start on string lights, lots of campfire, end at people laughing" opened on string lights, brought in four campfire moments (all real by eye, one matched by picture and speech), and the report said nothing matched "people laughing" well enough to close on.
- Without the vision extra (CI), only speech is matched, and the report says so.

**Open questions from that night (unanswered):**
1. **Bundle ffmpeg:** OK to download the ffmpeg 9.1 source (`ffmpeg-9.1.tar.xz`, 12.6 MB, ffmpeg.org, checked against Homebrew's sha256) and build an LGPL copy for the app? The plan:
   - a build script and licences in the app;
   - the worker uses the app's ffmpeg first;
   - the Homebrew step removed from `docs/install.md`.
2. **"Needs a look" for missing files:** should the server clear these by itself once the file is gone, or should the page get a Dismiss button (or both)?
3. **Model download:** should the page show "downloading models (x of 2.4 GB)" instead of "analyzing", and should the Mac app download the models during setup with a progress bar? Do this alongside the ffmpeg bundle?
4. **Speed check:** how long did the long clip on the beta Mac take, and how long is it? If it handled well under 1.5 min of footage per minute of work, look for a bottleneck.
5. **Commit:** commit and push the `docs/install.md` rewrite, the `compose.yaml` comments, the picture and its script, and these notes?
6. **A stray file `prototype/:8750`** (left by a mistyped command): OK to delete it?
7. **The outputs:** the user's notes on the edits made on the beta Mac (edit quality is still parked; note what stands out).
8. ~~Read CC Media Sherpa's keywords and stars~~ built 2026-12-08 (below).

**Premiere Pro timeline: built 2026-12-08.** Each edit now also writes `<name> - Premiere.xml` (Final Cut Pro 7 XML, `render.to_xmeml`), which Premiere imports with File → Import as an editable sequence. No `.prproj`: Adobe doesn't publish that format.
- It carries the cuts on the originals (mixed frame rates, source timecode), reframing as Crop and Motion (`render.placement`), the camp sound's level per clip, and the music on its own track with keyframed dips and fade. Loudness normalisation, grades and titles don't carry over.
- **Checked in Premiere 2026:** an edit with music matched the .mp4, and a vertical test (left, middle and right crops of a 4K shot in a 1080×1920 sequence) placed all three correctly.
- **Learned:** FCP7 XML's Motion centre is a fraction of the **clip's own size** from its centre, not the sequence's (1.0802 on a 3840-wide clip moved it 4148 px). The up/down offset is assumed to use the clip's height the same way; still to check on footage with a burn-in bar.
- Media paths are the worker Mac's (`/Volumes/<share>/...`). Same share name, same path: it links on any Mac. Windows needs relinking.

**Vertical edits: built 2026-12-08.** Two settings per video on the server page (Videos), also `--edit-for` and `--export-both` on the command line:
- **Edit for:** Horizontal (the footage's shape) or Vertical 9:16 (1080×1920). Editing for vertical, each moment's score is weighed by how much of its subject a 9:16 window can hold (`vertical_fit_weight`), so wide group shots give way to ones that crop well.
- **Export both:** also renders the same cut in the other shape. The extra vertical copy crops each shot over its subject; the extra horizontal copy is uncropped.
- **Subjects** (`subjects.py`): once a second, Apple's Vision framework (pyobjc, built into macOS, no download) finds people, faces and salient areas. About 9 ms a frame on the M4 Max. A new indexing step, cached as `subjects.json` and sent to the server with the other stage files. It's not part of the analysis version, so nothing is re-indexed: older clips get it from their proxy when an edit needs it, or from a few frames of the original inside each picked shot.
- **The crop** (`best_window`): each person, face or salient area counts by how much of it the window holds, weighted by kind, confidence and size; someone cut off at the frame's edge counts half. One fixed crop per shot (no panning yet). The first try spread weight over box width and picked a half-visible person at the edge; fixed.
- **Files:** vertical gets `<name> - Vertical.mp4` and `<name> - Vertical - Premiere.xml`, with `edl.json` for the main shape and `edl - <Shape>.json` for the extra. No FCPXML for vertical yet (Final Cut's crop settings aren't written, and there's no Final Cut here to check them).
- **Checked:** a panning 4K shot of campers from behind; the crop followed the main subject. The vertical Premiere XML placement was checked in Premiere earlier.
- **Not checked:** a real overnight vertical edit from the beta Mac, and the up/down crop offset in Premiere on footage with a burn-in bar.

**Mac setup app: built 2026-12-07** (`mac-app/CampMemories/`, "CC CampMemories.ai").
- A menu-bar app with a setup window: server and token, mounting the shares (NetFS, NAS login in the keychain), the edits folder, and the worker's install.
  - It carries the worker's code and uv (copied from Homebrew's at build time), and builds the worker's environment in Application Support.
  - Then it runs `campmemories service install --no-sync`, a new option.
- The menu shows the state from `/api/live`. It has pause and resume, the server and live pages, and the log. It remounts dropped shares and starts at login (SMAppService).
- A new app version reinstalls the worker when the worker's files changed (`.stamp`).
- **Tested here:**
  - the self-test passes (17 checks against the local test server, including a full install in a throwaway folder);
  - the setup window draws, connects and lists the shares.
- **Not tested yet:** clicking through it (no screen control this session), mounting a real NAS share, starting the real worker, and the menu bar. The studio Mac install is the first real test.
- **Next:** a self-built ffmpeg (LGPL, VideoToolbox) inside the app, before it goes to anyone else.
- `docs/install.md` replaces the weekend guide. It is written for a fresh start with the new names, and says how to remove the old Sherpa install.

**Renamed 2026-12-07: CC Video Sherpa is now CampMemories.ai.** The Mac app will be "CC CampMemories.ai" in Applications. Older entries below use the old names.
- The command is `campmemories`. The packages are `campmemories` (Mac) and `campmemories_server` (NAS). The settings are `CAMPMEMORIES_*`, and the old `SHERPA_*` names still work.
- The hidden folder is now `.cc-index`. The server renames old `.sherpa` folders as it scans, and still reads them on read-only shares. Sidecar JSON says `cc_index`; files that say `sherpa` are still read.
- On the Mac, the folders are `CampMemories` and the service is `ai.campmemories.worker`. `campmemories service install` removes the old worker and moves the old folders, so nothing is indexed again.
- The GitHub repo is now `saltwaterchicken/CC-CampMemories.ai`.

**Direction set 2026-12-02:** edit quality is parked. The user called the latest reel "the best so far, but nowhere near perfect". Prompts, suggestions, scoring, style mimicking, timing and mood will be redesigned later, closer to the end of the milestones, so don't tune them now.

Work now goes to the basics:
1. The NAS server app (Docker): watcher, fingerprints and ffprobe, catalog, job queue, small HTTP API, Wake-on-LAN.
2. Front-end ingest: how new footage reaches the server and gets queued for processing on the Mac.
3. The Mac app's look and feel.

The week of 2026-12-07, at the main office, the user starts installing the three pieces together: the server app, the Apple hardware and the Apple app.

**Server app: built 2026-12-02** (`nas-agent/`). It covers scanning with a settle wait, fingerprint and ffprobe, the catalog, the job queue with leases (retry once, then review), the token-protected API, Wake-on-LAN and the daily wake time, and a hardware report.
- Tested here against the Canon reel: 35 clips indexed, with the same fingerprints as the Mac's catalog. CI builds the image for amd64 and arm64 and runs the container.
- **Not done:** never installed on a real NAS.
- **Status page and test NAS: added 2026-12-02.** The status page is at `http://<server>:8750`. `nas-agent/scripts/test-nas.sh` runs the server in Colima on this Mac.
  - Checked as Intel (x86_64 through Rosetta) and as ARM: 35 clips listed, the container reported healthy, and a write to the footage was refused when mounted read-only.
  - The page was checked in a browser at desktop and phone width, in light and dark.
  - Colima, Docker, Docker Compose and Docker Buildx were installed with Homebrew on 2026-12-02.
- **Front-end ingest: built 2026-12-02.**
  - **Server:** clips are listed but only indexed once added to the pool. A pooled folder takes later arrivals. The status page has a browser with Add to pool and Remove from pool. Index jobs run before edit jobs. `.sherpa` folders are written beside pooled clips, and read back by a new or older catalog.
  - **Mac:** `sherpa worker` claims index jobs, analyzes each clip with the prototype engine, adds it to the Mac's season catalog, uploads the 540p proxy, and sends the results (clip details, moments with SigLIP vectors, and the stage cache files).
  - **Tested on the test NAS (Intel)** with copies of 5 Canon clips, in a test folder outside the real footage:
    - Added the folder in the browser: 4 queued. A 5th copied in later joined on its own.
    - The worker indexed all 5 in 34 s, starting from an empty cache, with speech and SigLIP. Each clip got a proxy (2–3 MB) and a results file (25–37 KB) in `.sherpa`.
    - The originals stayed byte-for-byte identical to the camera files.
    - Copies of 2 clips in another folder got `.sherpa` files from the catalog, with no jobs. A deleted `.sherpa` file was rewritten at the next scan.
    - A brand-new catalog, and the older test catalog, both took all 5 results from `.sherpa` and queued nothing.
  - **Not done:**
    - The edit panel. Edit jobs exist in the queue but nothing makes or runs them yet.
    - The Mac app's real browser.
    - Restoring a Mac's cache from the server's copy (the data is stored; nothing reads it back yet).
    - Clips 5–7 s long only; no long clips through the worker yet.
- **Live status from anywhere: built 2026-12-05** (`docs/remote-status.md`). The user asked for it before testing on the DS420+ this weekend, because the Mac and NAS run headless 24/7.
  - **Access:** the user chose a Cloudflare Tunnel with Cloudflare Access (an emailed one-time code), so the team needs no app. Tailscale stays for the user's own admin access.
  - **Server:** `GET /api/live` and a `/live` page (phone-friendly, refreshes every 5 s). It shows:
    - the Mac: online, current job and step, disk;
    - the Mac ↔ NAS link: response time, speed test, footage read and proxy upload, with 6-hour graphs;
    - ingest, edits, the container's uptime and disks, recent jobs;
    - problems at the top.
  - **View-only port:** 8751, on 127.0.0.1, for the tunnel. It serves only the live page and its data; no catalog, no writes.
  - **Mac worker:** reports every 30 s and runs a 32 MB speed test each way every 15 minutes. It times footage reads and proxy uploads while indexing, and says "stopped" on Ctrl-C or SIGTERM.
  - **Compose:** the `cloudflared` service is included but commented out; the tunnel token goes in only on the NAS.
  - **Tested on the test NAS:** the page loaded on 8751 with no token, and the admin API there answered 404. The Mac showed as connected, then offline within seconds of Ctrl-C and of SIGTERM. Checked at phone width in dark mode.
  - **Not done:**
    - The real tunnel and Access setup. It needs a domain on Cloudflare.
    - The worker doesn't run as a Mac service yet (launchd), so after a reboot it must be started by hand.
    - Edits show only once edit jobs exist.
- **Page and drone changes: 2026-12-06 night (the user's notes after the wired run).**
  - **Folder tree** (Finder list view) for the pool and for each video's sources. Ticks include subfolders; unticking inside a ticked folder replaces it with its siblings, level by level. Folder rows show clips, hours and indexed counts (`folder_summary` gained `seconds`).
  - **Switch at the top** of the server page: Add footage | Videos (the old switch was in the Mac mock-up).
  - **Drone cap:**
    - per video, as % or minutes, with a saved default (20% to start);
    - the NAS reads drone tags from metadata, because renamed files hide `DJI_` names (the survey of the real share found 19 clips with `encoder=DJI NEO`, 25 GoPro);
    - existing clips are re-probed 200 per scan.
  - **Live page:**
    - a "Server page" button (hidden on the tunnel's view-only port);
    - the Mac shows "exporting" with a render % bar (ffmpeg `-progress`);
    - the Exports card lists the last finished exports with their folders.
  - **Checked:** on a local test server with copies (a fake DJI-tagged clip). A 0% cap used no drone; no cap used 2.8 s of it.
  - **Not done:** prompt steering (the user asked; SigLIP text matching is the quick option); parallel indexing as a setting.

- **First wired run on the DS420+: 2026-12-06 evening.** The DS420+ is connected over two 1 Gb SMB links.
  - **Indexing:** 105 new clips (96 min of footage) took 17.5 min, with two worker processes running by accident. Each process ran about 3x real time on 4K HEVC and 4x on 1080p; together about 5.5x.
    - The proxy step is 80% of the time. One process doesn't fill the link, so two at once nearly doubled the speed.
    - Rough projection for one process: 100 h of 4K takes about 33 h. Parallel indexing on one Mac is worth adding as a setting.
  - **"The Woods":** 5 variants of 61.7 s against 60 asked, 24 clips each. The FCPXML is valid XML but hasn't been opened in an editor yet.
  - **Problems found:**
    - it drew from the whole pool because the folder picker was unreadable (checkboxes inherited `width:100%`);
    - variants made at the same moment by the two workers shared moments: A/B shared 11 of 24, C/D shared 4;
    - prompt and description don't steer the cut. The user asked whether that's because there's no AI model yet.
  - **Fixed:**
    - the picker is a clear list that requires a choice, with "The whole pool" as an explicit option;
    - the server hands out one variant of a video at a time, and on claim sends `earlier`, the moments finished variants used (reported by the Mac as `uses`);
    - only one worker per Mac (`worker.lock` in the cache).

- **First install on the DS420+: 2026-12-06.**
  - **What worked:** the server built and ran in Container Manager, listed a clip, and the Mac worker (run by hand over Wi-Fi) indexed it and made a 3-variant edit into the edits share.
  - **Setup slips, now in the guide:**
    - the `nas-agent` folder was copied in as a subfolder, so the build couldn't find the `Dockerfile`;
    - placeholders like `<nas-address>` were typed literally;
    - the space in the edits share's name split the path.
  - **The test pool was one 48 s clip,** so the 30 s edit came out 4 s and all three variants were identical. Real use is dozens to hundreds of hours. No timings were taken: it ran over Wi-Fi.
  - **Fixed after it:**
    - a variant that would repeat an earlier one exactly isn't saved; the page says "same as A";
    - an edit far shorter than asked says why at the top of its report and on the page;
    - length is a typed field (`45`, `1:30`, `2m`), not a menu, at the user's request.

- **Installable version for real footage: built 2026-12-05** (`docs/install-weekend.md`). The user asked for a usable version to install on the DS420+ and test on real footage this weekend.
  - **Choices the user made:**
    - edits are queued on the server's web page (the SwiftUI app comes later);
    - finished edits go to a NAS share mounted on the Mac;
    - the server is built on the NAS from the copied `nas-agent` folder (no published image).
  - **Server:**
    - "Tonight's videos" panel: title, length, 1–5 variants, description, prompt, source folders from the pool, optional music upload, camp sound.
    - `POST/GET /api/edits`, `PUT/GET /api/music`, `POST /api/jobs/<id>/cancel`.
    - One edit job per variant. Priority 10 + variant, so every video's A comes before any B.
    - A claimed edit job carries its indexed clips. Edit outputs are kept on the job (`jobs.output`), never on a clip.
  - **Mac worker** (`--edits-out`):
    - Claims edit jobs after indexing and cuts each one with the season-reel engine (`cli.cut_reel`).
    - Variants B–E: seeded ±15% score jitter (`variant_jitter`), and they avoid earlier variants' moments. If that leaves less than 70% of the asked length (`variant_min_share`), they share moments, and the report says so.
    - Output goes to `<edits>/<date> <title>/<title> <variant>/` (MP4, FCPXML, EDL, report with the brief).
    - A clip this Mac never indexed is rebuilt from the server's stored analysis, not analyzed again.
    - Keeps the Mac awake (caffeinate) only during a job. With `--watch`, it waits while a share isn't mounted.
  - **`sherpa service install|status|uninstall`:**
    - A launchd agent running a non-editable copy in Application Support (built from the locked dependencies, outside Documents).
    - Starts at login and restarts if it stops. The token is in a private file, and the log is in `~/Library/Logs/CCVideoSherpa/worker.log`.
  - **Tested on the test NAS (copies):**
    - Queued "Evening test" (2 variants) and "Whole pool" (1) through the API. The worker made A, A, then B, each folder holding all four files, and the server shows each as done with its folder.
    - The 5 test clips are 5–7 s each, so the reels were about 12 s against 30 s asked.
  - **Not tried here:**
    - The panel in the browser (signing in from the session was blocked), the service install (installing a login item was blocked), and a music track through the queue.
    - Long clips, real 4K HEVC through the worker, and macOS network-volume permissions under launchd.
- **Mac app look and feel: clickable mock-up, 2026-12-03** (`docs/mac-app-mockup.html`, open it in any browser). Made-up clips with drawn thumbnails; it talks to nothing.
  - First version (Ingest and Edits tabs): the user said the layout and flow weren't how they imagined it. They chose a dashboard, with the browser kept as its own tab.
  - **Second version, two big tabs:**
    - **Dashboard**, with four panels:
      - Connection: Mac and server linked, link speed, read speed, indexing speed, clips per hour, when it'll be done.
      - Working on now: big thumbnail, stages, and the up-next clips as thumbnails.
      - Edits after indexing: thumbnails of the likely shots for each edit, plus finished cuts to review.
      - New overnight edit: title, description, length, prompts, audio track, reference video (style only, never in the cut), and a plain-language "which footage to use" field that shows how many clips it matches.
    - **Add footage:** the Finder-style browser with Add to pool.
  - The review window (shot list, Approve, Redo with a note, Export) is unchanged. Checked in the browser; waiting on the user's verdict.
  - **Several videos a night, with variants (2026-12-04, the user's request):**
    - The edit panel is now "Tonight's videos". Fill in a card, press ✓ and it folds into one line. A fresh card opens for the next video, so 3–6 or more can be lined up. A folded card can be reopened or removed until its first variant starts.
    - Each video has 1–5 variants (default 3). Each gets its own seed and a different approach: A closest to the prompts, B different pacing, C bolder shot choices, D led by the music, E story order.
    - The night runs in rounds: variant A of every video, then B of each, then C, so a short night still leaves one version of everything.
    - Review groups the variants under each video. "Keep this one" marks the pick and dims the rest. Redo with a note adds one more variant to that video.
  - **AI settings (2026-12-04, the user's request):** a ⚙ Settings window.
    - **On this Mac:** one row each for the edit planner, speech (Whisper) and visual search (SigLIP). Each row shows the installed models, version, disk size, memory when loaded and whether it's loaded now, with Download, Update, Use and Remove buttons. Totals show memory against the 64 GB cap and model disk use against free space. Indexing always runs locally. The planner names are examples; no local planner has been chosen yet.
    - **Online model:** off by default ("Local only"). When allowed, it needs a key (the real app keeps it in the Keychain; the mock-up asks for none). Settings include a default for new videos, caps per night and per month (past a cap, the rest of the night runs locally), and what it may send: keyframes, transcript snippets, proxies, never originals.
    - Each video card has Local, Online or Both (alternating by variant). The Connection panel shows AI mode, spending and memory, and each variant is labelled Local or Online.
  - **As a Mac app, 2026-12-04:** `mac-app/mockup-viewer/build.sh` builds "CC Video Sherpa (mock-up).app" in `~/Applications`, a plain window (WebKit) with its own icon, so the user can keep it in the Dock. It carries its own copy of the mock-up, because macOS blocks a new app from reading the Documents folder (the first try showed a blank window). Rebuild after each mock-up change.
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
- [x] Mac side of the queue: `sherpa worker` (2026-12-02), tested on the test NAS only
- [ ] Edit panel: edits from the whole pool as low-priority jobs
- [ ] Pull request for `prototype-season-pool` (none open on 2026-12-02)

## Decisions

- 2026-12-11: **re-indexing is fine.** Keeping what's already indexed is not a goal; whenever re-indexing all footage makes the app or its PI better, do it (say how long it will take). So describing went into indexing itself, and every clip is re-indexed once.
- 2026-12-10: **the describing model is Qwen3-VL 8B Instruct** (MLX 4-bit, `mlx-community/Qwen3-VL-8B-Instruct-4bit`), locked in by the user after two test runs. It describes only (what's happening, who, where, readable text); it gives no quality score. Judging comes from the pipeline's technical scores and the brain. Not wired into indexing yet.
- 2026-12-10: quality over quantity: fewer videos a night is acceptable if they beat DJI's and Apple Memories' automatic edits; favour stronger PI models over speed.
- 2026-12-10: the text model (Prompt reader and editor brain) is chosen by a blind test on the user's Prompts (`docs/brain-test-prompts.md`); shortlist under "PI model choices".

- 2026-12-02: the server app must run on Synology Container Manager and on similar Docker tools, e.g. UGREEN UGOS and Unraid (the user's requirement). Plain Docker, amd64 and arm64.
- 2026-12-02 (Claude's choice, open to change): the server catalog is SQLite in one container rather than the plan's PostgreSQL, for a simpler install on every NAS. It could move to PostgreSQL behind the same API.

- 2026-12-02: Sherpa's files live in two places (the user's choice, after a proposal from Claude):
  - **Beside the footage:** a hidden `.sherpa` folder in each footage folder holds that folder's proxies, tags and analysis, so they travel with the footage when it's copied.
  - **In the server catalog:** the same results, filed by content fingerprint, for fast searches across the whole pool, and so a copy that lost its `.sherpa` folder is never analyzed twice.
  - The video files themselves are never changed, re-encoded, renamed, moved or deleted. Writing into footage folders is allowed only inside `.sherpa`. Until that is built, the footage shares stay mounted read-only.
- 2026-12-02: the user's ingest idea, not yet planned in detail: at day's end someone browses the server in the Mac app, selects clips or folders and clicks "Add to pool". Indexing them always comes first; making edits from the entire pool comes second, in its own panel.
- 2026-12-02: park edit-quality tuning until the milestones are nearer done; build the server app, ingest and the Mac app first.

- 2026-12-01: the app considers all footage so far this season; only the current season stays online. About 3 h a day, about 35 h by season end, 4K H.264/H.265.
- 2026-12-01: the night setup has a checkbox, "Crop timecodes automatically if detected". See `docs/mac-app-night-setup.md`.
- 2026-12-01: the music reel was judged better than the first cut, which had no music.
- 2026-12-01: local paths stay out of the repo.
- 2026-12-02: work here never changes CC Media Sherpa or CC Frame Puller.

## Open questions

- The FCPXML passes Apple's format check but has never been opened in Resolve or Final Cut. Music dips may not carry over.
- Premiere needs a different XML; there is no Premiere file yet. Wanted?
- The Mac app mock-up (`docs/mac-app-mockup.html`, dashboard version): what to change before building it in SwiftUI?
- Keep the repo public or make it private? On CC Media Sherpa, a private repo on the free plan stopped CI from running.
- Which domain on Cloudflare should the live status link use (e.g. `sherpa.<domain>`), and which team emails go in the Access policy?
- See also "Open questions" in `docs/footage-volume-and-hardware.md`.
