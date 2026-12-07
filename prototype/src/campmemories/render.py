"""Render an EDL from the ORIGINAL footage, and export it as FCPXML for Final Cut / Resolve.
An EDL can draw on many source files, each with its own frame rate, size and burn-in crop."""

from __future__ import annotations

import math
import subprocess
import time
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

from .config import Config
from .media import Probe


def as_probe(p: dict | Probe) -> Probe:
    return p if isinstance(p, Probe) else Probe(**p)


def snap(seconds: float, info: Probe) -> int:
    """Seconds -> whole frame count at the source frame rate."""
    return round(seconds * info.fps_num / info.fps_den)


def frames_to_s(frames: int, info: Probe) -> float:
    return frames * info.fps_den / info.fps_num


def render(edl: dict, out: Path, cfg: Config, progress=None) -> None:
    """Render the EDL with ffmpeg. `progress(fraction)` is called every few seconds while it runs."""
    clips = edl["clips"]
    if not clips:
        raise ValueError("EDL has no clips to render")
    o = edl["output"]
    w, h = o["width"], o["height"]
    fps = f"{o['fps_num']}/{o['fps_den']}"
    cmd = ["ffmpeg", "-y", "-v", "error", "-stats"]
    parts, labels = [], []
    n_in = 0
    for i, c in enumerate(clips):
        src = edl["sources"][c["fp"]]
        info, crop = as_probe(src["probe"]), src["crop"]
        a = frames_to_s(snap(c["src_in"], info), info)
        d = frames_to_s(snap(c["src_out"], info) - snap(c["src_in"], info), info)
        frames = c.get("out_frames")
        if frames:  # cut to music: exact output frames, so cuts stay on the beat
            d = frames * o["fps_den"] / o["fps_num"]
        cmd += ["-ss", f"{a:.6f}", "-t", f"{d + (0.2 if frames else 0):.6f}", "-i", info.path]
        vin = n_in
        n_in += 1
        if info.has_audio:
            ain = f"{vin}:a:0"
        else:
            cmd += ["-f", "lavfi", "-t", f"{d:.6f}", "-i", "anullsrc=r=48000:cl=stereo"]
            ain = f"{n_in}:a:0"
            n_in += 1
        content_h = info.height - crop["top"] - crop["bottom"]
        crop_f = f"crop={info.width}:{content_h}:0:{crop['top']}," if crop["top"] or crop["bottom"] else ""
        trim = (f"tpad=stop_mode=clone:stop_duration=0.2,trim=end_frame={frames},setpts=PTS-STARTPTS"
                if frames else f"trim=duration={d:.6f}")
        gain = c.get("camp_gain", 1.0)
        parts.append(
            f"[{vin}:v:0]{crop_f}fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,{trim}[v{i}]"
        )
        f_ = cfg.audio_fade_s
        parts.append(
            f"[{ain}]aresample=48000,aformat=channel_layouts=stereo,volume={gain},"
            f"afade=t=in:d={f_},afade=t=out:st={max(0, d - f_):.6f}:d={f_},apad,atrim=0:{d:.6f}[a{i}]"
        )
        labels += [f"[v{i}]", f"[a{i}]"]
    n = len(clips)
    parts.append(f"{''.join(labels)}concat=n={n}:v=1:a=1[vc][ac]")
    music = edl.get("music")
    if music:
        cmd += ["-i", music["path"]]
        parts += _music_mix(edl, n_in, cfg)
    else:
        parts.append(f"[ac]loudnorm=I={cfg.loudness_lufs}:TP=-1.5:LRA=11[ao]")
    bitrate = cfg.video_bitrate_4k if max(w, h) > 2000 else cfg.video_bitrate_hd
    cmd += ["-filter_complex", ";".join(parts), "-map", "[vc]", "-map", "[ao]",
            "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
            "-c:v", cfg.video_codec, "-b:v", bitrate, "-tag:v", "hvc1" if "hevc" in cfg.video_codec else "avc1",
            "-movflags", "+faststart", str(out)]
    if progress is None:
        subprocess.run(cmd, check=True)
        return
    total = max(0.1, float(edl.get("length") or 0))
    cmd[1:1] = ["-progress", "pipe:1", "-nostats"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
        last = 0.0
        for line in p.stdout:
            if line.startswith("out_time_us="):
                try:
                    done = int(line.split("=", 1)[1]) / 1e6
                except ValueError:
                    continue
                if time.monotonic() - last >= 3:
                    last = time.monotonic()
                    progress(min(1.0, done / total))
    if p.returncode:
        raise subprocess.CalledProcessError(p.returncode, cmd)


def _music_mix(edl: dict, music_input: int, cfg: Config) -> list[str]:
    m, fps = edl["music"], edl["output"]["fps_num"] / edl["output"]["fps_den"]
    length = m["length"]
    dips, t = [], 0.0
    for c in edl["clips"]:
        d = c["out_frames"] / fps
        if c.get("popup"):  # 0.15 s ramps down and back up
            dips.append(f"min(clip((t-{t:.3f})/0.15,0,1),clip(({t + d:.3f}-t)/0.15,0,1))")
        t += d
    vol = f"1-{1 - cfg.music_dip:.3f}*min(1,{'+'.join(dips)})" if dips else "1"
    return [
        f"[{music_input}:a:0]atrim={m['start']:.6f}:{m['start'] + length:.6f},asetpts=PTS-STARTPTS,"
        f"loudnorm=I={cfg.loudness_lufs}:TP=-1.5:LRA=11,aresample=48000,aformat=channel_layouts=stereo,"
        f"volume='{vol}':eval=frame[mu]",
        f"[ac][mu]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89:level=0,"
        f"afade=t=out:st={max(0, length - cfg.music_fade_s):.3f}:d={cfg.music_fade_s}[ao]",
    ]


def to_fcpxml(edl: dict, project_name: str) -> str:
    """FCPXML 1.10: one asset per source file (pointing at the original), the cut on the spine.
    Burn-in crops are not carried over; crop in the editor if you finish there."""
    o = edl["output"]
    seq_num, seq_den = o["fps_num"], o["fps_den"]

    def rt(frames: int, num: int, den: int) -> str:
        # n frames at num/den fps = n*den/num seconds
        return "0s" if frames == 0 else f"{frames * den}/{num}s"

    formats, assets = {}, []
    resources = [f'    <format id="r1" frameDuration="{rt(1, seq_num, seq_den)}" '
                 f'width="{o["width"]}" height="{o["height"]}"/>']
    ids = {}
    next_id = 2
    for fp, s in edl["sources"].items():
        info = as_probe(s["probe"])
        key = (info.fps_num, info.fps_den, info.width, info.height)
        if key not in formats:
            formats[key] = f"r{next_id}"
            next_id += 1
            resources.append(f'    <format id="{formats[key]}" frameDuration="{rt(1, info.fps_num, info.fps_den)}" '
                             f'width="{info.width}" height="{info.height}"/>')
        ids[fp] = f"r{next_id}"
        next_id += 1
        src = Path(info.path).resolve()
        audio = ('hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"'
                 if info.has_audio else 'hasAudio="0"')
        tc0 = info.timecode_frames()
        assets.append(
            f'    <asset id="{ids[fp]}" name={quoteattr(src.stem)} start="{rt(tc0, info.fps_num, info.fps_den)}" '
            f'duration="{rt(snap(info.duration, info), info.fps_num, info.fps_den)}" hasVideo="1" '
            f'format="{formats[key]}" {audio}>\n'
            f'      <media-rep kind="original-media" src={quoteattr("file://" + quote(str(src)))}/>\n'
            f'    </asset>'
        )
    spine, offset = [], 0
    music = edl.get("music")
    if music:
        mid, mpath = f"r{next_id}", Path(music["path"]).resolve()
        assets.append(
            f'    <asset id="{mid}" name={quoteattr(mpath.stem)} start="0s" '
            f'duration="{rt(round(music["track_duration"] * seq_num / seq_den), seq_num, seq_den)}" hasAudio="1" '
            f'audioSources="1" audioChannels="2" audioRate="48000">\n'
            f'      <media-rep kind="original-media" src={quoteattr("file://" + quote(str(mpath)))}/>\n'
            f'    </asset>'
        )
        music_frames = sum(c["out_frames"] for c in edl["clips"])
    for i, c in enumerate(edl["clips"]):
        info = as_probe(edl["sources"][c["fp"]]["probe"])
        a, b = snap(c["src_in"], info), snap(c["src_out"], info)
        dur_seq = c.get("out_frames") or round((b - a) * info.fps_den / info.fps_num * seq_num / seq_den)
        tc0 = info.timecode_frames()
        tcf = "DF" if info.drop_frame else "NDF"
        spine.append(
            f'        <asset-clip ref="{ids[c["fp"]]}" name={quoteattr(Path(info.path).stem)} '
            f'offset="{rt(offset, seq_num, seq_den)}" start="{rt(tc0 + a, info.fps_num, info.fps_den)}" '
            f'duration="{rt(dur_seq, seq_num, seq_den)}" tcFormat="{tcf}"'
            + (">" if music else "/>")
        )
        if music:
            gain = c.get("camp_gain", 1.0)
            db = f"{20 * math.log10(gain):.1f}dB" if gain > 0 else "-96dB"
            spine.append(f'          <adjust-volume amount="{db}"/>')
            if i == 0:  # music is a connected clip under the first shot
                spine.append(
                    f'          <asset-clip ref="{mid}" lane="-1" name={quoteattr(mpath.stem)} '
                    f'offset="{rt(tc0 + a, info.fps_num, info.fps_den)}" '
                    f'start="{rt(round(music["start"] * seq_num / seq_den), seq_num, seq_den)}" '
                    f'duration="{rt(music_frames, seq_num, seq_den)}"/>')
            spine.append('        </asset-clip>')
        offset += dur_seq
    nl = "\n"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources>
{nl.join(resources)}
{nl.join(assets)}
  </resources>
  <library>
    <event name="CampMemories.ai">
      <project name={quoteattr(project_name)}>
        <sequence format="r1" duration="{rt(offset, seq_num, seq_den)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
{nl.join(spine)}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
