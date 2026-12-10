"""Volume automation in the export (lane fs-duck): mix, stems, loudness, FCPXML / FCP7 / OTIO.

Fixture: the cut-mixed sound cut of test_timeline_export_sound (A2 music s1 = song.flac 330 Hz from
source frame 12 at record 0..80, track gain -4 dB) with volume keys on s1 at source frames
20: 0 dB, 26: -12 dB, 50: -12 dB, 64: 0 dB, 80: -3 dB (record 8, 14, 38, 52, 68; held -3 dB to 80).

* render_mix: with A2 solo, music.wav keyed == music.wav unkeyed x an independent numpy envelope
  (dB linear between keys in record samples, held outside) within 1e-4 at every sample.
* The stems still sum to the mix; music_dry=True adds audio/music-dry.wav = the unkeyed music stem.
* film.mp4 of the keyed cut is still -14 LUFS (two-pass) within 0.5 LU and <= -1 dBTP.
* FCPXML: <keyframeAnimation> on adjust-volume/amount, keyframe time = source frame / 24 s, value =
  gain + key dB, linear; valid against Apple's FCPXML 1.9 DTD (the gate's pinned copy).
* FCP7: Audio Levels keyframes, read back as dB at every key within 0.01 dB, every point between
  within 0.5 dB of the dB-linear mix (FCP7 interpolates linear gain); OTIO: metadata volume_keys.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction

import numpy as np
import pytest

from tests.backend.fixtures.timeline_export import support
from tests.backend.helpers import pinned_fcpxml_dtd, repository_root
from tests.backend.test_timeline_export_sound import FFMPEG, FFPROBE, SAMPLES, _ebur128, _wav, _with_sound, env  # noqa: F401

pytestmark = pytest.mark.skipif(not FFMPEG.is_file() or not FFPROBE.is_file(), reason="ffmpeg is required")

KEYS = [(20, 0), (26, -12), (50, -12), (64, 0), (80, -3)]
SOURCE_IN = 12


def _keyed(document, keys=KEYS, **overrides):
    def add(timeline):
        for track in timeline["tracks"]:
            if track["id"] in overrides:
                track.update(overrides[track["id"]])
            for item in track.get("items") or ():
                if item.get("id") == "s1":
                    item["volume_keys"] = [{"source_frame": f, "gain_db": g, "auto": f != 80} for f, g in keys]
    return support.mutate(document, add)


def _export(env, document, folder, kind="film", **extra):
    return env["exporter"].export_package(env["pkg"].build_plan(document, env["resolver"]), folder, kind, ffmpeg=FFMPEG, ffprobe=FFPROBE, **extra)


def independent_envelope(n: int) -> np.ndarray:
    """dB per record sample of s1 (record 0 = source frame 12; 2000 samples per frame), linear between keys."""
    xs = [(f - SOURCE_IN) * 2000 for f, _g in KEYS]
    db = np.empty(n)
    for i in range(n):
        if i <= xs[0]:
            db[i] = KEYS[0][1]
        elif i >= xs[-1]:
            db[i] = KEYS[-1][1]
        else:
            k = next(j for j in range(len(xs) - 1) if xs[j] <= i <= xs[j + 1])
            db[i] = KEYS[k][1] + (KEYS[k + 1][1] - KEYS[k][1]) * (i - xs[k]) / (xs[k + 1] - xs[k])
    return 10 ** (db / 20)


@pytest.fixture(scope="module")
def solo(env, tmp_path_factory):
    root = tmp_path_factory.mktemp("duck-solo")
    plain = _export(env, _with_sound(env["base"], A2={"solo": True}), root / "plain")
    keyed = _export(env, _keyed(_with_sound(env["base"], A2={"solo": True})), root / "keyed")
    return {"plain": _wav(plain.folder / "audio" / "music.wav"), "keyed": _wav(keyed.folder / "audio" / "music.wav"),
            "keyed_mix": _wav(keyed.folder / "audio" / "mix.wav")}


def test_the_music_stem_carries_the_keys_sample_exactly(solo):
    plain, keyed = solo["plain"], solo["keyed"]
    assert len(plain) == len(keyed) == SAMPLES
    n = 80 * 2000  # s1 runs record 0..80
    expected = plain[:n] * independent_envelope(n)[:, None]
    error = float(np.max(np.abs(keyed[:n] - expected)))
    assert error <= 1e-4, error
    assert np.abs(keyed[n:]).max() < 1e-6  # nothing after the clip (solo: only A2)
    # Spot values on the 330 Hz level: -12 dB in the held duck, -3 dB on the hand key's hold.
    def ratio(a, b):
        return 20 * math.log10(support.band_energy(keyed[a:b, 0], 330) / support.band_energy(plain[a:b, 0], 330))
    assert ratio(30000, 74000) == pytest.approx(-12, abs=0.05)
    assert ratio(138000, 158000) == pytest.approx(-3, abs=0.05)
    assert ratio(0, 14000) == pytest.approx(0, abs=0.05)
    assert np.allclose(solo["keyed_mix"], keyed, atol=1e-6)


def test_stems_sum_to_the_mix_and_music_dry_is_the_music_without_keys(env, tmp_path):
    document = _keyed(env["document"])
    result = _export(env, document, tmp_path / "dry", music_dry=True)
    folder = result.folder / "audio"
    mix = _wav(folder / "mix.wav")
    total = _wav(folder / "dialogue.wav") + _wav(folder / "music.wav") + _wav(folder / "effects.wav")
    residual = 20 * math.log10(np.sqrt(np.mean((mix - total) ** 2)) / np.sqrt(np.mean(mix ** 2)))
    assert residual < -60, residual
    unkeyed_music = _wav(env["film"].folder / "audio" / "music.wav")
    dry = _wav(folder / "music-dry.wav")
    assert len(dry) == SAMPLES and float(np.max(np.abs(dry - unkeyed_music))) <= 1e-6
    assert float(np.max(np.abs(_wav(folder / "music.wav") - unkeyed_music))) > 0.01  # the stem itself is keyed
    assert result.manifest["files"]["audio:music-dry"]["name"] == "audio/music-dry.wav"
    keys = next(c for t in result.manifest["sound_tracks"] for c in t["clips"] if c["id"] == "s1")["volume_keys"]
    assert keys == [{"source_frame": f, "gain_db": g} for f, g in KEYS]
    lufs, peak = _ebur128(result.folder / result.manifest["files"]["film"]["name"])
    assert abs(lufs + 14) <= 0.5 and peak <= -1.0, (lufs, peak)
    assert "audio:music-dry" not in env["film"].manifest["files"]  # default: no dry stem


def _interchange(env, kind, tmp_path):
    result = _export(env, _keyed(env["document"]), tmp_path, kind)
    assert result.manifest["verification"]["ok"], result.manifest["verification"]["failures"]
    return result, (result.folder / result.manifest["files"][kind]["name"]).read_text(encoding="utf-8")


def test_fcpxml_carries_the_keys_as_adjust_volume_keyframes(env, tmp_path):
    result, text = _interchange(env, "fcpxml", tmp_path)
    s1 = next(c for c in ET.fromstring(text).iter("asset-clip") if c.attrib.get("name") == "s1")
    volume = s1.find("adjust-volume")
    assert volume.attrib["amount"] == "-4dB"
    frames = volume.findall("param/keyframeAnimation/keyframe")
    assert [k.attrib["time"] for k in frames] == [f"{f}/24s" for f, _g in KEYS]  # clip media time, like start="12/24s"
    assert [k.attrib["value"] for k in frames] == [f"{-4 + g:g}dB" for _f, g in KEYS]
    assert all(k.attrib["interp"] == "linear" and k.attrib["curve"] == "linear" for k in frames)
    # Round trip: (record frame, dB over the clip gain) read back equals the document's keys.
    start = Fraction(s1.attrib["start"][:-1])
    back = [(int((Fraction(k.attrib["time"][:-1]) - start) * 24 + SOURCE_IN), float(k.attrib["value"][:-2]) + 4) for k in frames]
    assert back == [(f, float(g)) for f, g in KEYS]
    unkeyed = [c for c in ET.fromstring(text).iter("asset-clip") if c.attrib.get("name") == "v1"][0]
    assert unkeyed.find("adjust-volume/param/keyframeAnimation") is None  # only keyed clips change


def test_the_keyed_fcpxml_is_valid_against_apples_dtd(env, tmp_path):
    # Fail closed where the DTD is promised (CI, the gate and the owner's verify set FCPXML_DTD): the shared lookup
    # fails on a set path that is missing or carries another sha; only a machine without any pinned copy skips.
    dtd = pinned_fcpxml_dtd()
    if dtd is None:
        pytest.skip("the pinned FCPXML 1.9 DTD is not cached (ci/fetch-fcpxml-dtd.py fetches it)")
    spec = importlib.util.spec_from_file_location("dtd_validate_under_test", repository_root() / "checks" / "lib" / "dtd_validate.py")
    validator = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = validator  # its dataclasses look their module up
    try:
        spec.loader.exec_module(validator)
    finally:
        sys.modules.pop(spec.name, None)
    result, _text = _interchange(env, "fcpxml", tmp_path)
    parsed = validator.parse_dtd(dtd.read_text(encoding="utf-8"))
    assert validator.validate(parsed, result.folder / result.manifest["files"]["fcpxml"]["name"]) == []
    assert result.manifest["verification"]["dtd_valid"] is True


def test_fcp7_audio_levels_keyframes_read_back_as_the_keys(env, tmp_path):
    _result, text = _interchange(env, "fcp7", tmp_path)
    tracks = {t.attrib["MZ.TrackName"]: t for t in ET.fromstring(text).findall("sequence/media/audio/track") if "MZ.TrackName" in t.attrib}
    s1 = tracks["A2 music"].findall("clipitem")[0]
    in_frame = int(s1.findtext("in"))
    assert in_frame == SOURCE_IN
    points = [(int(k.findtext("when")), float(k.findtext("value"))) for k in s1.findall("filter/effect/parameter/keyframe")]
    db = {when - in_frame: 20 * math.log10(value) + 4 for when, value in points}
    for frame, gain in KEYS:  # every key, at its record frame from the clip's in point
        assert db[frame - SOURCE_IN] == pytest.approx(gain, abs=0.01), (frame, db)
    assert db[0] == pytest.approx(0, abs=0.01) and db[80] == pytest.approx(-3, abs=0.01)  # held to the clip's edges
    # FCP7 draws straight lines in linear Level between keyframes: the subdivision keeps that line
    # within 0.5 dB of the dB-linear mix at every frame.
    whens = sorted(db)
    for a, b in zip(whens, whens[1:]):
        for frame in range(a, b + 1):
            level = 10 ** (db[a] / 20) + (10 ** (db[b] / 20) - 10 ** (db[a] / 20)) * (frame - a) / (b - a)
            truth = 20 * math.log10(independent_envelope(frame * 2000 + 1)[-1])
            assert abs(20 * math.log10(level) - truth) <= 0.5, (frame, 20 * math.log10(level), truth)


def test_otio_carries_the_keys_in_studio_metadata(env, tmp_path):
    _result, text = _interchange(env, "otio", tmp_path)
    tracks = {t["name"]: t for t in json.loads(text)["tracks"]["children"]}
    s1 = next(c for c in tracks["A2 music"]["children"] if c["OTIO_SCHEMA"] == "Clip.2")
    assert s1["metadata"]["studio"]["volume_keys"] == [{"source_frame": f, "gain_db": g} for f, g in KEYS]
    v1 = next(c for c in tracks["A1 dialogue"]["children"] if c["OTIO_SCHEMA"] == "Clip.2")
    assert "volume_keys" not in v1["metadata"]["studio"]
