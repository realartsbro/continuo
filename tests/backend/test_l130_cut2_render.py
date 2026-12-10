"""Lane l130-cut2 item 2 (CUT-154, CUT-126): rotation, crop, opacity, shake and keys reach the film, frame-exact.

CPU ffmpeg only, pytest temp folders. The picture is a geometric chart made here (grey body, white square mark,
dark bars): never a figure. Cut 480x480 at 24 fps, chart 480x480 (fit = its own size), lossless film.

* rotate keyed 0 -> 90 degrees (linear) on record frames 0 and 24: the mark's centre sits where the rotation about
  the picture centre puts it on frames 0, 12 and 24, within 1 px;
* opacity 500: every pixel of the mark is half its value over black (TV black 16), within 1.5 levels;
* crop left 40: the first 40 columns are black and column 41 is picture; keyed 0 -> 48 over frames 0..24 the edge is
  at 24 px on frame 12;
* shake amp 10 px: the mark moves by frame_math.transform_at's shake_x / shake_y on every frame, within 1 px;
* a range from the middle of a keyed clip shows the whole clip's frames (it does not restart the keys);
* the interchange packages name the clips whose part-2 values they do not carry, per format.

Run under ffmpeg 7.1.1 and 9.0.1 (FFMPEG_PATH selects the binary).
"""
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from tests.backend.fixtures.timeline_export import support
from tests.backend.helpers import ffmpeg_path, repository_root

FFMPEG = ffmpeg_path()
FFPROBE = FFMPEG.with_name("ffprobe.exe" if FFMPEG.suffix.lower() == ".exe" else "ffprobe")
pytestmark = pytest.mark.skipif(not FFMPEG.is_file() or not FFPROBE.is_file(), reason="ffmpeg is required")
S = 480
GREY = 0x80
MARK = (100, 100, 40)  # x, y, size of the white square on the chart
MARK_C = (MARK[0] + MARK[2] / 2 - 0.5, MARK[1] + MARK[2] / 2 - 0.5)  # pixel-centre coordinates of its centre


def _fm():
    name = "l130_cut2_frame_math"
    path = repository_root() / "backend" / "film-suite" / "dashboard" / "timeline" / "frame_math.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fm = _fm()


def _run(*args: str) -> None:
    subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", *args], check=True, timeout=300)


def _clip(ident, frame=None, duration=25):
    item = {"id": ident, "type": "clip", "duration_frames": duration, "source": {"kind": "picture", "ref": "imgjob_chart"},
            "source_in_frame": 0, "audio": "off", "enabled": True, "label": ident, "note": ""}
    if frame is not None:
        item["frame"] = frame
    return item


def _doc(items):
    tl = {"id": "tl", "name": "Part two", "rate": {"num": 24, "den": 1}, "format": {"width": S, "height": S, "fit": "fit"},
          "start_tc_frame": 0, "transitions": [], "markers": [],
          "tracks": [{"id": "V1", "kind": "video", "role": "storyline", "enabled": True, "locked": False, "items": items}]}
    return {"schema": "studio.timeline/1.1", "state": {"active": "tl", "timelines": [tl], "slots": []}}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    pkg = support.load_package()
    root = tmp_path_factory.mktemp("cut2render")
    chart = root / "chart.png"
    x, y, size = MARK
    # grey body, two dark bars, a ring of rules (no figure), the white mark in the upper left quarter
    _run("-f", "lavfi", "-i",
         f"color=c=0x{GREY:02x}{GREY:02x}{GREY:02x}:s={S}x{S},drawbox=x=300:y=60:w=20:h=360:c=0x303030:t=fill,"
         f"drawbox=x=360:y=60:w=20:h=360:c=0x303030:t=fill,drawbox=x=200:y=300:w=80:h=80:c=0x303030:t=4,"
         f"drawbox=x={x}:y={y}:w={size}:h={size}:c=white:t=fill", "-frames:v", "1", str(chart))
    resolver_module = support.submodule("resolver")
    resolver = pkg.MappingResolver({"imgjob_chart": resolver_module.probe_source(FFPROBE, chart)}, {})
    export = support.submodule("export_package").export_package

    def film(doc, name):
        result = export(pkg.build_plan(doc, resolver), root / name, "film", ffmpeg=FFMPEG, ffprobe=FFPROBE, quality="lossless")
        return result.folder / result.manifest["files"]["film"]["name"]

    return {"pkg": pkg, "root": root, "film": film, "resolver": resolver}


def _luma(path: Path, first: int, count: int) -> np.ndarray:
    """The Y plane (TV range, as written) of frames first .. first + count - 1."""
    raw = subprocess.run([str(FFMPEG), "-v", "error", "-i", str(path), "-vf", f"select='between(n\\,{first}\\,{first + count - 1})'",
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, S * S * 3 // 2)
    return frames[:, : S * S].reshape(-1, S, S).astype(float)


def _count(path: Path) -> int:
    out = subprocess.run([str(FFPROBE), "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", "stream=nb_read_frames",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return int(json.loads(out)["streams"][0]["nb_read_frames"])


def _mark(y: np.ndarray) -> tuple[float, float]:
    """Centre of the white mark: luma above the grey body, weighted."""
    level = 16 + (GREY - 0) * 219 / 255  # the grey body in TV range
    m = np.clip(y - (level + 20), 0, None)
    ys, xs = np.nonzero(m)
    w = m[ys, xs]
    return float((xs * w).sum() / w.sum()), float((ys * w).sum() / w.sum())


def _rotated(theta_deg: float) -> tuple[float, float]:
    c = (S / 2 - 0.5, S / 2 - 0.5)
    px, py = MARK_C[0] - c[0], MARK_C[1] - c[1]
    t = math.radians(theta_deg)
    return c[0] + px * math.cos(t) - py * math.sin(t), c[1] + px * math.sin(t) + py * math.cos(t)


PUSH_CHAIN_SHA = "339cba8cd1bed7fc57f74731293ea6b6d608663e7783ad302c4b7841ec87a5ac"  # frame_chain.post_chain of a 48-frame smooth push-in on 1ae8327
ROTATE = {"zoom": 1000, "x": 0, "y": 0, "keys": {"rotate": [{"frame": 0, "value": 0, "ease": "linear"},
                                                            {"frame": 24, "value": 9000, "ease": "linear"}]}}


def test_a_keyed_quarter_turn_puts_the_mark_where_it_belongs_on_frames_0_12_24(env):
    path = env["film"](_doc([_clip("turn", ROTATE)]), "turn")
    assert _count(path) == 25
    frames = _luma(path, 0, 25)
    for k, degrees in ((0, 0), (12, 45), (24, 90)):
        got, want = _mark(frames[k]), _rotated(degrees)
        assert abs(got[0] - want[0]) <= 1 and abs(got[1] - want[1]) <= 1, (k, got, want)
    # every frame between follows the linear key (the export draws every frame, not only the keys)
    for k in range(25):
        got, want = _mark(frames[k]), _rotated(90 * k / 24)
        assert math.dist(got, want) <= 1.0, (k, got, want)


def test_opacity_half_gives_half_the_value_over_black(env):
    plain = _luma(env["film"](_doc([_clip("plain", None, 4)]), "plain"), 2, 1)[0]
    half = _luma(env["film"](_doc([_clip("half", {"zoom": 1000, "x": 0, "y": 0, "opacity": 500}, 4)]), "half"), 2, 1)[0]
    x, y, size = MARK
    a, b = plain[y + 4:y + size - 4, x + 4:x + size - 4] - 16, half[y + 4:y + size - 4, x + 4:x + size - 4] - 16
    assert a.min() > 200, "the mark is white in the plain film"
    assert np.abs(b - a / 2).max() <= 1.5, np.abs(b - a / 2).max()
    body = plain[300:340, 20:60] - 16, half[300:340, 20:60] - 16
    assert np.abs(body[1] - body[0] / 2).max() <= 1.5


def test_crop_moves_the_edge_by_the_set_pixels_and_a_keyed_crop_moves_it_per_frame(env):
    static = _luma(env["film"](_doc([_clip("crop", {"zoom": 1000, "x": 0, "y": 0, "crop": {"left": 40, "top": 0, "right": 0, "bottom": 24}}, 4)]), "crop"), 1, 1)[0]
    assert static[240, :40].max() <= 17 and static[240, 40] > 60, (static[240, 36:44])
    assert static[S - 24:, 240].max() <= 17 and static[S - 25, 240] > 60
    keyed = {"zoom": 1000, "x": 0, "y": 0, "keys": {"crop_left": [{"frame": 0, "value": 0, "ease": "linear"}, {"frame": 24, "value": 48, "ease": "linear"}]}}
    frames = _luma(env["film"](_doc([_clip("cropk", keyed)]), "cropk"), 0, 25)
    for k in (0, 12, 24):
        edge = 2 * k
        row = frames[k][240]
        assert (edge == 0 or row[:edge].max() <= 17) and row[edge] > 60, (k, row[max(0, edge - 3):edge + 3])


def test_a_shake_moves_the_mark_by_the_models_offsets(env):
    frame = {"zoom": 1000, "x": 0, "y": 0, "shake": {"amp": 10, "freq": 300, "seed": 7}}
    frames = _luma(env["film"](_doc([_clip("shake", frame)]), "shake"), 0, 25)
    moved = 0.0
    for k in range(25):
        t = fm.transform_at(frame, k, 25, Fraction(24))
        got, want = _mark(frames[k]), (MARK_C[0] + t["shake_x"], MARK_C[1] + t["shake_y"])
        assert math.dist(got, want) <= 1.0, (k, got, want)
        moved = max(moved, math.dist(got, MARK_C))
    assert moved > 4, "a 10 px shake moves the mark"


def test_a_range_from_the_middle_of_a_keyed_clip_continues_the_keys(env):
    frame = {**ROTATE, "opacity": 800, "shake": {"amp": 6, "freq": 200, "seed": 3}}
    whole = env["film"](_doc([_clip("k", frame)]), "kwhole")
    part = support.submodule("export_range").crop_document(_doc([_clip("k", frame)]), 10, 20)
    piece = env["film"](part, "krange")
    assert _count(piece) == 10
    a, b = _luma(whole, 10, 10), _luma(piece, 0, 10)
    assert np.abs(a - b).max() <= 2, np.abs(a - b).max()


def test_a_part1_clip_keeps_its_chain_byte_for_byte(env):
    """The chain of a part-1 frame is the one 1.2.x wrote (measured on 1ae8327), so part-1 films render as before."""
    import hashlib
    chain = support.submodule("frame_chain")
    push = {"zoom": 1000, "x": 0, "y": 0, "move": {"zoom": 1080, "x": 0, "y": 0, "ease": "smooth"}}
    still = {"zoom": 1500, "x": 250, "y": -100}
    assert chain.post_chain(S, S, (488, 488), still, 0, 4) == (
        "perspective=x0='244+120-244*1.5':y0='244+-48-244*1.5':x1='244+120+244*1.5':y1='244+-48-244*1.5':"
        "x2='244+120-244*1.5':y2='244+-48+244*1.5':x3='244+120+244*1.5':y3='244+-48+244*1.5':"
        "sense=destination:eval=init:interpolation=cubic,crop=480:480:4:4,setsar=1,format=yuv420p")
    assert hashlib.sha256(chain.post_chain(S, S, (488, 488), push, 0, 48).encode()).hexdigest() == PUSH_CHAIN_SHA
    assert not chain.part2(push) and chain.part2(ROTATE)


def test_interchange_packages_name_the_part2_values_they_do_not_carry(env):
    package_module = support.submodule("export_package")
    doc = _doc([_clip("Turned", ROTATE, 12), _clip("Faded", {"zoom": 1000, "x": 0, "y": 0, "opacity": 500}, 12), _clip("Plain", None, 12)])
    plan = env["pkg"].build_plan(doc, env["resolver"])
    notes = [w for w in package_module.frame_warnings(plan) if "rotation, crop, opacity, shake or keyframes" in w]
    assert [w.split(" ", 1)[0] for w in notes] == ["FCPXML", "FCP7", "OTIO", "EDL"], notes
    assert all("Turned" in w and "Faded" in w and "Plain" not in w for w in notes)
    assert package_module.frame_warnings(plan, "film") == []
