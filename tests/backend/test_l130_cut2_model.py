"""Lane l130-cut2 item 1 (CUT-154, CUT-126): the clip transform of Cut part 2 in the data model.

A V1 picture clip's ``frame`` gains rotation, crop edges, opacity, shake and keyframe tracks
(``frame_math.py`` documents the shape). These tests pin:

* a part-1 clip (zoom/x/y and one move, with or without a split's ``move.part``) reads exactly as before on every
  record frame, and its move turned into keys (``frame_math.migrate``) gives the same exact value on every frame;
* keys at any record frame (also before the clip's first and after its last), easing per key (linear, smooth, hold);
* validation of every range, the refusal said in words that name the field and the allowed range;
* split and trim keep every frame of every value, shake included;
* set_frame sets the new values, whole key tracks, one key (``key``) and removes one (``remove_key``); a key on
  zoom/x/y of a clip with a move turns the move into keys first, without changing any other frame.
"""
from __future__ import annotations

import copy
import importlib
import json
from fractions import Fraction

import pytest

from tests.backend.test_timeline_ops import FIXTURES, _load

ops, schema, _document = _load()
fm = importlib.import_module("film_suite_timeline_under_test.frame_math")
RATE = Fraction(24)
NEUTRAL2 = {"rotate": 0, "opacity": 1000, "crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0, "shake_amp": 0}


def _state(duration, frame):
    base = json.loads((FIXTURES / "frame.json").read_text(encoding="utf-8"))["states"]["s1"]
    state = copy.deepcopy(base)
    items = state["timelines"][0]["tracks"][0]["items"]
    still = next(i for i in items if i["id"] == "c5")
    still["duration_frames"] = duration
    if frame is not None:
        still["frame"] = copy.deepcopy(frame)
    state["timelines"][0]["tracks"] = [state["timelines"][0]["tracks"][0]]
    state["timelines"][0]["tracks"][0]["items"] = [still]
    state["timelines"][0]["markers"] = []
    schema.validate_state(state)
    return state


def _clips(state):
    return [i for i in state["timelines"][0]["tracks"][0]["items"] if i["type"] == "clip"]


def _all_frames(state):
    """Every record frame's transform over the storyline (the parts of a split in order)."""
    out = []
    for clip in _clips(state):
        for k in range(clip["duration_frames"]):
            out.append(fm.transform_at(clip.get("frame"), k, clip["duration_frames"], RATE))
    return out


MOVES = [
    {"zoom": 1000, "x": 0, "y": 0, "move": {"zoom": 1080, "x": 0, "y": 0, "ease": "smooth"}},
    {"zoom": 1000, "x": -300, "y": 200, "move": {"zoom": 8000, "x": 450, "y": -1000, "ease": "smooth"}},
    {"zoom": 2500, "x": 10, "y": 0, "move": {"zoom": 1000, "x": -10, "y": 7, "ease": "linear"}},
    {"fit": "fill", "zoom": 1500, "x": 250, "y": -100},
]


@pytest.mark.parametrize("frame", MOVES)
@pytest.mark.parametrize("duration", [1, 2, 24, 48])
def test_a_part1_clip_reads_exactly_as_before_on_every_frame(frame, duration):
    move = frame.get("move")
    for k in range(-2, duration + 2):
        got = fm.transform_at(frame, k, duration, RATE)
        p = fm.progress_of(frame, k, duration)
        for key in ("zoom", "x", "y"):
            want = Fraction(frame[key]) + (Fraction(move[key] - frame[key]) * p if move else 0)
            assert got[key] == want, (key, k)
        assert {key: got[key] for key in NEUTRAL2} == NEUTRAL2
        assert (got["shake_x"], got["shake_y"]) == (0.0, 0.0)


@pytest.mark.parametrize("frame", MOVES[:3])
@pytest.mark.parametrize("part", [None, (0, 48), (20, 48), (47, 48)])
def test_a_move_turned_into_keys_is_the_same_on_every_frame(frame, part):
    frame = copy.deepcopy(frame)
    duration = 48 if part is None else min(24, part[1] - part[0])
    if part is not None:
        frame["move"]["part"] = {"at": part[0], "of": part[1]}
    keyed = fm.migrate(frame, duration)
    assert "move" not in keyed and set(keyed["keys"]) == {"zoom", "x", "y"}
    assert fm.check_frame(keyed, "c.frame", duration) is None
    for k in range(-3, duration + 3):
        assert fm.transform_at(keyed, k, duration, RATE) == fm.transform_at(frame, k, duration, RATE), k


def test_keys_at_any_frame_with_easing_per_key():
    frame = {"zoom": 1000, "x": 0, "y": 0, "keys": {"rotate": [
        {"frame": -6, "value": -1000, "ease": "linear"}, {"frame": 0, "value": 0, "ease": "linear"},
        {"frame": 12, "value": 4500, "ease": "smooth"}, {"frame": 24, "value": 9000, "ease": "hold"},
        {"frame": 30, "value": 0, "ease": "linear"}]}}
    assert fm.check_frame(frame, "c.frame", 24) is None
    at = lambda k: fm.transform_at(frame, k, 24, RATE)["rotate"]  # noqa: E731
    assert at(-9) == -1000 and at(-3) == -500 and at(0) == 0 and at(6) == 2250
    assert at(18) == 4500 + 4500 * (Fraction(3, 4) - Fraction(1, 4))  # smoothstep(1/2) = 1/2
    assert at(15) == 4500 + 4500 * (3 * Fraction(1, 16) - 2 * Fraction(1, 64))
    assert at(24) == 9000 and at(29) == 9000, "hold keeps the value until the next key"
    assert at(30) == 0 and at(99) == 0
    one = {"zoom": 1000, "x": 0, "y": 0, "keys": {"opacity": [{"frame": 5, "value": 500, "ease": "linear"}]}}
    assert [fm.transform_at(one, k, 24, RATE)["opacity"] for k in (0, 5, 23)] == [500, 500, 500]


def test_static_values_and_crop_and_shake_read_back():
    frame = {"zoom": 1000, "x": 0, "y": 0, "rotate": 9000, "opacity": 500,
             "crop": {"left": 40, "top": 0, "right": 10, "bottom": 2},
             "shake": {"amp": 12, "freq": 250, "seed": 7}}
    assert fm.check_frame(frame, "c.frame", 24) is None
    got = fm.transform_at(frame, 3, 24, RATE)
    assert (got["rotate"], got["opacity"], got["crop_left"], got["crop_right"], got["crop_bottom"]) == (9000, 500, 40, 10, 2)
    shakes = [fm.transform_at(frame, k, 24, RATE) for k in range(48)]
    xs, ys = [s["shake_x"] for s in shakes], [s["shake_y"] for s in shakes]
    assert max(map(abs, xs)) <= 12 + 1e-9 and max(map(abs, ys)) <= 12 + 1e-9
    assert max(xs) - min(xs) > 6 and max(ys) - min(ys) > 6, "a 12 px shake moves the picture"
    other = fm.transform_at({**frame, "shake": {"amp": 12, "freq": 250, "seed": 8}}, 3, 24, RATE)
    assert (other["shake_x"], other["shake_y"]) != (got["shake_x"], got["shake_y"]), "the seed changes the path"
    again = fm.transform_at(copy.deepcopy(frame), 3, 24, RATE)
    assert (again["shake_x"], again["shake_y"]) == (got["shake_x"], got["shake_y"]), "the same seed repeats exactly"


REFUSED = [
    ({"rotate": 36001}, "rotate: must be an integer in -36000..36000 (hundredths of a degree)"),
    ({"rotate": 1.5}, "rotate: must be an integer"),
    ({"opacity": 1001}, "opacity: must be an integer in 0..1000 (permille)"),
    ({"crop": {"left": -1, "top": 0, "right": 0, "bottom": 0}}, "crop.left: must be an integer in 0..8192 (pixels)"),
    ({"crop": {"left": 1, "top": 0}}, "crop: holds left, top, right and bottom"),
    ({"shake": {"amp": 501, "freq": 100, "seed": 1}}, "shake.amp: must be an integer in 0..500 (pixels)"),
    ({"shake": {"amp": 5, "freq": 0, "seed": 1}}, "shake.freq: must be an integer in 1..3000 (hundredths of a hertz)"),
    ({"shake": {"amp": 5, "freq": 100}}, "shake: holds amp, freq, seed and optionally at"),
    ({"keys": {"wobble": [{"frame": 0, "value": 1, "ease": "linear"}]}}, "keys.wobble: not a keyable value"),
    ({"keys": {"rotate": []}}, "keys.rotate: holds 1.."),
    ({"keys": {"rotate": [{"frame": 4, "value": 1, "ease": "linear"}, {"frame": 4, "value": 2, "ease": "linear"}]}},
     "keys.rotate[1].frame: keys rise strictly (frame 4 after frame 4)"),
    ({"keys": {"rotate": [{"frame": 0, "value": 1, "ease": "bounce"}]}}, "keys.rotate[0].ease: must be one of linear|smooth|hold"),
    ({"keys": {"opacity": [{"frame": 0, "value": 2000, "ease": "linear"}]}}, "keys.opacity[0].value: must be an integer in 0..1000 (permille)"),
    ({"keys": {"zoom": [{"frame": 0, "value": 900, "ease": "linear"}]}}, "keys.zoom[0].value: must be an integer in 1000..8000"),
    ({"keys": {"crop_left": [{"frame": 0, "value": 3, "ease": "linear"}]}}, None),
    ({"move": {"zoom": 1100, "x": 0, "y": 0, "ease": "smooth"}, "keys": {"zoom": [{"frame": 0, "value": 1000, "ease": "linear"}]}},
     "keys.zoom: a clip with a move has no keys on zoom, x or y"),
]


@pytest.mark.parametrize("extra,words", REFUSED, ids=[w or "ok" for _e, w in REFUSED])
def test_every_range_is_checked_and_a_refusal_says_why(extra, words):
    frame = {"zoom": 1000, "x": 0, "y": 0, **extra}
    why = fm.check_frame(frame, "c5.frame", 24)
    if words is None:
        assert why is None
        return
    assert why is not None and why.startswith("c5.frame.") and words in why, why
    state = _state(24, None)
    _clips(state)[0]["frame"] = frame
    with pytest.raises(schema.TimelineError) as caught:
        schema.validate_state(state)
    assert caught.value.code == "invalid_timeline" and words in str(caught.value)


KEYED = {"zoom": 1000, "x": 0, "y": 0, "opacity": 900, "crop": {"left": 0, "top": 8, "right": 0, "bottom": 0},
         "shake": {"amp": 6, "freq": 300, "seed": 11},
         "keys": {"rotate": [{"frame": 0, "value": 0, "ease": "smooth"}, {"frame": 47, "value": 9000, "ease": "linear"}],
                  "zoom": [{"frame": 0, "value": 1000, "ease": "linear"}, {"frame": 30, "value": 1200, "ease": "smooth"},
                           {"frame": 47, "value": 1100, "ease": "linear"}],
                  "shake_amp": [{"frame": 10, "value": 0, "ease": "linear"}, {"frame": 20, "value": 10, "ease": "hold"}]}}


@pytest.mark.parametrize("at", [1, 13, 30, 47])
def test_split_keeps_every_frame_of_every_value(at):
    whole = _state(48, KEYED)
    expected = _all_frames(whole)
    after, _ = ops.apply_op(whole, {"op": "split", "at_frame": at})
    assert _all_frames(after) == expected
    again, _ = ops.apply_op(after, {"op": "split", "at_frame": max(1, at // 2)}) if at > 1 else (after, None)
    assert _all_frames(again) == expected


def test_a_trim_of_the_in_edge_keeps_the_frames_that_stay():
    whole = _state(48, KEYED)
    expected = _all_frames(whole)
    after, _ = ops.apply_op(whole, {"op": "trim", "clip": "c5", "edge": "in", "delta": 9})
    assert _all_frames(after) == expected[9:]


def test_set_frame_sets_values_tracks_and_single_keys():
    state = _state(24, None)
    state, result = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "rotate": 900, "opacity": 500,
                                         "crop": {"left": 4, "top": 0, "right": 0, "bottom": 0},
                                         "shake": {"amp": 8, "freq": 200, "seed": 3}})
    frame = _clips(state)[0]["frame"]
    assert frame == {"zoom": 1000, "x": 0, "y": 0, "rotate": 900, "opacity": 500,
                     "crop": {"left": 4, "top": 0, "right": 0, "bottom": 0}, "shake": {"amp": 8, "freq": 200, "seed": 3}}
    assert result["frame"] == frame
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 24, "value": 9000}})
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 0, "value": 0, "ease": "linear"}})
    keys = _clips(state)[0]["frame"]["keys"]["rotate"]
    assert keys == [{"frame": 0, "value": 0, "ease": "linear"}, {"frame": 24, "value": 9000, "ease": "smooth"}]
    assert fm.transform_at(_clips(state)[0]["frame"], 12, 24, RATE)["rotate"] == 4500
    # a key on an existing frame replaces it; remove_key drops one; the last one removed drops the track
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 24, "value": 4500, "ease": "hold"}})
    assert _clips(state)[0]["frame"]["keys"]["rotate"][1] == {"frame": 24, "value": 4500, "ease": "hold"}
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "remove_key": {"name": "rotate", "frame": 24}})
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "remove_key": {"name": "rotate", "frame": 0}})
    assert "keys" not in _clips(state)[0]["frame"]
    # values back to neutral: the frame says nothing and goes, so the document is the one before
    state, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "rotate": 0, "opacity": 1000, "crop": None, "shake": None})
    assert "frame" not in _clips(state)[0]


def test_a_key_on_zoom_of_a_part1_move_turns_the_move_into_keys_first():
    state = _state(48, MOVES[0])
    before = _all_frames(state)
    after, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 10, "value": 500}})
    assert _clips(after)[0]["frame"]["move"] == MOVES[0]["move"], "a key on another value leaves the move as it is"
    after, _ = ops.apply_op(state, {"op": "set_frame", "clip": "c5", "key": {"name": "zoom", "frame": 60, "value": 1080, "ease": "linear"}})
    frame = _clips(after)[0]["frame"]
    assert "move" not in frame and [k["frame"] for k in frame["keys"]["zoom"]] == [0, 47, 60]
    assert _all_frames(after) == before, "the move's frames stay; the new key lies after the clip"


@pytest.mark.parametrize("op,words", [
    ({"rotate": 40000}, "rotate must be an integer in -36000..36000"),
    ({"opacity": -1}, "opacity must be an integer in 0..1000"),
    ({"key": {"name": "spin", "frame": 0, "value": 1}}, "key.name must be one of"),
    ({"key": {"name": "rotate", "frame": 0}}, "key holds name, frame, value and optionally ease"),
    ({"remove_key": {"name": "rotate", "frame": 3}}, "has no rotate key on frame 3"),
    ({"shake": {"amp": 3}}, "shake holds amp, freq, seed"),
])
def test_set_frame_refuses_in_words(op, words):
    state = _state(24, None)
    with pytest.raises(schema.TimelineError) as caught:
        ops.apply_op(state, {"op": "set_frame", "clip": "c5", **op})
    assert caught.value.code == "invalid_op" and words in str(caught.value), str(caught.value)
