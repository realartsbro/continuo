"""SeedVR2 video upscale on any finished video take (lane l130-video item 6a, VID-226).

Graph (pinned, ``workflows/seedvr2-video-upscale-v1``): the artist's installed blueprint
``Upscale Video (SeedVR2 3B Int8)`` on the ComfyUI core SeedVR2 nodes (comfy_extras/nodes_seedvr.py, ComfyUI
0.45.0), with the 7B int8 file and the ema VAE that are on disk (the blueprint's 3B file is not; nothing is fetched,
the seedvr2_videoupscaler custom pack that downloads on first use is not used).

Settings (every one the artist's): ``scale`` multiplier (1-8, default 2, the blueprint's) or ``megapixels``
(0.1-16, the resize node's limits), ``color`` correction lab / wavelet / adain / none (default none, the
blueprint's), ``seed``, ``in_frame`` / ``out_frame``. Source probing, upload and the take rules are RelayVSR's
(video_upscale.py); this module only plans and compiles. Standalone module (no package-relative imports).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

TARGET_ID = "seedvr2-video-upscale-v1"
PROVIDER_ID = "comfyui-local"
METHOD = "seedvr2"
_PINS = {"manifest_sha256": "bfef2db31ecae82545faab56b1a7c46f63f398e6e53adb82c04e34f0064aaa0b",
         "api_sha256": "b321ef276dbf9a37a5fa10a17972dd4a1cc06526985f9208f0ccc9161d4a69dc", "node_count": 15}
SCALES = ("multiplier", "megapixels")
COLORS = ("lab", "wavelet", "adain", "none")
MULTIPLIER = (1.0, 8.0)
MEGAPIXELS = (0.1, 16.0)
SEED_MAX = 4_294_967_295
SIDE_MAX = 8192
DEFAULTS = {"scale": "multiplier", "multiplier": 2.0, "color": "none", "seed": 0}
SETTING_KEYS = frozenset({"scale", "multiplier", "megapixels", "color", "seed", "in_frame", "out_frame"})
_UPLOAD = re.compile(r"^filmsuite-vsr-[0-9a-f]{32}\.mp4 \[temp\]$")
_TAKE_ID = re.compile(r"^studio:[0-9a-f]{32}$")
_LOAD, _CUT, _CUT_AUDIO, _RESIZE, _SAMPLER, _POST, _VIDEO = "1", "3", "4", "5", "11", "13", "14"


class SeedVR2Error(ValueError):
    """Refused before any side effect; ``reason_code`` says why."""

    def __init__(self, message: str, reason_code: str = "invalid_request") -> None:
        super().__init__(message)
        self.reason_code = reason_code


class SeedVR2Profile:
    """Validated pinned profile; every read returns a fresh copy."""

    __slots__ = ("target_id", "_manifest_json", "_graph_json")

    def __init__(self, manifest: Mapping[str, Any], graph: Mapping[str, Any]) -> None:
        self.target_id = TARGET_ID
        self._manifest_json = json.dumps(manifest, ensure_ascii=False)
        self._graph_json = json.dumps(graph, ensure_ascii=False)

    @property
    def id(self) -> str:
        return self.target_id

    @property
    def manifest(self) -> dict[str, Any]:
        return json.loads(self._manifest_json)

    @property
    def graph(self) -> dict[str, Any]:
        return json.loads(self._graph_json)


def _resolve(graph: Any, pointer: str) -> Any:
    node = graph
    for part in pointer.strip("/").split("/"):
        if not isinstance(node, dict) or part not in node:
            raise SeedVR2Error(f"graph is missing pointer {pointer}", "workflow_drift")
        node = node[part]
    return node


def _is_link(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and type(value[1]) is int


def validate_pinned_graph(graph: Mapping[str, Any], manifest: Mapping[str, Any]) -> None:
    for pointer, expected in manifest["fixed_assertions"].items():
        actual = _resolve(graph, pointer)
        if actual != expected or type(actual) is not type(expected):
            raise SeedVR2Error(f"fixed assertion differs at {pointer}", "workflow_drift")
    for name, model in manifest["models"].items():
        if _resolve(graph, model["assertion_pointer"]) != model["filename"]:
            raise SeedVR2Error(f"model {name} differs from its pinned file", "workflow_drift")
    for pointer in manifest["mutable_json_pointers"]:
        if _is_link(_resolve(graph, pointer)):
            raise SeedVR2Error(f"mutable pointer {pointer} names a link", "workflow_drift")
    if sorted({node["class_type"] for node in graph.values()}) != sorted(manifest["required_classes"]):
        raise SeedVR2Error("graph classes differ from required_classes", "workflow_drift")
    for node_id, node in graph.items():
        for value in node["inputs"].values():
            if _is_link(value) and value[0] not in graph:
                raise SeedVR2Error(f"node {node_id} links to a missing node", "workflow_drift")


def load_profile(workflow_root: Path | str, *, pins: Mapping[str, Any] | None = None) -> SeedVR2Profile:
    pins = pins or _PINS
    directory = Path(workflow_root) / TARGET_ID
    manifest_raw = (directory / "manifest.json").read_bytes()
    api_raw = (directory / "workflow-api.json").read_bytes()
    if hashlib.sha256(manifest_raw).hexdigest() != pins["manifest_sha256"]:
        raise SeedVR2Error("workflow manifest bytes do not match the pinned SHA-256", "workflow_drift")
    if hashlib.sha256(api_raw).hexdigest() != pins["api_sha256"]:
        raise SeedVR2Error("workflow API bytes do not match the pinned SHA-256", "workflow_drift")
    manifest, graph = json.loads(manifest_raw), json.loads(api_raw)
    if manifest.get("id") != TARGET_ID or manifest.get("provider_id") != PROVIDER_ID:
        raise SeedVR2Error("workflow manifest names another target", "workflow_drift")
    if manifest["workflow"]["api_sha256"] != pins["api_sha256"] or len(graph) != pins["node_count"]:
        raise SeedVR2Error("workflow manifest declares another graph", "workflow_drift")
    validate_pinned_graph(graph, manifest)
    return SeedVR2Profile(manifest, graph)


def settings_options() -> dict[str, Any]:
    """What the artist can choose (the page and the agent read the same answer)."""
    return {"scale": list(SCALES), "multiplier": {"min": MULTIPLIER[0], "max": MULTIPLIER[1], "step": 0.01},
            "megapixels": {"min": MEGAPIXELS[0], "max": MEGAPIXELS[1], "step": 0.01}, "color": list(COLORS),
            "seed": {"min": 0, "max": SEED_MAX}}


def _number(value: Any, name: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise SeedVR2Error(f"{name} must be a number from {low:g} to {high:g}")
    return round(float(value), 4)


def _int(value: Any, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise SeedVR2Error(f"{name} must be a whole number from {low} to {high}")
    return value


def normalize_settings(settings: Any) -> dict[str, Any]:
    """Defaults, then what this request says; exact allowlist."""
    if not isinstance(settings, Mapping):
        raise SeedVR2Error("settings must be an object")
    unknown = set(settings) - SETTING_KEYS
    if unknown:
        raise SeedVR2Error(f"unknown setting {sorted(unknown)[0]}")
    merged = {**DEFAULTS, **dict(settings)}
    if merged["scale"] not in SCALES:
        raise SeedVR2Error("scale is multiplier or megapixels")
    out: dict[str, Any] = {"scale": merged["scale"]}
    if out["scale"] == "multiplier":
        if "megapixels" in settings:
            raise SeedVR2Error("megapixels is for scale megapixels")
        out["multiplier"] = _number(merged["multiplier"], "multiplier", *MULTIPLIER)
    else:
        if "multiplier" in settings:
            raise SeedVR2Error("multiplier is for scale multiplier")
        if "megapixels" not in merged:
            raise SeedVR2Error("scale megapixels needs megapixels from 0.1 to 16")
        out["megapixels"] = _number(merged["megapixels"], "megapixels", *MEGAPIXELS)
    if merged["color"] not in COLORS:
        raise SeedVR2Error("color is lab, wavelet, adain or none")
    out["color"] = merged["color"]
    out["seed"] = _int(merged["seed"], "seed", 0, SEED_MAX)
    if ("in_frame" in merged) != ("out_frame" in merged):
        raise SeedVR2Error("IN and OUT go together")
    if "in_frame" in merged:
        out["in_frame"] = _int(merged["in_frame"], "in_frame", 0, 1_000_000)
        out["out_frame"] = _int(merged["out_frame"], "out_frame", 0, 1_000_000)
        if out["out_frame"] < out["in_frame"]:
            raise SeedVR2Error("OUT is before IN")
    return out


def output_size(width: int, height: int, settings: Mapping[str, Any]) -> dict[str, int]:
    """The resize node's own arithmetic (comfy_extras/nodes_post_processing: scale_by_multiplier / scale_total_pixels)."""
    if settings["scale"] == "multiplier":
        return {"width": round(width * settings["multiplier"]), "height": round(height * settings["multiplier"])}
    scale_by = math.sqrt(int(settings["megapixels"] * 1024 * 1024) / (width * height))
    return {"width": round(width * scale_by), "height": round(height * scale_by)}


def plan(settings: Mapping[str, Any], source: Mapping[str, Any]) -> dict[str, Any]:
    """The concrete job for this source: size, frames, fps, audio."""
    width, height = int(source["width"]), int(source["height"])
    frames_total, fps = int(source["frames"]), float(source["fps"])
    if width < 16 or height < 16 or frames_total < 1 or not fps > 0:
        raise SeedVR2Error("the take could not be read as a video")
    canvas = output_size(width, height, settings)
    if not (16 <= canvas["width"] <= SIDE_MAX and 16 <= canvas["height"] <= SIDE_MAX):
        raise SeedVR2Error(f"the output {canvas['width']}x{canvas['height']} is outside 16-{SIDE_MAX} px")
    first, last = 0, frames_total - 1
    if "in_frame" in settings:
        first, last = settings["in_frame"], settings["out_frame"]
        if last >= frames_total:
            raise SeedVR2Error(f"OUT {last} is past the take's last frame {frames_total - 1}")
    return {**dict(settings), "method": METHOD, "canvas": canvas, "in_frame": first, "out_frame": last,
            "frames": last - first + 1, "fps": fps, "audio": bool(source.get("audio")),
            "source_canvas": {"width": width, "height": height}, "source_frames": frames_total}


def compile_request(*, graph: Mapping[str, Any], manifest: Mapping[str, Any], plan: Mapping[str, Any], upload: str) -> dict[str, Any]:
    """Clone the pinned graph and write every setting into its declared pointer."""
    validate_pinned_graph(graph, manifest)
    if type(upload) is not str or not _UPLOAD.match(upload):
        raise SeedVR2Error("the uploaded take does not match the request")
    g = copy.deepcopy(dict(graph))
    g[_LOAD]["inputs"]["file"] = upload
    g[_CUT]["inputs"]["batch_index"] = int(plan["in_frame"])
    g[_CUT]["inputs"]["length"] = int(plan["frames"])
    resize = g[_RESIZE]["inputs"]
    if plan["scale"] == "multiplier":
        resize["resize_type.multiplier"] = float(plan["multiplier"])
    else:  # the resize node's DynamicCombo option "scale total pixels" (its child megapixels)
        resize.pop("resize_type.multiplier")
        resize["resize_type"] = "scale total pixels"
        resize["resize_type.megapixels"] = float(plan["megapixels"])
    g[_SAMPLER]["inputs"]["seed"] = int(plan["seed"])
    g[_POST]["inputs"]["color_correction_method"] = plan["color"]
    if plan["audio"]:
        g[_CUT_AUDIO]["inputs"]["start_index"] = round(plan["in_frame"] / plan["fps"], 6)
        g[_CUT_AUDIO]["inputs"]["duration"] = round(plan["frames"] / plan["fps"], 6)
    else:
        g.pop(_CUT_AUDIO)
        g[_VIDEO]["inputs"].pop("audio")
    required = set(manifest["required_classes"])
    for node_id, node in g.items():
        if node["class_type"] not in required:
            raise SeedVR2Error(f"node {node_id} class is not pinned")
        for value in node["inputs"].values():
            if _is_link(value) and value[0] not in g:
                raise SeedVR2Error(f"node {node_id} input points at a removed node")
            if isinstance(value, str) and value.startswith("__"):
                raise SeedVR2Error(f"node {node_id} still carries a placeholder")
    return g


def take_facts(plan: Mapping[str, Any], source_job: str, source_sha256: str) -> dict[str, Any]:
    """The new take's link to its source and what was done (take facts ``upscale``)."""
    return {"relation": "upscales", "method": METHOD, "source_job": source_job, "source": source_sha256,
            "scale": plan["scale"], "multiplier": plan.get("multiplier"), "megapixels": plan.get("megapixels"),
            "color": plan["color"], "seed": plan["seed"], "canvas": dict(plan["canvas"]), "frames": plan["frames"],
            "fps": plan["fps"], "in_frame": plan["in_frame"], "out_frame": plan["out_frame"],
            "source_canvas": dict(plan["source_canvas"]), "source_frames": plan["source_frames"]}


def identity_args(source_job: str, source_sha256: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    if not _TAKE_ID.match(source_job):
        raise SeedVR2Error("take must be a finished take's studio job id")
    return {"take": source_job, "sha256": source_sha256, **dict(settings)}


__all__ = ["COLORS", "DEFAULTS", "METHOD", "SCALES", "SeedVR2Error", "SeedVR2Profile", "TARGET_ID", "compile_request",
           "identity_args", "load_profile", "normalize_settings", "output_size", "plan", "settings_options",
           "take_facts", "validate_pinned_graph"]
