"""Lane l130-cut2 item 4 (CUT-154): Hermes sets, reads, adds and removes keys per value through continuo_timeline_apply.

* rotate/opacity/crop/shake and keys land through the agent tool, the read gives them back, and restoring the previous
  revision (the artist's Undo: continuo_timeline_revisions + continuo_timeline_write) gives the earlier document byte
  for byte;
* a refused key is said in words with the unit and range, and nothing is written;
* the tool description names every new argument with its unit and range.
"""
from __future__ import annotations

import json

from tests.backend.test_timeline_frame_agent import _clips, _read, api, env, still  # noqa: F401  (fixtures)
from tests.backend.test_agent_route_tools import load_tools


def test_hermes_keys_a_rotation_and_undo_restores_the_cut(env):  # noqa: F811
    built = env.call("continuo_timeline_apply", project_ref=env.ref, expected_revision=0, ops=[{"op": "append", "clip": still(1)}])
    assert built["ok"], built
    cid = built["data"]["created"][0]
    before = _read(env)
    ops = [{"op": "set_frame", "clip": cid, "zoom": 1000, "move": {"zoom": 1080}},
           {"op": "set_frame", "clip": cid, "key": {"name": "rotate", "frame": 0, "value": 0, "ease": "linear"}},
           {"op": "set_frame", "clip": cid, "key": {"name": "rotate", "frame": 71, "value": 300}},
           {"op": "set_frame", "clip": cid, "shake": {"amp": 4, "freq": 150, "seed": 9}, "opacity": 950,
            "crop": {"top": 10, "bottom": 10}}]
    applied = env.call("continuo_timeline_apply", project_ref=env.ref, expected_revision=built["data"]["revision"],
                       label="Slow push-in with a small turn and shake", ops=ops)
    assert applied["ok"], applied
    frame = _clips(_read(env)["state"])[cid]["frame"]
    assert frame["move"]["zoom"] == 1080 and frame["opacity"] == 950 and frame["shake"] == {"amp": 4, "freq": 150, "seed": 9}
    assert frame["crop"] == {"left": 0, "top": 10, "right": 0, "bottom": 10}
    assert frame["keys"] == {"rotate": [{"frame": 0, "value": 0, "ease": "linear"}, {"frame": 71, "value": 300, "ease": "smooth"}]}
    removed = env.call("continuo_timeline_apply", project_ref=env.ref, expected_revision=applied["data"]["revision"],
                       label="No turn at the end", ops=[{"op": "set_frame", "clip": cid, "remove_key": {"name": "rotate", "frame": 71}}])
    assert removed["ok"], removed
    assert _clips(_read(env)["state"])[cid]["frame"]["keys"] == {"rotate": [{"frame": 0, "value": 0, "ease": "linear"}]}
    # Undo twice, as the page does: the kept revision before each write, written back
    for target in (applied["data"]["revision"], built["data"]["revision"]):
        kept = env.call("continuo_timeline_revisions", project_ref=env.ref, revision=target)["data"]["state"]
        current = _read(env)["revision"]
        undone = env.call("continuo_timeline_write", project_ref=env.ref, expected_revision=current, label="Undo", state=kept)
        assert undone["ok"], undone
    assert json.dumps(_read(env)["state"], sort_keys=True) == json.dumps(before["state"], sort_keys=True)


def test_a_refused_key_says_the_unit_and_range_and_writes_nothing(env):  # noqa: F811
    built = env.call("continuo_timeline_apply", project_ref=env.ref, expected_revision=0, ops=[{"op": "append", "clip": still(1)}])
    cid = built["data"]["created"][0]
    refused = env.call("continuo_timeline_apply", project_ref=env.ref, expected_revision=built["data"]["revision"],
                       ops=[{"op": "set_frame", "clip": cid, "key": {"name": "opacity", "frame": 3, "value": 1500}}])
    assert refused["ok"] is False
    error = refused["data"]["error"]
    assert error["code"] == "invalid_op" and "0..1000 (permille)" in error["message"], error
    assert _read(env)["revision"] == built["data"]["revision"]


def test_the_apply_description_names_every_new_value_with_unit_and_range():
    text = next(d for name, _m, _p, d in load_tools().ROUTE_TOOLS if name == "continuo_timeline_apply")
    for words in ("rotate (hundredths of a degree, -36000..36000", "opacity (permille 0..1000", "crop {left, top, right, bottom} (pixels 0..8192",
                  "shake {amp (pixels 0..500), freq (hundredths of a hertz 1..3000), seed", "key {name, frame, value, ease",
                  "remove_key {name, frame}", "linear|smooth|hold", "crop_left", "shake_amp"):
        assert words in text, words
