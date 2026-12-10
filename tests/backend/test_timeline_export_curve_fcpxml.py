"""Speed curves and holds in FCPXML (lane w7-export, item 1).

The written ``<timeMap>`` is read back by an independent reader (below; it knows FCPXML 1.9, not
the writer) and evaluated at every record frame of each curved fixture clip (ramp, hold, step,
smooth, reverse, a ramp from the asset's first frame, a 48 fps clip that ends on the asset's last
frame). The shown source frame must equal ``speed_curve.source_map`` (the one mapping, which the
rendered film follows) at EVERY record frame, so exact at every key. Between record frames inside
a ``smooth`` ramp the NLE draws its own spline (``smooth2``, Apple's, not our smoothstep), so there
the test asks only that a straight line through the two neighbouring points stays within 1 source
frame of the exact position. A hold is two points with one ``value``; a step key turns the line
(two points one frame apart around it are no longer collinear) without a jump.
The package's own verifier passes and the file is valid against Apple's FCPXML 1.9 DTD (the gate's
pinned copy; skipped only when it is not cached, as test_timeline_volume_keys_export does).
"""
from __future__ import annotations

import importlib.util
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

from tests.backend.fixtures.timeline_export import curve_cut, support
from tests.backend.helpers import pinned_fcpxml_dtd, repository_root

RATE = Fraction(24)


def _t(text: str) -> Fraction:
    text = text[:-1]
    if "/" in text:
        a, b = text.split("/")
        return Fraction(int(a), int(b))
    return Fraction(text)


def read_time_map(node: ET.Element) -> list[tuple[Fraction, Fraction, str]]:
    return [(_t(p.attrib["time"]), _t(p.attrib["value"]), p.attrib.get("interp", "smooth2")) for p in node.find("timeMap").findall("timept")]


def media_at(points, t: Fraction) -> Fraction:
    """Media time at clip time ``t``: exact on a point, straight between two points."""
    for (t0, v0, _i), (t1, v1, _j) in zip(points, points[1:]):
        if t0 <= t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    raise AssertionError(f"clip time {t} outside the timeMap {points[0][0]}..{points[-1][0]}")


def shown(points, t: Fraction, asset_rate: Fraction, falling: bool) -> int:
    """The source frame on screen: forward ``floor``; falling (reverse), the frame that ends at the
    media time (the constant reverse's convention: its first point is one past its last frame)."""
    v = media_at(points, t) * asset_rate
    whole = v.numerator // v.denominator
    return (whole - 1 if v.denominator == 1 else whole) if falling else whole


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    root = tmp_path_factory.mktemp("curve-fcpxml")
    plan, remuxes = curve_cut.plan(root / "media")
    fcpxml = support.submodule("export_fcpxml").build_fcpxml(plan, remuxes, project_name="Curves", event_name="Curves")
    path = root / "curves.fcpxml"
    path.write_text(fcpxml.text, encoding="utf-8")
    nodes = {n.attrib["name"]: n for n in ET.fromstring(fcpxml.text).iter("asset-clip")}
    return {"plan": plan, "doc": fcpxml, "path": path, "nodes": nodes,
            "rates": {a.attrib["id"]: _t(f.attrib["frameDuration"]) for a in ET.fromstring(fcpxml.text).iter("asset")
                      for f in ET.fromstring(fcpxml.text).iter("format") if f.attrib["id"] == a.attrib.get("format")}}


def _clips(written):
    return {c.label: c for c in written["plan"].storyline}


@pytest.mark.parametrize("label", list(curve_cut.CLIPS))
def test_the_time_map_shows_the_mapped_source_frame_at_every_record_frame(written, label):
    clip, node = _clips(written)[label], written["nodes"][label]
    assert node.find("timeMap") is not None, f"{label} has no timeMap"
    points = read_time_map(node)
    asset_rate = 1 / written["rates"][node.attrib["ref"]]
    start = _t(node.attrib["start"])
    want = curve_cut.expected(clip)
    got = [shown(points, start + Fraction(k) / RATE, asset_rate, clip.retime.reverse) for k in range(clip.duration)]
    off = [(k, g, w) for k, (g, w) in enumerate(zip(got, want)) if g != w]
    assert not off, f"{label}: {len(off)} of {clip.duration} record frames off the mapping (k, timeMap, mapping): {off[:8]}"
    assert len(want) == clip.duration and _t(node.attrib["duration"]) == Fraction(clip.duration) / RATE


@pytest.mark.parametrize("label", list(curve_cut.CLIPS))
def test_every_key_is_a_timept_at_its_exact_source_position(written, label):
    sc = support.submodule("model").speed_curve()
    clip, node = _clips(written)[label], written["nodes"][label]
    points = {t: v for t, v, _i in read_time_map(node)}
    start, asset_rate = _t(node.attrib["start"]), 1 / written["rates"][node.attrib["ref"]]
    q = clip.source_rate / RATE
    end = clip.source_in + clip.source_frames_used(RATE)
    for key in clip.keys():
        if key["frame"] >= clip.duration:
            continue
        p = sc.position(clip.keys(), q, key["frame"])
        media = (end - p if clip.retime.reverse else clip.source_in + p) / asset_rate
        assert points.get(start + Fraction(key["frame"]) / RATE) == media, (label, key)


def test_interp_is_smooth2_in_a_smooth_ramp_and_linear_elsewhere(written):
    smooth = read_time_map(written["nodes"]["Smooth"])
    start = _t(written["nodes"]["Smooth"].attrib["start"])
    by_x = {(t - start) * RATE: i for t, _v, i in smooth}
    assert all(by_x[x] == "smooth2" for x in range(0, 44)) and by_x[44] == "linear"
    for label in ("Ramp", "Hold", "Step", "Back", "Edge"):
        assert {i for _t0, _v, i in read_time_map(written["nodes"][label])} == {"linear"}, label


def test_between_frames_a_smooth_ramp_stays_within_one_source_frame(written):
    """The NLE's smooth2 spline is not our smoothstep: between two record frames we only ask that a
    straight line through the neighbouring points stays within 1 source frame of the exact P(x)."""
    sc = support.submodule("model").speed_curve()
    for label in ("Smooth", "Tail"):
        clip, node = _clips(written)[label], written["nodes"][label]
        points, start = read_time_map(node), _t(node.attrib["start"])
        asset_rate, q = 1 / written["rates"][node.attrib["ref"]], clip.source_rate / RATE
        for k in range(clip.duration):
            for part in (Fraction(1, 4), Fraction(1, 2), Fraction(3, 4)):
                x = k + part
                exact = clip.source_in + sc.position(clip.keys(), q, x)
                assert abs(media_at(points, start + x / RATE) * asset_rate - exact) <= 1, (label, x)


def test_a_hold_is_two_points_with_the_same_value(written):
    clip, node = _clips(written)["Hold"], written["nodes"]["Hold"]
    points, start = read_time_map(node), _t(node.attrib["start"])
    at = {(t - start) * RATE: v for t, v, _i in points}
    assert at[10] == at[22] == Fraction(clip.source_in + 10, 24)  # 100 % into the hold: P(10) = 10
    assert not [x for x in at if 10 < x < 22]  # nothing between: the hold is one flat segment
    assert len(set(curve_cut.expected(clip)[10:23])) == 1


def test_a_step_key_turns_the_line_without_a_jump(written):
    clip, node = _clips(written)["Step"], written["nodes"]["Step"]
    start = _t(node.attrib["start"])
    at = {(t - start) * RATE: v * 24 for t, v, _i in read_time_map(node)}
    assert sorted(x for x in at if 0 <= x <= clip.duration) == [0, 16, 24, clip.duration]  # straight segments only
    assert at[16] - at[0] == 8 and at[24] - at[16] == 16  # 50 % for 16 f, 200 % for 8 f: no jump at 16
    times = [t for t, _v, _i in read_time_map(node)]
    assert len(times) == len(set(times))


def test_reverse_falls_and_edges_reach_the_asset_ends(written):
    back = read_time_map(written["nodes"]["Back"])
    assert all(b[1] < a[1] for a, b in zip(back, back[1:])) and back[0][1] == Fraction(curve_cut.FRAMES, 24) and back[-1][1] == 0
    edge = read_time_map(written["nodes"]["Edge"])
    assert written["nodes"]["Edge"].attrib["start"] == "0s" and edge[0][:2] == (0, 0)  # no head: it starts on frame 0
    tail = read_time_map(written["nodes"]["Tail"])
    assert tail[-1][1] == Fraction(curve_cut.FRAMES, 48)  # 48 fps clip ends on the asset's end: no tail point past it
    for label, node in written["nodes"].items():
        values = [v for _t0, v, _i in read_time_map(node)]
        assert min(values) >= 0 and max(values) <= Fraction(curve_cut.FRAMES) * written["rates"][node.attrib["ref"]], label


def test_frame_sampling_is_kept(written):
    want = {"Ramp": "floor", "Hold": "frame-blending", "Smooth": "optical-flow", "Back": "floor"}
    for label, sampling in want.items():
        assert written["nodes"][label].find("timeMap").attrib["frameSampling"] == sampling


def test_the_package_verifier_passes(written):
    verify = support.submodule("export_verify").verify
    doc = written["doc"]
    report = verify(written["path"], ffprobe=Path("ffprobe"), expected_spine_clips=doc.expected_spine_clips,
                    expected_music_clips=0, decode=False, expected_retimed=doc.expected_retimed, expected_transitions=0)
    assert report["ok"], report["failures"]
    assert report["retimed_clips"] == len(curve_cut.CLIPS) and report["dtd_valid"]


def test_the_curved_fcpxml_is_valid_against_apples_dtd(written):
    # Fail closed where the DTD is promised (CI, the gate and the owner's verify set FCPXML_DTD): the shared lookup
    # fails on a set path that is missing or carries another sha; only a machine without any pinned copy skips.
    dtd = pinned_fcpxml_dtd()
    if dtd is None:
        pytest.skip("the pinned FCPXML 1.9 DTD is not cached (ci/fetch-fcpxml-dtd.py fetches it)")
    spec = importlib.util.spec_from_file_location("dtd_validate_curve", repository_root() / "checks" / "lib" / "dtd_validate.py")
    validator = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = validator
    try:
        spec.loader.exec_module(validator)
    finally:
        sys.modules.pop(spec.name, None)
    assert validator.validate(validator.parse_dtd(dtd.read_text(encoding="utf-8")), written["path"]) == []
