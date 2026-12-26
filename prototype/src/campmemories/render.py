"""Render an EDL from the ORIGINAL footage, and export it as FCPXML for Final Cut / Resolve.
An EDL can draw on many source files, each with its own frame rate, size and burn-in crop."""

from __future__ import annotations

import math
import re
import subprocess
import time
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

import numpy as np

from . import analyze as A
from . import endcard as EC
from . import fades as F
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
        win = c.get("window")
        if win:  # a vertical (or other) window over the shot's subject
            crop_f = f"crop={win['w']}:{win['h']}:{win['x']}:{win['y']},"
        else:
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
    fades, card = edl.get("fades"), edl.get("end_card")
    parts.append(f"{''.join(labels)}concat=n={n}:v=1:a=1[{'cut' if fades or card else 'vc'}][ac]")
    if fades:   # before the end card goes on, so it stays bright over the black
        parts.append(f"[cut]{F.picture_filter(fades, edl['length'], o['fps_num'] / o['fps_den'])}[vc]")
    elif card:  # the card's filters label the picture as normal range, so it has to be
        parts.append(f"[cut]{F.EXACT}[vc]")
    music = edl.get("music")
    if music:
        cmd += ["-i", music["path"]]
        n_in += 1
        parts += _music_mix(edl, n_in - 1, cfg)
    else:
        parts.append(f"[ac]loudnorm=I={cfg.loudness_lufs}:TP=-1.5:LRA=11[ao]")
        if fades and fades["out_s"] and not card:
            d = fades["sound_out_s"]
            parts[-1] = parts[-1].removesuffix("[ao]") + f",afade=t=out:st={max(0, edl['length'] - d):.3f}:d={d}[ao]"
    if fades and fades["in_s"]:
        parts[-1] = parts[-1].removesuffix("[ao]") + f",afade=t=in:st=0:d={fades['in_s']}[ao]"
    vout = "[vc]"
    if card:
        parts[-1] = parts[-1].removesuffix("[ao]") + (
            "[am]" if music else  # the music mix has its own fade, set in the plan
            f",afade=t=out:st={max(0, edl['length'] - cfg.end_card_fade_s):.3f}:d={cfg.end_card_fade_s}[am]")
        inputs, more = EC.filters(card, n_in, o, edl["length"], cfg,
                                  EC.colour_tags(edl["sources"][edl["clips"][0]["fp"]]["path"]))
        cmd += inputs
        parts += more
        vout = "[vo]"
    bitrate = cfg.video_bitrate_4k if max(w, h) > 2000 else cfg.video_bitrate_hd
    cmd += ["-filter_complex", ";".join(parts), "-map", vout, "-map", "[ao]",
            "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
            "-c:v", cfg.video_codec, "-b:v", bitrate, "-tag:v", "hvc1" if "hevc" in cfg.video_codec else "avc1",
            "-movflags", "+faststart", str(out)]
    if progress is None:
        subprocess.run(cmd, check=True)
        return
    total = max(0.1, float(edl.get("length") or 0))
    cmd[1:1] = ["-progress", "pipe:1", "-nostats"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
        try:
            _follow(p, total, progress)
        except BaseException:  # e.g. the server took the job back: stop the encode rather than wait for it
            p.kill()
            raise
    if p.returncode:
        raise subprocess.CalledProcessError(p.returncode, cmd)


def _follow(p, total: float, progress) -> None:
    last = 0.0
    for line in p.stdout:
        if line.startswith("out_time_us="):
            A.tick()
            try:
                done = int(line.split("=", 1)[1]) / 1e6
            except ValueError:
                continue
            if time.monotonic() - last >= 3:
                last = time.monotonic()
                progress(min(1.0, done / total))


def _music_mix(edl: dict, music_input: int, cfg: Config) -> list[str]:
    m, fps = edl["music"], edl["output"]["fps_num"] / edl["output"]["fps_den"]
    length, fade = m["length"], m.get("fade_s", cfg.music_fade_s)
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
        f"afade=t=out:st={max(0, length - fade):.3f}:d={fade}[ao]",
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
    music, fades = edl.get("music"), edl.get("fades")

    def curve(points: list[tuple[int, float]], start: Fraction, at: int, db: float | None = None) -> str:
        """Fade points as Final Cut keyframes, in the clip's own time (`start` is where it begins, at sequence
        frame `at`). With `db`, they're sound levels around that one."""
        out = []
        for f, v in points:
            t = start + Fraction((f - at) * seq_den, seq_num)
            value = f"{v:g}" if db is None else f"{max(-96.0, db + 20 * math.log10(v)) if v > 0 else -96.0:.1f}dB"
            out.append(f'<keyframe time="{t.numerator}/{t.denominator}s" value="{value}" curve="linear"/>')
        return f'<param name="amount"><keyframeAnimation>{"".join(out)}</keyframeAnimation></param>'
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
    seq_fps = seq_num / seq_den
    durs = [c.get("out_frames") or round((snap(c["src_out"], i_) - snap(c["src_in"], i_)) * i_.fps_den / i_.fps_num
                                         * seq_fps)
            for c in edl["clips"] for i_ in [as_probe(edl["sources"][c["fp"]]["probe"])]]
    fade_f = {k: round(v * seq_fps) for k, v in (fades or {}).items()}
    card = edl.get("end_card")
    if card:
        cid, cfmt, cpath = f"r{next_id + 1}", f"r{next_id + 2}", Path(card["path"]).resolve()
        first, card_frames, skip = EC.on_timeline(card, sum(durs), seq_fps)
        cn, cd = card["fps_num"], card["fps_den"]
        rate = 'name="FFVideoFormatRateUndefined"' if card["still"] else f'frameDuration="{rt(1, cn, cd)}"'
        resources.append(f'    <format id="{cfmt}" {rate} width="{card["width"]}" height="{card["height"]}"/>')
        length_ = "0s" if card["still"] else rt(round(card["duration"] * cn / cd), cn, cd)
        sound = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"' if card["has_audio"] else ""
        assets.append(
            f'    <asset id="{cid}" name={quoteattr(card["name"])} start="0s" duration="{length_}" hasVideo="1" '
            f'format="{cfmt}"{sound}>\n'
            f'      <media-rep kind="original-media" src={quoteattr("file://" + quote(str(cpath)))}/>\n    </asset>')
    for i, c in enumerate(edl["clips"]):
        info = as_probe(edl["sources"][c["fp"]]["probe"])
        a, b = snap(c["src_in"], info), snap(c["src_out"], info)
        dur_seq = durs[i]
        holds_card = card and offset <= first < offset + dur_seq
        tc0 = info.timecode_frames()
        begins = Fraction((tc0 + a) * info.fps_den, info.fps_num)
        dim = hush = []
        if fades:
            span = (offset, offset + dur_seq, sum(durs))
            dim = F.keys(*span, fade_f["in_s"], fade_f["out_s"], last_black=True)
            hush = F.keys(*span, fade_f["in_s"], fade_f["sound_out_s"], steps=F.STEPS) if info.has_audio else []
        tcf = "DF" if info.drop_frame else "NDF"
        spine.append(
            f'        <asset-clip ref="{ids[c["fp"]]}" name={quoteattr(Path(info.path).stem)} '
            f'offset="{rt(offset, seq_num, seq_den)}" start="{rt(tc0 + a, info.fps_num, info.fps_den)}" '
            f'duration="{rt(dur_seq, seq_num, seq_den)}" tcFormat="{tcf}"'
            + (">" if music or holds_card or dim or hush else "/>")
        )
        if dim:
            spine.append(f'          <adjust-blend amount="1">{curve(dim, begins, offset)}</adjust-blend>')
        if hush and not music:
            spine.append(f'          <adjust-volume amount="0dB">{curve(hush, begins, offset, 0.0)}</adjust-volume>')
        if music:
            gain = c.get("camp_gain", 1.0)
            db = f"{20 * math.log10(gain):.1f}dB" if gain > 0 else "-96dB"
            spine.append(f'          <adjust-volume amount="{db}"' + (
                f'>{curve(hush, begins, offset, 20 * math.log10(gain))}</adjust-volume>' if hush and gain > 0 else "/>"))
            if i == 0:  # music is a connected clip under the first shot
                m_from = Fraction(round(music["start"] * seq_num / seq_den) * seq_den, seq_num)
                level = fades and curve(F.keys(0, sum(durs), sum(durs), fade_f["in_s"], fade_f["sound_out_s"],
                                               steps=F.STEPS), m_from, 0, 0.0)
                spine.append(
                    f'          <asset-clip ref="{mid}" lane="-1" name={quoteattr(mpath.stem)} '
                    f'offset="{rt(tc0 + a, info.fps_num, info.fps_den)}" '
                    f'start="{rt(round(music["start"] * seq_num / seq_den), seq_num, seq_den)}" '
                    f'duration="{rt(music_frames, seq_num, seq_den)}"'
                    + (f'><adjust-volume amount="0dB">{level}</adjust-volume></asset-clip>' if level else "/>"))
        if holds_card:  # the end card is a connected clip above the shot it starts on, in that clip's own time
            at = (begins + Fraction((first - offset) * seq_den, seq_num))
            begin = rt(round(skip * card["fps_num"] / card["fps_den"]), card["fps_num"], card["fps_den"])
            tag = "video" if card["still"] else "asset-clip"
            spine.append(f'          <{tag} ref="{cid}" lane="1" name={quoteattr(card["name"])} '
                         f'offset="{at.numerator}/{at.denominator}s" start="{begin}" '
                         f'duration="{rt(card_frames, seq_num, seq_den)}"/>')
        if music or holds_card or dim or hush:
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


# --- Final Cut Pro 7 XML (xmeml), which Premiere Pro imports as an editable sequence -------------

def placement(info: Probe, crop: dict, out_w: int, out_h: int, window: dict | None = None) -> dict:
    """Where a source frame goes in the output: the part of the source shown, and how it is scaled.
    `window` (source pixels: x, y, w, h) picks a part of the frame, e.g. a vertical crop; without it the
    frame minus its burn-in bars is fitted inside the output (bars at the sides or top if shapes differ)."""
    W, H = info.width, info.height
    if window is None:
        window = {"x": 0, "y": crop["top"], "w": W, "h": H - crop["top"] - crop["bottom"]}
    x, y, w, h = window["x"], window["y"], window["w"], window["h"]
    scale = min(out_w / w, out_h / h)
    dx, dy = x + w / 2 - W / 2, y + h / 2 - H / 2   # the window's centre, from the frame's centre
    return {
        "window": {"x": x, "y": y, "w": w, "h": h},
        "scale": scale,
        "crop_pct": {"left": 100 * x / W, "right": 100 * (W - x - w) / W,
                     "top": 100 * y / H, "bottom": 100 * (H - y - h) / H},
        # FCP7 XML stores a clip's centre offset as a fraction of the CLIP's own size (checked in Premiere
        # 2026: 1.0802 on a 3840-wide clip moved it 4148 sequence pixels).
        "center": (-dx * scale / W, -dy * scale / H),
    }


def _rate(num: int, den: int) -> str:
    ntsc = den == 1001
    base = round(num / den)
    return f"<rate><timebase>{base}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


def _param(pid: str, name: str, value: str, extra: str = "") -> str:
    return f"<parameter><parameterid>{pid}</parameterid><name>{name}</name>{extra}<value>{value}</value></parameter>"


def _level(gain: float, keys: list[tuple[int, float]] | None = None) -> str:
    kf = "".join(f"<keyframe><when>{t}</when><value>{v:.5f}</value></keyframe>" for t, v in keys or [])
    return ("<filter><effect><name>Audio Levels</name><effectid>audiolevels</effectid>"
            "<effectcategory>audiolevels</effectcategory><effecttype>audiolevels</effecttype>"
            "<mediatype>audio</mediatype><parameter><parameterid>level</parameterid><name>Level</name>"
            f"<valuemin>0</valuemin><valuemax>3.98109</valuemax><value>{gain:.5f}</value>{kf}</parameter>"
            "</effect></filter>")


def no_ampersand(name: str) -> str:
    return re.sub(r"\s*&\s*", " and ", name).strip()


def premiere_name(name: str) -> str:
    """A name for the Premiere file, with "and" for "&" (to be safe: see premiere_url)."""
    return quoteattr(no_ampersand(name))[1:-1]


def premiere_url(path: Path | str) -> str:
    """Where a file is, for the Premiere file. Premiere imports nothing at all, without a word, when an "&" in a path
    is written %26, the usual way in an address; written as XML's &amp; it opens (Premiere 26.2, 2026-12-26)."""
    return "file://localhost" + quote(str(Path(path).resolve()), safe="/&").replace("&", "&amp;")


def to_xmeml(edl: dict, project_name: str) -> str:
    """Final Cut Pro 7 XML: one sequence at the output's size and rate, every cut pointing at the original
    file, with its reframing (Crop and Basic Motion), the camp sound's level, and the music with its dips and
    fade, and the end card on its own track above. Premiere Pro opens it with File > Import. Loudness normalisation is not carried over."""
    o = edl["output"]
    sn, sd = o["fps_num"], o["fps_den"]
    out_w, out_h = o["width"], o["height"]
    seq_rate = _rate(sn, sd)
    music, fades = edl.get("music"), edl.get("fades")
    files_done: set[str] = set()
    vitems, aitems = [], []
    t = 0
    fade_f = {k: round(v * sn / sd) for k, v in (fades or {}).items()}
    infos = [as_probe(edl["sources"][c["fp"]]["probe"]) for c in edl["clips"]]
    length = sum(c.get("out_frames") or round((snap(c["src_out"], p) - snap(c["src_in"], p))
                                              * p.fps_den / p.fps_num * sn / sd) for c, p in zip(edl["clips"], infos))
    for i, c in enumerate(edl["clips"], 1):
        s = edl["sources"][c["fp"]]
        info = as_probe(s["probe"])
        src_rate = _rate(info.fps_num, info.fps_den)
        a = snap(c["src_in"], info)
        if c.get("out_frames"):
            dur = c["out_frames"]
            src_len = round(dur * sd / sn * info.fps_num / info.fps_den)
        else:
            src_len = snap(c["src_out"], info) - a
            dur = round(src_len * info.fps_den / info.fps_num * sn / sd)
        fid = "file-" + c["fp"][:12]
        total = snap(info.duration, info)
        name = premiere_name(Path(info.path).name)
        if fid in files_done:
            file_el = f'<file id="{fid}"/>'
        else:
            files_done.add(fid)
            tc0 = info.timecode_frames()
            tc = info.timecode or "00:00:00:00"
            audio = ("<audio><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate>"
                     "</samplecharacteristics><channelcount>2</channelcount></audio>") if info.has_audio else ""
            file_el = (
                f'<file id="{fid}"><name>{name}</name>'
                f"<pathurl>{premiere_url(Path(info.path).resolve())}</pathurl>{src_rate}"
                f"<duration>{total}</duration><timecode>{src_rate}<string>{tc}</string><frame>{tc0}</frame>"
                f"<displayformat>{'DF' if info.drop_frame else 'NDF'}</displayformat></timecode>"
                f"<media><video><samplecharacteristics>{src_rate}<width>{info.width}</width>"
                f"<height>{info.height}</height><anamorphic>FALSE</anamorphic><pixelaspectratio>square"
                f"</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></video>"
                f"{audio}</media></file>")
        p = placement(info, s["crop"], out_w, out_h, c.get("window"))
        cp = p["crop_pct"]
        filters = ""
        if any(v > 0.001 for v in cp.values()):
            filters += ("<filter><effect><name>Crop</name><effectid>crop</effectid><effectcategory>motion"
                        "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
                        + "".join(_param(k, k.title(), f"{v:.4f}", "<valuemin>0</valuemin><valuemax>100</valuemax>")
                                  for k, v in cp.items())
                        + "</effect></filter>")
        cx, cy = p["center"]
        filters += ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion"
                    "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
                    + _param("scale", "Scale", f"{100 * p['scale']:.4f}",
                             "<valuemin>0</valuemin><valuemax>1000</valuemax>")
                    + _param("center", "Center", f"<horiz>{cx:.6f}</horiz><vert>{cy:.6f}</vert>")
                    + "</effect></filter>")
        dim = hush = []
        if fades:   # keyframe times are frames of the source file
            own = lambda points: [(a + round((f - t) * src_len / max(1, dur)), v) for f, v in points]  # noqa: B023
            dim = own(F.keys(t, t + dur, length, fade_f["in_s"], fade_f["out_s"], last_black=True))
            hush = own(F.keys(t, t + dur, length, fade_f["in_s"], fade_f["sound_out_s"]))
        if dim:
            filters += ("<filter><effect><name>Opacity</name><effectid>opacity</effectid><effectcategory>motion"
                        "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype><parameter>"
                        "<parameterid>opacity</parameterid><name>opacity</name><valuemin>0</valuemin>"
                        "<valuemax>100</valuemax><value>100</value>"
                        + "".join(f"<keyframe><when>{f}</when><value>{100 * v:g}</value></keyframe>" for f, v in dim)
                        + "</parameter></effect></filter>")
        common = (f"<name>{name}</name><duration>{total}</duration>{src_rate}<start>{t}</start>"
                  f"<end>{t + dur}</end><in>{a}</in><out>{a + src_len}</out>")
        links = (f"<link><linkclipref>clipitem-v{i}</linkclipref><mediatype>video</mediatype>"
                 f"<trackindex>1</trackindex><clipindex>{i}</clipindex></link>"
                 + (f"<link><linkclipref>clipitem-a{i}</linkclipref><mediatype>audio</mediatype>"
                    f"<trackindex>1</trackindex><clipindex>{i}</clipindex></link>" if info.has_audio else ""))
        vitems.append(f'<clipitem id="clipitem-v{i}">{common}{file_el}{filters}{links}</clipitem>')
        if info.has_audio:
            gain = c.get("camp_gain", 1.0) if music else 1.0
            aitems.append(f'<clipitem id="clipitem-a{i}">{common}<file id="{fid}"/>'
                          f"<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>"
                          f"{_level(gain, [(f, gain * v) for f, v in hush])}{links}</clipitem>")
        t += dur
    tracks = [f"<track>{''.join(aitems)}</track>"]
    if music:
        mpath = Path(music["path"]).resolve()
        fps = sn / sd
        m_in = round(music["start"] * fps)
        keys, at = [], 0
        for c in edl["clips"]:  # the music dips under camp-sound pop-ups, with 0.15 s ramps
            d = c.get("out_frames") or 0
            if c.get("popup"):
                r = max(1, round(0.15 * fps))
                keys += [(at, 1.0), (at + r, music_dip_level(edl)), (at + d - r, music_dip_level(edl)), (at + d, 1.0)]
            at += d
        fade = round(music.get("fade_s", 1.5) * fps)
        keys += [(max(0, t - fade), 1.0), (t, 0.0)]
        keys.sort()
        up = fade_f.get("in_s")
        if up:      # fade in, on top of any dip that falls inside it
            level = lambda f: float(np.interp(f, [k for k, _ in keys], [v for _, v in keys]))  # noqa: E731
            keys = [(f, level(f) * min(1.0, f / up)) for f in sorted({0, up, *(k for k, _ in keys)})]
        keys = [(k + m_in, v) for k, v in keys]  # keyframe times count from the clip's in point
        mname = premiere_name(mpath.name)
        mtotal = round(music["track_duration"] * fps)
        tracks.append(
            f'<track><clipitem id="clipitem-music"><name>{mname}</name><duration>{mtotal}</duration>{seq_rate}'
            f"<start>0</start><end>{t}</end><in>{m_in}</in><out>{m_in + t}</out>"
            f'<file id="file-music"><name>{mname}</name><pathurl>{premiere_url(mpath)}</pathurl>'
            f"{seq_rate}<duration>{mtotal}</duration><media><audio><samplecharacteristics><depth>16</depth>"
            f"<samplerate>48000</samplerate></samplecharacteristics><channelcount>2</channelcount></audio>"
            f"</media></file><sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>"
            f"{_level(1.0, keys)}</clipitem></track>")
    card, card_track = edl.get("end_card"), ""
    if card:
        first, frames, skip = EC.on_timeline(card, t, sn / sd)
        cr = _rate(card["fps_num"], card["fps_den"])
        cfps = card["fps_num"] / card["fps_den"]
        ctotal = max(1, round(card["duration"] * cfps))
        c_in = round(skip * cfps)
        c_out = min(ctotal, c_in + round(frames * sd / sn * cfps))
        cname = premiere_name(card["name"])
        scale = 100 * min(out_w / card["width"], out_h / card["height"])
        alpha = {"straight": "straight", "premultiplied": "black"}.get(card["alpha"], "none")
        caudio = ("<audio><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate>"
                  "</samplecharacteristics><channelcount>2</channelcount></audio>") if card["has_audio"] else ""
        cfile = (f'<file id="file-endcard"><name>{premiere_name(Path(card["path"]).name)}</name>'
                 f"<pathurl>{premiere_url(Path(card['path']).resolve())}</pathurl>{cr}"
                 f"<duration>{ctotal}</duration><media><video><samplecharacteristics>{cr}<width>{card['width']}</width>"
                 f"<height>{card['height']}</height><anamorphic>FALSE</anamorphic><pixelaspectratio>square"
                 f"</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></video>"
                 f"{caudio}</media></file>")
        ccommon = (f"<name>{cname}</name><duration>{ctotal}</duration>{cr}<start>{first}</start><end>{t}</end>"
                   f"<in>{c_in}</in><out>{c_out}</out>")
        atrack = len(tracks) + 1
        clinks = ("<link><linkclipref>clipitem-endcard</linkclipref><mediatype>video</mediatype><trackindex>2"
                  "</trackindex><clipindex>1</clipindex></link><link><linkclipref>clipitem-endcard-a</linkclipref>"
                  f"<mediatype>audio</mediatype><trackindex>{atrack}</trackindex><clipindex>1</clipindex></link>"
                  if card["has_audio"] else "")
        card_track = (
            f'<track><clipitem id="clipitem-endcard">{ccommon}<alphatype>{alpha}</alphatype>'
            + ("<stillframe>TRUE</stillframe>" if card["still"] else "") + cfile
            + "<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion"
              "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
            + _param("scale", "Scale", f"{scale:.4f}", "<valuemin>0</valuemin><valuemax>1000</valuemax>")
            + f"</effect></filter>{clinks}</clipitem></track>")
        if card["has_audio"]:
            tracks.append(f'<track><clipitem id="clipitem-endcard-a">{ccommon}<file id="file-endcard"/>'
                          "<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>"
                          f"{clinks}</clipitem></track>")
    video_fmt = (f"<format><samplecharacteristics>{seq_rate}<width>{out_w}</width><height>{out_h}</height>"
                 "<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
                 "<fielddominance>none</fielddominance></samplecharacteristics></format>")
    audio_fmt = ("<format><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate>"
                 "</samplecharacteristics></format>")
    pname = premiere_name(project_name)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">\n'
        f'<sequence id="sequence-1"><name>{pname}</name><duration>{t}</duration>{seq_rate}'
        f"<timecode>{seq_rate}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat>"
        f"</timecode><media><video>{video_fmt}<track>{''.join(vitems)}</track>{card_track}</video>"
        f"<audio>{audio_fmt}{''.join(tracks)}</audio></media></sequence>\n</xmeml>\n")


def music_dip_level(edl: dict) -> float:
    return float(edl["music"].get("dip", 0.35))
