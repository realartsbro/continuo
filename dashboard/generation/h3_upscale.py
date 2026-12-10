"""MiniMax H3 LBH upscale at any size, with the artist's Refine pass, on a finished take (lane l130-video item 6b, VID-010).

A finished local H3 take with its ``.mctx.safetensors`` sidecar is upscaled from its stored AV latent:

* **LBH** (upscale_method ``lbh``): the Minimax H3 latent upscaler (3D), RC2 node ``1332`` (align 32, temporal chunking
  on, fp16) at any target size ``megapixels`` 0.1-16 (the node's limits; RC2's UPSCALE TARGET 1063 is 1.5), then the
  take's video VAE decodes it;
* **LBH + Refine** (``lbh_refine``): RC2 ``1335``-``1340``: BasicScheduler simple / 8 steps / denoise 1 on the turbo
  model (0.8), SplitSigmas at step 4, H3V2VInit on the upscaled latent, a seeded RandomNoise, SamplerCustomAdvanced
  (er_sde) over the low sigmas with a BasicGuider on the AdaLN-fixed turbo model, conditioned by the take's own prompt
  at the upscaled size.

The graph is pinned (``workflows/lbh-video-upscale-v1``); Refine off removes its nodes structurally. Audio is decoded
from the take's own latent and cut like the frames. ``minimax-h3-finish-v1`` (1.5 MP fixed, RIFE) is unchanged.
Standalone module (no package-relative imports).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

TARGET_ID = "lbh-video-upscale-v1"
PROVIDER_ID = "comfyui-local"
MEGAPIXELS = (0.1, 16.0)
UPSCALE_ALIGN = 32
LATENT_DOWNSAMPLE = 16  # the upscaler's VAE_DOWNSAMPLE
FPS = 24
SEED_MAX = 4_294_967_295
ARG_KEYS = frozenset({"take", "megapixels", "refine", "seed"})
_TAKE_ID = re.compile(r"studio:[0-9a-f]{32}")
_PINS = {"manifest_sha256": "9fc56ac0c14375f451fe4bb374aba35d5e69a5b1f750b28c4171f9ad89dcbc16",
         "api_sha256": "45229b2b402374d4285e6918b531589527215fff4b837539ee4f161528b43220", "node_count": 25}
_LOAD, _UPSCALE, _JOIN, _DECODE, _CUT, _CUT_AUDIO = "40", "42", "43", "15", "44", "45"
_CONDITION, _NOISE = "65", "70"
_REFINE_NODES = tuple(str(n) for n in range(60, 73))


class H3UpscaleError(ValueError):
    """Refused before any side effect; ``reason_code`` says why."""

    def __init__(self, message: str, reason_code: str = "invalid_request") -> None:
        super().__init__(message)
        self.reason_code = reason_code


class UpscaleProfile:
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
            raise H3UpscaleError(f"graph is missing pointer {pointer}", "workflow_drift")
        node = node[part]
    return node


def _is_link(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and type(value[1]) is int


def validate_pinned_graph(graph: Mapping[str, Any], manifest: Mapping[str, Any]) -> None:
    for pointer, expected in manifest["fixed_assertions"].items():
        actual = _resolve(graph, pointer)
        if actual != expected or type(actual) is not type(expected):
            raise H3UpscaleError(f"fixed assertion differs at {pointer}", "workflow_drift")
    for name, model in manifest["models"].items():
        if _resolve(graph, model["assertion_pointer"]) != model["filename"]:
            raise H3UpscaleError(f"model {name} differs from its pinned file", "workflow_drift")
    for pointer in manifest["mutable_json_pointers"]:
        if _is_link(_resolve(graph, pointer)):
            raise H3UpscaleError(f"mutable pointer {pointer} names a link", "workflow_drift")
    if sorted({node["class_type"] for node in graph.values()}) != sorted(manifest["required_classes"]):
        raise H3UpscaleError("graph classes differ from required_classes", "workflow_drift")
    for node_id, node in graph.items():
        for value in node["inputs"].values():
            if _is_link(value) and value[0] not in graph:
                raise H3UpscaleError(f"node {node_id} links to a missing node", "workflow_drift")


def load_profile(workflow_root: Path | str, *, pins: Mapping[str, Any] | None = None) -> UpscaleProfile:
    pins = pins or _PINS
    directory = Path(workflow_root) / TARGET_ID
    manifest_raw = (directory / "manifest.json").read_bytes()
    api_raw = (directory / "workflow-api.json").read_bytes()
    if hashlib.sha256(manifest_raw).hexdigest() != pins["manifest_sha256"]:
        raise H3UpscaleError("workflow manifest bytes do not match the pinned SHA-256", "workflow_drift")
    if hashlib.sha256(api_raw).hexdigest() != pins["api_sha256"]:
        raise H3UpscaleError("workflow API bytes do not match the pinned SHA-256", "workflow_drift")
    manifest, graph = json.loads(manifest_raw), json.loads(api_raw)
    if manifest.get("id") != TARGET_ID or manifest.get("provider_id") != PROVIDER_ID:
        raise H3UpscaleError("workflow manifest names another target", "workflow_drift")
    if manifest["workflow"]["api_sha256"] != pins["api_sha256"] or len(graph) != pins["node_count"]:
        raise H3UpscaleError("workflow manifest declares another graph", "workflow_drift")
    validate_pinned_graph(graph, manifest)
    return UpscaleProfile(manifest, graph)


def validate_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """``{take, megapixels 0.1-16, refine on/off, seed}``; the source is named by its job id only."""
    if not isinstance(args, Mapping):
        raise H3UpscaleError("args must be an object")
    unknown = set(args) - ARG_KEYS
    if unknown:
        raise H3UpscaleError(f"unknown upscale setting {sorted(unknown)[0]}")
    take = args.get("take")
    if type(take) is not str or not _TAKE_ID.fullmatch(take):
        raise H3UpscaleError("take must be a finished take's studio job id")
    mp = args.get("megapixels", 1.5)
    if type(mp) not in (int, float) or not math.isfinite(mp) or not MEGAPIXELS[0] <= mp <= MEGAPIXELS[1]:
        raise H3UpscaleError("megapixels must be a number from 0.1 to 16 (the latent upscaler's limit)")
    refine = args.get("refine", False)
    if type(refine) is not bool:
        raise H3UpscaleError("refine is on or off")
    seed = args.get("seed", 0)
    if type(seed) is not int or not 0 <= seed <= SEED_MAX:
        raise H3UpscaleError(f"seed must be a whole number from 0 to {SEED_MAX}")
    return {"take": take, "megapixels": round(float(mp), 4), "refine": refine, "seed": seed}


def identity_args(plan: Mapping[str, Any], source_sha256: str) -> dict[str, Any]:
    """Durable identity: the source take's job id and content SHA-256, plus every setting."""
    return {"take": plan["take"], "sha256": source_sha256, "megapixels": plan["megapixels"], "refine": plan["refine"], "seed": plan["seed"]}


def upscaled_size(width: int, height: int, megapixels: float) -> tuple[int, int]:
    """The upscaler's own target arithmetic (megapixels mode, align 32, latent grid 16), as h3_finish.upscaled_size."""
    w_in, h_in = width // LATENT_DOWNSAMPLE, height // LATENT_DOWNSAMPLE
    aspect = w_in / h_in
    h_target = (megapixels * 1024 * 1024 / aspect) ** 0.5
    w_target = h_target * aspect
    w_aligned = round(w_target / UPSCALE_ALIGN) * UPSCALE_ALIGN
    h_aligned = round(h_target / UPSCALE_ALIGN) * UPSCALE_ALIGN
    w_out = max(1, int((round(w_aligned / LATENT_DOWNSAMPLE) * LATENT_DOWNSAMPLE) // LATENT_DOWNSAMPLE))
    h_out = max(1, int((round(h_aligned / LATENT_DOWNSAMPLE) * LATENT_DOWNSAMPLE) // LATENT_DOWNSAMPLE))
    return w_out * LATENT_DOWNSAMPLE, h_out * LATENT_DOWNSAMPLE


def compile_request(*, graph: Mapping[str, Any], manifest: Mapping[str, Any], plan: Mapping[str, Any],
                    facts: Mapping[str, Any], staged: str, prompt: str | None) -> dict[str, Any]:
    """Clone the pinned graph, point it at the staged take, set the size; Refine off removes its nodes."""
    validate_pinned_graph(graph, manifest)
    if type(staged) is not str or not staged.endswith(".mp4") or ".." in staged:
        raise H3UpscaleError("the staged take does not match the request")
    if plan["refine"] and (type(prompt) is not str or not prompt.strip()):
        raise H3UpscaleError("Refine needs the take's prompt; this take has no stored prompt")
    head, delivered, raw = int(facts.get("pinned_head_frames", 0)), int(facts["delivered_frames"]), int(facts.get("raw_frames", facts["delivered_frames"]))
    if delivered < 2:
        raise H3UpscaleError("this take is too short to upscale")
    width, height = upscaled_size(int(facts["width"]), int(facts["height"]), plan["megapixels"])
    g = copy.deepcopy(dict(graph))
    g[_LOAD]["inputs"]["clip"] = staged
    g[_UPSCALE]["inputs"]["mode.megapixels"] = float(plan["megapixels"])
    g[_CUT]["inputs"]["batch_index"] = head
    g[_CUT]["inputs"]["length"] = delivered
    g[_CUT_AUDIO]["inputs"]["start_index"] = round(head / FPS, 6)
    g[_CUT_AUDIO]["inputs"]["duration"] = round(delivered / FPS, 6)
    if plan["refine"]:
        g[_CONDITION]["inputs"].update(prompt=prompt, width=width, height=height, length=raw)
        g[_NOISE]["inputs"]["noise_seed"] = int(plan["seed"])
    else:
        for node_id in _REFINE_NODES:
            g.pop(node_id)
        g[_DECODE]["inputs"]["samples"] = [_JOIN, 0]
    required = set(manifest["required_classes"])
    for node_id, node in g.items():
        if node["class_type"] not in required:
            raise H3UpscaleError(f"node {node_id} class is not pinned")
        for value in node["inputs"].values():
            if _is_link(value) and value[0] not in g:
                raise H3UpscaleError(f"node {node_id} input points at a removed node")
            if isinstance(value, str) and value.startswith("__"):
                raise H3UpscaleError(f"node {node_id} still carries a placeholder")
    method = "lbh_refine" if plan["refine"] else "lbh"
    canvas = {"width": width, "height": height}
    return {
        "graph": g, "effective_frames": delivered, "canvas": canvas,
        "media": [{"role": "source", "key": "source/0", "sha256": facts["self_id"]}], "prompt_sent": prompt if plan["refine"] else None,
        "finish": {"relation": "finishes", "source": facts["self_id"], "upscale": True, "rife": False, "upscale_method": method,
                   "megapixels": plan["megapixels"], "refine": plan["refine"], "seed": plan["seed"] if plan["refine"] else None,
                   "fps": FPS, "frames": delivered, "canvas": canvas,
                   "source_canvas": {"width": int(facts["width"]), "height": int(facts["height"])}, "source_frames": delivered},
    }


__all__ = ["ARG_KEYS", "H3UpscaleError", "TARGET_ID", "UpscaleProfile", "compile_request", "identity_args", "load_profile",
           "upscaled_size", "validate_args", "validate_pinned_graph"]
