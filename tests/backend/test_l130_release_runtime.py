"""MOD-061 (lane l130-relcmd): the ComfyUI runtime the release renders proved counts as tested.

The H3 manifests list the runtimes up to 0.41.0 (their bytes are pinned); the release renders ran on 0.45.0 and passed
the output check for Frames and References. On that engine no "untested" fact is reported for those targets; a newer
engine (or a target no release render passed on) reads untested until a take on this install passes there.
"""

from __future__ import annotations

import importlib.util
import json

from tests.backend.helpers import repository_root

ROOT = repository_root()
GEN = ROOT / "backend" / "film-suite" / "dashboard" / "generation"
WORKFLOWS = ROOT / "workflows"
RELEASE = {"comfyui_version": "0.45.0", "required_frontend_version": "1.59.1",
           "installed_templates_version": "0.11.107", "required_templates_version": "0.11.107"}
NEWER = {**RELEASE, "comfyui_version": "0.46.0"}
PROVED = ("minimax-h3-frames-v1", "minimax-h3-references-v1")


def policy():
    spec = importlib.util.spec_from_file_location("l130_mod061_runtime_policy", GEN / "runtime_policy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def manifest(target_id: str) -> dict:
    return json.loads((WORKFLOWS / target_id / "manifest.json").read_text(encoding="utf-8"))


def test_the_release_runtime_is_tested_for_frames_and_references_without_an_install_record():
    rp = policy()
    for target_id in PROVED:
        assert rp.runtime_verdict(manifest(target_id), RELEASE, ()) == "tested", target_id


def test_a_newer_engine_is_untested_until_a_take_passes_on_it():
    rp = policy()
    frames = manifest("minimax-h3-frames-v1")
    assert rp.runtime_verdict(frames, NEWER, ()) == "untested"
    passed = {"target_id": "minimax-h3-frames-v1", "versions": NEWER, "studio_job_id": "studio:a", "recorded_at": 1.0}
    assert rp.runtime_verdict(frames, NEWER, [passed]) == "tested"


def test_only_targets_a_release_render_passed_on_count_as_tested():
    rp = policy()
    # extend and bridge took 0.45.0 takes that failed the frame check; t2v has no 0.45.0 render
    for target_id in ("minimax-h3-extend-mctx-v1", "minimax-h3-bridge-mctx-v1", "minimax-h3-t2v"):
        assert rp.runtime_verdict(manifest(target_id), RELEASE, ()) == "untested", target_id
    assert {entry["target_id"] for entry in rp.RELEASE_TESTED} == set(PROVED)
    assert all(entry["versions"] == RELEASE for entry in rp.RELEASE_TESTED)
