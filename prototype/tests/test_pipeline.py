"""End to end on a synthetic clip: proxy -> analysis -> plan -> render -> FCPXML."""

import json
import subprocess
from pathlib import Path

import pytest

from campmemories.cli import main

HERE = Path(__file__).parent


@pytest.fixture(scope="session")
def synthetic(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("media") / "synthetic.mp4"
    subprocess.run(["bash", str(HERE.parent / "scripts" / "make_test_clip.sh"), str(out)], check=True)
    return out


def test_reel_end_to_end(synthetic, tmp_path):
    rc = main(["reel", str(synthetic), "--length", "12", "--no-transcribe",
               "--out", str(tmp_path / "out"), "--cache", str(tmp_path / "cache")])
    assert rc == 0
    (run,) = (tmp_path / "out").iterdir()
    edl = json.loads((run / "edl.json").read_text())
    assert 10 <= edl["length"] <= 13
    # Action shots in the synthetic clip are at 8-14s, 22-28s and 36-42s; most picks should land there
    action = [(8, 14), (22, 28), (36, 42)]
    inside = sum(any(a - 0.5 <= c["src_in"] and c["src_out"] <= b + 0.5 for a, b in action) for c in edl["clips"])
    assert inside >= len(edl["clips"]) * 0.75, edl["clips"]
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(run / "reel.mp4")],
        capture_output=True, text=True, check=True).stdout)
    assert abs(dur - edl["length"]) < 0.5
    assert "<asset-clip" in (run / "reel.fcpxml").read_text()


def _dims(path: Path) -> str:
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.strip()


def test_burnin_bar_is_cropped(tmp_path):
    # 1920x1080 picture on a 1920x1200 frame with a black strip and white "text" blocks, like a stringout
    src = tmp_path / "stringout.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=12",
        "-f", "lavfi", "-i", "anoisesrc=d=12:a=0.3",
        "-vf", "pad=1920:1200:0:0:black,drawbox=x=10:y=1130:w=600:h=30:color=white:t=fill,"
               "drawbox=x=1500:y=1125:w=380:h=40:color=white:t=fill",
        "-c:v", "h264_videotoolbox", "-b:v", "8M", "-c:a", "aac", "-shortest", str(src)], check=True)
    assert main(["reel", str(src), "--length", "5", "--no-transcribe", "--crop-burnins",
                 "--out", str(tmp_path / "out"), "--cache", str(tmp_path / "cache")]) == 0
    (run,) = (tmp_path / "out").iterdir()
    edl = json.loads((run / "edl.json").read_text())
    assert [v["crop"] for v in edl["sources"].values()] == [{"top": 0, "bottom": 120}]
    assert _dims(run / "reel.mp4") == "1920,1080"
    # Off by default: the bar is detected but nothing is cropped
    assert main(["reel", str(src), "--length", "5", "--no-transcribe",
                 "--out", str(tmp_path / "off"), "--cache", str(tmp_path / "cache")]) == 0
    (run,) = (tmp_path / "off").iterdir()
    assert _dims(run / "reel.mp4") == "1920,1200"


def test_no_crop_without_bar(synthetic, tmp_path):
    assert main(["reel", str(synthetic), "--length", "5", "--no-transcribe",
                 "--out", str(tmp_path / "out"), "--cache", str(tmp_path / "cache")]) == 0
    (run,) = (tmp_path / "out").iterdir()
    edl = json.loads((run / "edl.json").read_text())
    assert all(v["crop"] == {"top": 0, "bottom": 0} for v in edl["sources"].values())
    assert _dims(run / "reel.mp4") == "1920,1080"


def test_vertical_edit_with_both_shapes(synthetic, tmp_path):
    assert main(["reel", str(synthetic), "--length", "5", "--no-transcribe", "--edit-for", "vertical",
                 "--export-both", "--out", str(tmp_path / "out"), "--cache", str(tmp_path / "cache")]) == 0
    (run,) = (tmp_path / "out").iterdir()
    names = {p.name for p in run.iterdir()}
    assert {"reel - Vertical.mp4", "reel - Vertical - Premiere.xml", "reel.mp4", "reel - Premiere.xml",
            "reel.fcpxml", "edl.json", "edl - Horizontal.json", "report.md"} <= names
    assert "reel - Vertical.fcpxml" not in names
    assert _dims(run / "reel - Vertical.mp4") == "1080,1920" and _dims(run / "reel.mp4") == "1920,1080"
    edl = json.loads((run / "edl.json").read_text())
    assert edl["shape"] == "vertical" and edl["edited_for"] == "vertical"
    for c in edl["clips"]:  # a full-height 9:16 window inside the 1920x1080 frame
        w = c["window"]
        assert w["h"] == 1080 and abs(w["w"] - 1080 * 9 / 16) <= 2 and 0 <= w["x"] <= 1920 - w["w"]
    assert all("window" not in c for c in json.loads((run / "edl - Horizontal.json").read_text())["clips"])
    assert "edited for **vertical**" in (run / "report.md").read_text()
