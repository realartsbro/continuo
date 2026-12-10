"""Lane w23-bins (CUT-180): a nested cut plays and exports exactly.

The fixture cut "cut-mixed" (V1 92 f with a gap, a still and a 48 fps take; V2 overlay; song lane; clip sound) is
nested whole into an empty cut, and a trimmed part of it into another. The film of the outer cut must be the inner
cut's film frame for frame (lossless renders compared by decoded bytes) and carry the same sound; the trimmed nest
shows the inner frames of its range; the interchange formats carry the cut, and the EDL warns that it flattened it.
Reference: Resolve renders a nested timeline as the inner timeline.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest

from tests.backend.fixtures.timeline_export import support
from tests.backend.helpers import ffmpeg_path, pinned_fcpxml_dtd

FFMPEG = ffmpeg_path()
FFPROBE = FFMPEG.with_name("ffprobe.exe" if FFMPEG.suffix.lower() == ".exe" else "ffprobe")


def nested_document(document, *, source_in=0, duration=92, name="Film"):
    doc = copy.deepcopy(document)
    state = doc["state"]
    inner = state["timelines"][0]
    outer = copy.deepcopy(inner)
    outer.update({"id": "tl_film", "name": name, "markers": [], "transitions": []})
    for track in outer["tracks"]:
        if track["kind"] == "video":
            track["items"] = []
        elif track["kind"] == "music":
            track["music"] = None
    outer["tracks"][0]["items"] = [{
        "id": "n1", "type": "clip", "duration_frames": duration, "source": {"kind": "cut", "ref": inner["id"]},
        "source_in_frame": source_in, "source_rate": inner["rate"],
        "media_info": {"frames": 92, "width": 1280, "height": 704, "has_audio": False},
        "audio": "off", "enabled": True, "label": inner["name"], "note": "", "anchors": {"in": None, "out": None}}]
    state["timelines"].append(outer)
    state["active"] = "tl_film"
    doc["schema"] = "studio.timeline/1.1"
    return doc


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    pkg = support.load_package()
    root = tmp_path_factory.mktemp("w23-nest")
    sources = support.make_sources(FFMPEG, root / "media")
    music_sha = hashlib.sha256(sources["music"].read_bytes()).hexdigest()
    resolver = support.resolver_for(pkg, sources, music_sha, FFPROBE)
    document = support.fixture_document(music_sha=music_sha)
    render = support.submodule("render_film")
    films = {}
    for key, doc in {"inner": document, "nested": nested_document(document), "part": nested_document(document, source_in=20, duration=50)}.items():
        plan = pkg.build_plan(doc, resolver)
        films[key] = (plan, render.render_film(plan, root / f"{key}.mp4", ffmpeg=FFMPEG, ffprobe=FFPROBE, quality="lossless"), root / f"{key}.mp4")
    return {"pkg": pkg, "root": root, "films": films, "document": document, "resolver": resolver, "music_sha": music_sha}


def test_the_plan_of_a_nested_cut_is_the_inner_cuts_pieces(env):
    inner, nested = env["films"]["inner"][0], env["films"]["nested"][0]
    assert [c.duration for c in nested.storyline] == [c.duration for c in inner.storyline]
    assert [c.id for c in nested.storyline_clips] == ["n1~" + c.id for c in inner.storyline_clips]
    assert [(c.record_start, c.duration, c.source_in) for c in nested.overlays] == [(c.record_start, c.duration, c.source_in) for c in inner.overlays]
    assert nested.music is not None and (nested.music.record_start, nested.music.duration) == (inner.music.record_start, inner.music.duration)


def test_the_film_of_a_nested_cut_equals_the_inner_cuts_film_frame_for_frame(env):
    _p, inner, inner_path = env["films"]["inner"]
    _q, nested, nested_path = env["films"]["nested"]
    assert inner.frames == nested.frames == 92
    frames = list(range(0, 92, 1))
    a = support.frames_raw(FFMPEG, inner_path, frames)
    b = support.frames_raw(FFMPEG, nested_path, frames)
    assert [hashlib.sha256(x).hexdigest() for x in a] == [hashlib.sha256(x).hexdigest() for x in b]
    sa, sb = support.audio_mono(FFMPEG, inner_path), support.audio_mono(FFMPEG, nested_path)
    assert sa.size == sb.size and float(abs(sa - sb).max()) < 1e-3  # the same mix (AAC-free lossless audio path)


def test_a_trimmed_nest_shows_the_inner_frames_of_its_range(env):
    _p, part, part_path = env["films"]["part"]
    assert part.frames == 50
    inner_path = env["films"]["inner"][2]
    a = support.frames_raw(FFMPEG, inner_path, list(range(20, 70)))
    b = support.frames_raw(FFMPEG, part_path, list(range(0, 50)))
    assert [hashlib.sha256(x).hexdigest() for x in a] == [hashlib.sha256(x).hexdigest() for x in b]


def test_frames_past_a_shrunken_inner_cut_are_black(env):
    doc = nested_document(env["document"])
    inner = doc["state"]["timelines"][0]
    inner["tracks"][0]["items"] = inner["tracks"][0]["items"][:2]  # 50 f left; the nest stays 92 f (Resolve)
    inner["tracks"][1]["items"] = []
    for track in inner["tracks"]:
        if track["kind"] == "music":
            track["music"] = None
    plan = env["pkg"].build_plan(doc, env["resolver"])
    assert plan.total_frames == 92
    assert [(c.kind, c.duration) for c in plan.storyline][-1] == ("gap", 42)


def test_a_disabled_nest_is_black_and_silent(env):
    doc = nested_document(env["document"])
    doc["state"]["timelines"][1]["tracks"][0]["items"][0]["enabled"] = False
    plan = env["pkg"].build_plan(doc, env["resolver"])
    assert all(c.kind == "gap" for c in plan.storyline) and plan.total_frames == 92 and plan.music is None and not plan.overlays


def test_interchange_writes_the_nest_and_warns_that_it_is_flattened(env, tmp_path):
    exporter = support.submodule("export_package")
    doc = nested_document(env["document"])
    plan = env["pkg"].build_plan(doc, env["resolver"])
    assert plan.nests == ["Cut 01"] or plan.nests == [env["document"]["state"]["timelines"][0]["name"]]
    for kind in ("edl", "otio", "fcp7", "fcpxml"):
        out = tmp_path / kind
        out.mkdir()
        result = exporter.export_package(plan, out, kind, ffmpeg=FFMPEG, ffprobe=FFPROBE)
        readme = (result.folder / "README.txt").read_text(encoding="utf-8")
        assert result.manifest["verification"] is None or result.manifest["verification"].get("ok", True), kind
        assert "nested_flattened" in readme, kind


def test_a_transition_into_a_nest_is_refused_by_name(env):
    doc = nested_document(env["document"])
    film = doc["state"]["timelines"][1]
    film["tracks"][0]["items"].insert(0, copy.deepcopy(env["document"]["state"]["timelines"][0]["tracks"][0]["items"][0]) | {"id": "x0"})
    film["transitions"] = [{"id": "t1", "kind": "dissolve", "left": "x0", "right": "n1", "duration_frames": 2, "alignment": "center"}]
    with pytest.raises(Exception) as exc:
        env["pkg"].build_plan(doc, env["resolver"])
    assert getattr(exc.value, "code", "") == "nested_transition"


def _x_film_with_lead(env):
    """Film = a clip of its own, then the nested cut: the nest is one item among others."""
    doc = nested_document(env["document"])
    film = doc["state"]["timelines"][1]
    lead = copy.deepcopy(next(i for i in env["document"]["state"]["timelines"][0]["tracks"][0]["items"] if i["type"] == "clip"))
    film["tracks"][0]["items"].insert(0, lead | {"id": "x0"})
    return doc


def test_otio_keeps_the_nested_cut_as_a_nested_stack(env, tmp_path):
    """OTIO's nested timeline: V1 holds a Stack.1 named after the nested cut, whose one Video track holds the cut's V1."""
    import json
    exporter = support.submodule("export_package")
    plan = env["pkg"].build_plan(_x_film_with_lead(env), env["resolver"])
    result = exporter.export_package(plan, tmp_path, "otio", ffmpeg=FFMPEG, ffprobe=FFPROBE)
    assert result.manifest["verification"]["ok"] is True and result.manifest["verification"]["nested_stacks"] == 1
    doc = json.loads(next(result.folder.glob("*.otio")).read_text(encoding="utf-8"))
    v1 = doc["tracks"]["children"][0]["children"]
    assert [c["OTIO_SCHEMA"] for c in v1] == ["Clip.2", "Stack.1"]
    nest = v1[1]
    inner_v1 = env["films"]["inner"][0].storyline
    assert nest["name"] == env["document"]["state"]["timelines"][0]["name"] and nest["metadata"]["studio"]["id"] == "n1"
    assert nest["source_range"]["duration"]["value"] == 92
    track = nest["children"][0]
    assert track["kind"] == "Video" and [c["OTIO_SCHEMA"] for c in track["children"] if c["OTIO_SCHEMA"] != "Transition.1"] == ["Gap.1" if c.kind == "gap" else "Clip.2" for c in inner_v1]
    assert "nested stack" in (result.folder / "README.txt").read_text(encoding="utf-8")


def test_fcp7_keeps_the_nested_cut_as_a_nested_sequence(env, tmp_path):
    """xmeml's nest (Premiere): a V1 clipitem holding a <sequence> named after the cut, its clips at frames from 0."""
    import xml.etree.ElementTree as ET
    exporter = support.submodule("export_package")
    plan = env["pkg"].build_plan(_x_film_with_lead(env), env["resolver"])
    result = exporter.export_package(plan, tmp_path, "fcp7", ffmpeg=FFMPEG, ffprobe=FFPROBE)
    assert result.manifest["verification"]["ok"] is True and result.manifest["verification"]["nested_sequences"] == 1
    root = ET.parse(next(result.folder.glob("*.xml"))).getroot()
    v1 = root.find("sequence/media/video/track")
    items = v1.findall("clipitem")
    assert len(items) == 2 and items[0].find("sequence") is None
    nest = items[1].find("sequence")
    lead = plan.storyline[0].duration
    assert (items[1].findtext("name"), int(items[1].findtext("start")), int(items[1].findtext("end"))) == (env["document"]["state"]["timelines"][0]["name"], lead, lead + 92)
    assert nest is not None and nest.findtext("duration") == "92"
    inner = [c for c in env["films"]["inner"][0].storyline if c.kind == "clip"]
    starts = [int(c.findtext("start")) for c in nest.findall("media/video/track/clipitem")]
    assert starts == [c.record_start for c in inner]
    assert "nested sequence" in (result.folder / "README.txt").read_text(encoding="utf-8")


def test_fcpxml_keeps_the_nested_cut_as_a_compound_clip(env, tmp_path):
    """Final Cut's compound clip: a <media> resource with the cut's own sequence, placed on the spine by <ref-clip>."""
    import xml.etree.ElementTree as ET
    exporter = support.submodule("export_package")
    plan = env["pkg"].build_plan(_x_film_with_lead(env), env["resolver"])
    result = exporter.export_package(plan, tmp_path, "fcpxml", ffmpeg=FFMPEG, ffprobe=FFPROBE)
    assert result.manifest["verification"]["ok"] is True and result.manifest["verification"]["compound_clips"] == 1
    path = next(result.folder.glob("*.fcpxml"))
    root = ET.parse(path).getroot()
    spine = root.find("./library/event/project/sequence/spine")
    assert [n.tag for n in spine] == ["asset-clip", "ref-clip"]
    media = root.find(f"./resources/media[@id='{spine[1].attrib['ref']}']")
    name = env["document"]["state"]["timelines"][0]["name"]
    assert media is not None and media.attrib["name"] == spine[1].attrib["name"] == name
    inner = [n for n in media.find("sequence/spine") if n.tag in {"asset-clip", "gap"}]
    assert [("gap" if c.kind == "gap" else "asset-clip") for c in env["films"]["inner"][0].storyline] == [n.tag for n in inner]
    assert "compound clip" in (result.folder / "README.txt").read_text(encoding="utf-8")
    # The pinned FCPXML 1.9 DTD (fail closed, as test_w14_dlv_timecode): the compound clip is valid FCPXML.
    import importlib.util
    import sys
    dtd = pinned_fcpxml_dtd()
    assert dtd is not None, "the pinned FCPXML 1.9 DTD is missing (set FCPXML_DTD or run ci/fetch-fcpxml-dtd.py; fail closed)"
    spec = importlib.util.spec_from_file_location("dtd_validate_w23", Path(__file__).resolve().parents[2] / "checks" / "lib" / "dtd_validate.py")
    validator = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = validator
    try:
        spec.loader.exec_module(validator)
    finally:
        sys.modules.pop(spec.name, None)
    assert validator.validate(validator.parse_dtd(dtd.read_text(encoding="utf-8")), path) == []
