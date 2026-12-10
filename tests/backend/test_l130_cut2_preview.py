"""Lane l130-cut2 item 3 (CUT-154): the viewer's preview path reads the same transform as the export, on any frame.

The Cut viewer draws a clip with ``frameLook`` (src/timeline/preview/timeline-frame-view.js), which reads the JS twin
``transformAt`` (src/timeline/ops/timeline-frame.js); the film export reads ``frame_math.transform_at`` (Python). Here
both are sampled on the same clips at many record frames (before, inside and after keys; split parts; a part-1 clip):
every value agrees within 1e-9 (shake within 1e-9 px), and the JS edit algebra (``set_frame`` with keys, split, trim)
gives the Python algebra's document byte for byte, refusals with the same code and words.
"""
from __future__ import annotations

import copy
import importlib
import json
import os
import shutil
import subprocess
from fractions import Fraction

import pytest

from tests.backend.test_l130_cut2_model import KEYED, MOVES, _state
from tests.backend.test_timeline_ops import FIXTURES, _load, canonical

ops, schema, _document = _load()
fm = importlib.import_module("film_suite_timeline_under_test.frame_math")
TWIN = FIXTURES.parent / "l130_cut2" / "twin.cjs"
ROTATE_KEYS = {"zoom": 1000, "x": 0, "y": 0, "keys": {"rotate": [{"frame": 0, "value": 0, "ease": "linear"}, {"frame": 24, "value": 9000, "ease": "linear"}]}}
FRAMES = [ROTATE_KEYS, KEYED, *MOVES,
          {"zoom": 1000, "x": 0, "y": 0, "rotate": -4500, "opacity": 250, "crop": {"left": 3, "top": 5, "right": 7, "bottom": 11},
           "shake": {"amp": 20, "freq": 75, "seed": 2147483647, "at": 13}},
          {"zoom": 1000, "x": 0, "y": 0, "move": {"zoom": 1080, "x": 0, "y": 0, "ease": "smooth", "part": {"at": 20, "of": 48}}}]
KS = [-5, 0, 1, 7, 12, 13, 23, 24, 25, 40, 47, 60]


def _node():
    node = shutil.which("node")
    assert node, "node is required for the JS twin"
    return node


@pytest.fixture(scope="module")
def twin(tmp_path_factory):
    """Run the JS twin once on every case below; answer (input, output)."""
    work = tmp_path_factory.mktemp("cut2twin")
    cases, expected = [], []
    edits = [
        [{"op": "set_frame", "clip": "c5", "rotate": 900, "opacity": 500, "crop": {"left": 4}, "shake": {"amp": 8, "freq": 200, "seed": 3}}],
        [{"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 24, "value": 9000}},
         {"op": "set_frame", "clip": "c5", "key": {"name": "rotate", "frame": 0, "value": 0, "ease": "linear"}},
         {"op": "set_frame", "clip": "c5", "key": {"name": "opacity", "frame": -3, "value": 0, "ease": "hold"}}],
        [{"op": "split", "at_frame": 17}],
        [{"op": "trim", "clip": "c5", "edge": "in", "delta": 9}],
        [{"op": "set_frame", "clip": "c5", "rotate": 40000}],
        [{"op": "set_frame", "clip": "c5", "remove_key": {"name": "rotate", "frame": 3}}],
        [{"op": "set_frame", "clip": "c5", "key": {"name": "spin", "frame": 0, "value": 1}}],
    ]
    starts = [_state(48, None), _state(48, None), _state(48, KEYED), _state(48, KEYED), _state(48, None), _state(48, None), _state(48, None)]
    migrate_start = _state(48, MOVES[0])
    edits.append([{"op": "set_frame", "clip": "c5", "key": {"name": "zoom", "frame": 60, "value": 1080, "ease": "linear"}}])
    starts.append(migrate_start)
    for state, edit in zip(starts, edits):
        cases.append({"state": state, "ops": edit})
        try:
            expected.append({"state": ops.apply_ops(state, edit)[0]})
        except schema.TimelineError as exc:
            expected.append({"error": {"code": exc.code, "message": str(exc), "op_index": exc.op_index}})
    samples = [{"frame": f, "duration": 48, "rate": {"num": 24, "den": 1}, "ks": KS} for f in FRAMES]
    looks = [{"clip": {"start": 100, "duration": 48, "rate": 24, "frame": f}, "at": [100 + k for k in KS], "fit": "fit"} for f in FRAMES]
    looks.append({"clip": {"start": 0, "duration": 48, "rate": 24, "frame": MOVES[0]}, "at": [0, 24, 47], "fit": "fill"})
    checks = [{"frame": {"zoom": 1000, "x": 0, "y": 0, "rotate": 36001}, "path": "c5.frame", "duration": 24},
              {"frame": {"zoom": 1000, "x": 0, "y": 0, "keys": {"rotate": [{"frame": 4, "value": 1, "ease": "linear"}, {"frame": 4, "value": 2, "ease": "linear"}]}}, "path": "c5.frame", "duration": 24},
              {"frame": {"zoom": 1000, "x": 0, "y": 0, "shake": {"amp": 5, "freq": 100}}, "path": "c5.frame", "duration": 24},
              {"frame": KEYED, "path": "c5.frame", "duration": 48}]
    data = {"cases": cases, "samples": samples, "looks": looks, "checks": checks}
    src, dst = work / "in.json", work / "out.json"
    src.write_text(json.dumps(data), encoding="utf-8")
    env = {**os.environ, "TMPDIR": str(work)}
    done = subprocess.run([_node(), str(TWIN), str(src), str(dst)], capture_output=True, text=True, env=env, timeout=300)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    return data, json.loads(dst.read_text(encoding="utf-8")), expected


def _close(a, b, what):
    assert set(a) == set(b), (what, sorted(a), sorted(b))
    for key in a:
        if isinstance(a[key], str) or a[key] is None:
            assert a[key] == b[key], (what, key)
        else:
            assert abs(float(a[key]) - float(b[key])) <= 1e-9, (what, key, float(a[key]), b[key])


def test_the_viewer_samples_the_export_transform_on_every_frame(twin):
    data, out, _expected = twin
    for sample, got in zip(data["samples"], out["samples"]):
        for k, js in zip(sample["ks"], got):
            py = fm.transform_at(sample["frame"], k, sample["duration"], Fraction(24))
            _close(py, js, (sample["frame"], k))


def test_frame_look_is_the_transform_on_the_record_frame(twin):
    data, out, _expected = twin
    for look, got in zip(data["looks"], out["looks"]):
        for record, js in zip(look["at"], got):
            frame = look["clip"]["frame"]
            py = fm.transform_at(frame, record - look["clip"]["start"], look["clip"]["duration"], Fraction(24))
            assert js["fit"] == frame.get("fit", look["fit"])
            for key in ("zoom", "x", "y"):
                assert abs(float(py[key]) - js[key]) <= 1e-9, (record, key)
            for key in ("rotate", "opacity", "crop_left", "crop_top", "crop_right", "crop_bottom", "shake_x", "shake_y"):
                if key in js:
                    assert abs(float(py[key]) - js[key]) <= 1e-9, (record, key)
    # the rotation keyframed 0 -> 90 degrees over frames 0..24 reads 45 degrees on frame 12 in the viewer
    rotate = out["looks"][0][KS.index(12)]
    assert abs(rotate["rotate"] - 4500) <= 1e-9


def test_a_part1_clip_keeps_its_exact_look(twin):
    """A part-1 frame (zoom/x/y and a move) gives the viewer the look it gave before: only fit, zoom, x and y."""
    _data, out, _expected = twin
    for got in out["looks"][2:5]:
        assert all(set(look) == {"fit", "zoom", "x", "y"} for look in got)


def test_the_js_edit_algebra_is_the_python_algebra(twin):
    _data, out, expected = twin
    for got, want in zip(out["cases"], expected):
        if "error" in want:
            assert "error" in got, (got, want)
            assert (got["error"]["code"], got["error"]["op_index"]) == (want["error"]["code"], want["error"]["op_index"])
            assert got["error"]["message"] == want["error"]["message"]
        else:
            assert "state" in got, got
            assert canonical(got["state"]) == canonical(want["state"])


def test_the_js_validator_says_what_the_python_one_says(twin):
    data, out, _expected = twin
    for check, js in zip(data["checks"], out["checks"]):
        assert js == fm.check_frame(copy.deepcopy(check["frame"]), check["path"], check["duration"])
