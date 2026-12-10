"""w14-dlv item 1 (CUT-060, CUT-063): drop-frame timecode follows the rate in FCPXML and EDL.

Reference: Apple's FCPXML 1.9 DTD (``sequence tcFormat (DF | NDF)``), CMX 3600 (``FCM: DROP FRAME``
with ``;`` before the frames) and SMPTE 12M's drop rule (29.97: frame numbers 0 and 1 are skipped
at every minute except each tenth; 59.94: 0-3). Resolve defaults a 29.97 / 59.94 project to drop
frame; every other rate has only non-drop timecode.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

from tests.backend.fixtures.timeline_export import support
from tests.backend.helpers import ffmpeg_path, pinned_fcpxml_dtd

FFMPEG = ffmpeg_path()
FFPROBE = FFMPEG.with_name("ffprobe.exe" if FFMPEG.suffix.lower() == ".exe" else "ffprobe")
assert FFMPEG.is_file() and FFPROBE.is_file(), "ffmpeg and ffprobe are required (fail closed, never skipped)"
REPO = Path(__file__).resolve().parents[2]
RATES = {"23.976": (24000, 1001), "25": (25, 1), "29.97": (30000, 1001)}
TC = re.compile(r"\b\d\d[:;]\d\d[:;]\d\d[:;]\d\d\b")


def _doc(rate, *, start_tc=1799, tc_format=None):
    clip = {"id": "a", "type": "clip", "duration_frames": 12, "source": {"kind": "take", "ref": "take_a24"}, "source_in_frame": 5,
            "source_rate": {"num": 24, "den": 1}, "audio": "off", "enabled": True, "label": "A", "note": ""}
    tl = {"id": "tl", "name": "Rate", "rate": {"num": rate[0], "den": rate[1]}, "format": {"width": 1280, "height": 704, "fit": "fit"},
          "start_tc_frame": start_tc, "transitions": [], "markers": [{"id": "m1", "frame": 3, "name": "Beat", "note": "", "duration_frames": 1}],
          "tracks": [{"id": "V1", "kind": "video", "role": "storyline", "enabled": True, "locked": False, "items": [clip]}]}
    if tc_format is not None:
        tl["tc_format"] = tc_format
    return {"schema": "studio.timeline/1", "state": {"active": "tl", "timelines": [tl], "slots": []}}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    pkg = support.load_package()
    root = tmp_path_factory.mktemp("w14tc")
    sources = support.make_sources(FFMPEG, root / "media")
    sha = hashlib.sha256(sources["music"].read_bytes()).hexdigest()
    resolver = support.resolver_for(pkg, sources, sha, FFPROBE)
    export = support.submodule("export_package").export_package
    out = {}
    for label, rate in RATES.items():
        plan = pkg.build_plan(_doc(rate), resolver)
        for kind in ("fcpxml", "edl", "fcp7"):
            result = export(plan, root / "out", kind, ffmpeg=FFMPEG, ffprobe=FFPROBE)
            out[(label, "manifest", kind)] = result.manifest
            out[(label, kind)] = result.folder / result.manifest["files"][kind]["name"]
    plan = pkg.build_plan(_doc(RATES["29.97"], tc_format="NDF"), resolver)
    for kind in ("fcpxml", "edl"):
        result = export(plan, root / "out", kind, ffmpeg=FFMPEG, ffprobe=FFPROBE)
        out[("29.97 NDF", kind)] = result.folder / result.manifest["files"][kind]["name"]
    return {"pkg": pkg, "resolver": resolver, "out": out}


def _dtd() -> Path:
    path = pinned_fcpxml_dtd()
    assert path is not None, "the pinned FCPXML 1.9 DTD is missing (set FCPXML_DTD or run ci/fetch-fcpxml-dtd.py; fail closed)"
    return path


def _validator():
    spec = importlib.util.spec_from_file_location("dtd_validate_w14", REPO / "checks" / "lib" / "dtd_validate.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def _sequence(path: Path) -> ET.Element:
    return ET.parse(path).getroot().find(".//sequence")


@pytest.mark.parametrize("label,want", [("23.976", "NDF"), ("25", "NDF"), ("29.97", "DF"), ("29.97 NDF", "NDF")])
def test_fcpxml_tc_format_follows_the_rate_and_validates(env, label, want):
    path = env["out"][(label, "fcpxml")]
    assert _sequence(path).attrib["tcFormat"] == want
    validator = _validator()
    errors = validator.validate(validator.parse_dtd(_dtd().read_text(encoding="utf-8")), path)
    print(f"DTD {label}: {path.name} errors={errors}")
    assert errors == []


def test_drop_frame_numbers_follow_smpte_12m(env):
    tb = support.submodule("timebase")
    r = Fraction(30000, 1001)
    assert tb.timecode(1799, r, drop=True) == "00:00:59;29"
    assert tb.timecode(1800, r, drop=True) == "00:01:00;02"
    assert tb.timecode(17982, r, drop=True) == "00:10:00;00"  # every tenth minute keeps ;00 and ;01
    assert tb.timecode(17981, r, drop=True) == "00:09:59;29"
    assert tb.timecode(3600, Fraction(60000, 1001), drop=True) == "00:01:00;04"
    for frame in (0, 1799, 1800, 1801, 17981, 17982, 107892, 107891, 2589407):
        assert tb.timecode_frames(tb.timecode(frame, r, drop=True), r) == frame
    assert tb.timecode(1800, r) == "00:01:00:00"  # non-drop stays as it was
    assert tb.is_drop_rate(r) and tb.is_drop_rate(Fraction(60000, 1001))
    assert not any(tb.is_drop_rate(Fraction(*x)) for x in ((24000, 1001), (25, 1), (30, 1), (24, 1), (50, 1)))


def test_edl_of_a_2997_timeline_is_drop_frame(env):
    text = env["out"][("29.97", "edl")].read_text(encoding="utf-8")
    print(text)
    assert "FCM: DROP FRAME" in text and "NON-DROP" not in text
    codes = TC.findall(text)
    assert codes and all(code[8] == ";" and ":" not in code[8:] for code in codes), codes
    event = next(line for line in text.splitlines() if line.startswith("001 "))
    rec_in, rec_out = TC.findall(event)[2:4]
    assert (rec_in, rec_out) == ("00:00:59;29", "00:01:00;13")  # 1799 + 12 frames, ;00 and ;01 skipped
    tb = support.submodule("timebase")
    r = Fraction(30000, 1001)
    assert (tb.timecode_frames(rec_in, r), tb.timecode_frames(rec_out, r)) == (1799, 1811)
    plan = env["pkg"].build_plan(_doc(RATES["29.97"]), env["resolver"])
    report = support.submodule("export_edl").verify_edl(text, plan)
    assert report["ok"], report


@pytest.mark.parametrize("label", ["23.976", "25", "29.97 NDF"])
def test_edl_of_other_rates_stays_non_drop(env, label):
    text = env["out"][(label, "edl")].read_text(encoding="utf-8")
    assert "FCM: NON-DROP FRAME" in text and "FCM: DROP FRAME" not in text
    assert all(";" not in code for code in TC.findall(text))


def test_plan_tc_format_default_and_override(env):
    pkg, resolver = env["pkg"], env["resolver"]
    assert pkg.build_plan(_doc(RATES["29.97"]), resolver).drop_frame is True
    assert pkg.build_plan(_doc(RATES["29.97"], tc_format="NDF"), resolver).drop_frame is False
    assert pkg.build_plan(_doc(RATES["25"], tc_format="DF"), resolver).drop_frame is False  # 25 has no drop frame
    with pytest.raises(Exception) as caught:
        pkg.build_plan(_doc(RATES["29.97"], tc_format="drop"), resolver)
    assert getattr(caught.value, "code", "") == "invalid_timeline"


@pytest.mark.parametrize("label,want,start", [("29.97", "DF", "00:00:59;29"), ("25", "NDF", "00:01:11:24")])
def test_fcp7_and_manifest_carry_the_same_timecode_mode(env, label, want, start):
    node = ET.parse(env["out"][(label, "fcp7")]).getroot().find("./sequence/timecode")
    assert (node.findtext("displayformat"), node.findtext("string"), node.findtext("frame")) == (want, start, "1799")
    assert env["out"][(label, "manifest", "fcpxml")]["tc_format"] == want
