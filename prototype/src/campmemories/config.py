"""All tunable thresholds and weights live here, not inside the stages."""

from dataclasses import dataclass, field


@dataclass
class Config:
    # Analysis sampling
    analysis_hz: float = 4.0          # feature samples per second (motion, audio, sharpness)
    proxy_height: int = 540
    proxy_bitrate: str = "3M"
    proxy_decode: str = "auto"        # "auto" picks per format (see analyze.proxy_decoder), or "software"/"hardware"
    proxy_workers: int = 4            # proxies made in parallel during ingest (VideoToolbox scales with this)

    # Tier-0 cull: windows that are unusable no matter what
    # Brightest 2% of the frame below this = nothing visible (lens cap, pocket). Set from the trial season:
    # a dim group of kids by firelight sits around 20, so 30 culled it. Lens-cap black sits near 0.
    dark_luma: float = 10.0
    # Median brightness below this = night or dark footage (campfire, candles, string lights). Dark moments
    # are judged against other dark moments, never dropped for softness alone, and get a fair share of a reel.
    night_luma: float = 20.0
    night_share: float = 1.0          # fraction of the dark footage's share of usable moments to guarantee
    blown_luma: float = 245.0         # median luma above this = blown out

    # Near-duplicate takes (visual descriptor similarity 0..1)
    dup_sim: float = 0.93             # simple fingerprint (no vision model installed)
    # Image embeddings, calibrated by eye on the trial season: same-day pairs >= 0.85 are one scene,
    # <= 0.84 are distinct shots. Other days score just as high for the same activity, so they get more room.
    scene_sim: float = 0.85
    scene_sim_relaxed: float = 0.90   # used only when the reel can't otherwise be filled
    scene_sim_other_day: float = 0.95
    max_per_clip: int = 2
    reuse_cooldown_edits: int = 3     # don't reuse moments from the last N edits in this season
    recent_weight: float = 0.4        # a moment the last few videos used keeps this share of its score (NAS edits)
    variant_min_share: float = 0.7    # a variant avoiding earlier variants' moments must reach this share of the
                                      # asked length, or it shares their moments instead
    variant_jitter: float = 0.15      # variants B-E: each moment's score moves up to ±15% (seeded), for other picks

    # Shot detection (PySceneDetect ContentDetector)
    shot_threshold: float = 27.0
    min_shot_s: float = 0.6
    # Long takes are split into candidate windows so action footage still yields many moments
    window_s: float = 4.0
    window_hop_s: float = 2.0

    # Moment scoring weights (features are percentile-ranked within the clip, 0..1)
    w_motion: float = 0.40
    w_audio: float = 0.35
    w_sharp: float = 0.25
    blur_floor: float = 0.15          # moments below this sharpness percentile are dropped (never dark ones)
    # Added to moments a spoken cue points back to. Cues never stack: a moment keeps its strongest cue.
    # "excitement" is cheap ("let's go" is shouted constantly at camp), so it is a nudge, not a trump card.
    cue_boost: dict[str, float] = field(default_factory=lambda: {
        "bookmark": 1.0, "praise": 0.35, "first": 0.35, "excitement": 0.12,
    })
    cue_lookback_s: float = 20.0

    # Spoken cue phrases (lowercase regex). Order matters only for labels.
    cue_patterns: dict[str, str] = field(default_factory=lambda: {
        "bookmark": r"\b(camp ?memories|sherpa),? mark (that|it)\b",
        "praise": r"\b(use that( one)?|that was (amazing|awesome|incredible|sick)|nailed it|so good)\b",
        "first": r"\bfirst time\b",
        "excitement": r"\b(let'?s go+|wo+w+|yes+!|oh my (god|gosh)|whoa+)\b",
    })

    # The video's Prompt (brief.py). Picture matching is SigLIP's text-to-image similarity, mapped from
    # prompt_sim_lo (no match) to prompt_sim_hi (strong match). Calibrated on the trial season: real matches
    # (campfire, string lights) reach 0.10-0.115; things not in the footage (a dog, a rocket) stay under 0.045.
    prompt_weight: float = 1.5        # a full match multiplies a moment's score by 1 + this (x the phrase's weight)
    prompt_sim_lo: float = 0.06
    prompt_sim_hi: float = 0.11
    prompt_min_rel: float = 0.5       # a match at least this strong can open or close the video, and is counted
    avoid_weight: float = 0.6         # a moment matching a soft Avoid has its score cut by up to this share
    avoid_min_rel: float = 0.8        # how strong a match to an Avoid must be to count (picture matching is loose)
    pace_slow: float = 1.35           # a slow part's shots run this much longer than usual (the model's brief)
    pace_fast: float = 0.7            # ... and a fast part's this much shorter

    # Stars from CC Media Sherpa or Premiere (1-5): each star above or below 3 moves a clip's moments by this much
    star_weight: float = 0.08

    # Planner
    clip_min_s: float = 1.5
    clip_max_s: float = 4.0
    max_per_shot: int = 2
    min_gap_s: float = 1.0            # minimum source-time gap between two picked moments
    # Spread: picks must also be this fraction of (source length / expected clip count) apart,
    # so a 5-hour pool doesn't yield four clips from the same ten minutes.
    spread: float = 0.25

    # Burned-in timecode/filename bars. The Mac app's night-setup checkbox
    # "Crop timecodes automatically if detected" maps to crop_burnins. Off by default: on the trial
    # season it mistook dark sky and woods for a bar and cut the top off 2 of 59 clips.
    crop_burnins: bool = False
    burnin_samples: int = 40
    burnin_min_frac: float = 0.02     # ignore slivers thinner than 2% of the frame
    burnin_max_frac: float = 0.20     # never crop more than 20% from one edge

    # Vertical edits (9:16). Each shot gets a full-height window over its subject (subjects.py).
    vertical_size: tuple[int, int] = (1080, 1920)
    vertical_fit_weight: float = 0.5  # editing for vertical: score x (1 - w + w x fit), fit = share of the subject
                                      # a 9:16 window can hold, so wide group shots give way to ones that crop well
    vertical_unknown_fit: float = 0.4 # fit for a moment with no subject found (centred crop)
    subject_min_conf: float = 0.3     # Vision detections below this are ignored

    # Render
    video_codec: str = "hevc_videotoolbox"
    video_bitrate_4k: str = "24M"
    video_bitrate_hd: str = "10M"
    audio_fade_s: float = 0.03
    loudness_lufs: float = -16.0

    # Music
    music_clip_min_s: float = 0.9
    music_clip_max_s: float = 3.8     # below window_s, so a pick can always fill its slot
    camp_duck: float = 0.12           # camp sound under music (about -18 dB)
    camp_popup: float = 0.9           # camp sound when a spoken cue is heard inside the clip
    music_dip: float = 0.35           # music level during a pop-up
    music_fade_s: float = 1.5

    # End card (endcard.py)
    end_card_fade_s: float = 3.0      # the sound fades out this long under an end card
    end_card_still_s: float = 4.0     # how long a still (PNG) card shows
    end_card_still_fade_s: float = 0.5  # and how fast it fades in
    end_card_hold_share: float = 0.5  # the final shot is held under the card for at most this share of the video

    # Speech
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"

    # Describing (describe.py: Qwen3-VL writes a description of each shot)
    describe_frames: int = 3          # frames per description: start, middle, end
    describe_max_s: float = 15.0      # longer shots are split into equal pieces no longer than this
    describe_min_s: float = 1.0       # shorter shots (flash frames, cut-ins) aren't described
    describe_max_side: int = 768      # frames are scaled down to this long side (the proxy is 960x540)
    describe_max_tokens: int = 256
    no_speech_max: float = 0.6        # drop segments Whisper thinks are not speech
