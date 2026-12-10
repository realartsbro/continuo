"""GMI Cloud / Wan 3.0 catalog entry (the GMI provider contract)."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import sys
import unittest
from types import ModuleType

from tests.backend.helpers import repository_root


_PACKAGE_NAME = "gmi_catalog_test_generation"

# SHA-256 of each pre-existing provider's compact catalog JSON, recorded at
# 5a681a8 (before the GMI provider existed).  Adding a provider must not change
# a single byte of the providers that were already shipped.
_LEGACY_PROVIDER_SHA256 = {
    "flux3-managed": ("4ca363294e53e23f225dbc25afa28a990ba5770db6f78173b84510ea0a75b471", 2231),
    "comfyui-local": ("b9b83dcd52df219a27807dfa4654326eaae2495d7008ff09c268cc3d6705f8ef", 860),
}
# Targets each legacy provider shipped at 5a681a8; the pins above cover exactly
# these.  Later additive targets (lane fs-h3b0: minimax-h3-t2v-sampling-v2) are
# pinned separately below, so the shipped target bytes stay frozen.
_LEGACY_PROVIDER_TARGETS = {
    "flux3-managed": ("text-to-video", "image-to-video", "keyframes-to-video", "video-continuation"),
    "comfyui-local": ("minimax-h3-t2v",),
}
# Full compact comfyui-local catalog with the versioned H3 sampling v2 target.
# Lane fs-h3b3 appends the pinned conditioning targets after it: this pin now
# covers exactly the first two targets (bytes unchanged) and the full four-target
# catalog gets its own pin plus an exact id list.
# Lane p13b-vid item 0 (STALE pin, VID-005 commit 8fd5b231): the sampling-v2 megapixels enum lost 1.5/2.0
# (H3 offers Draft 0.5 / Native 1.0 only, h3_megapixels.py): the 8 bytes ",1.5,2.0" left the enum, so the
# two-target pin ("ce7e6955...", 1918), the four-target conditioning pin ("5262ff52...", 4225) and the sound
# pin ("ed273c67...", 4416) each moved by 8 bytes (= len(",1.5,2.0")) to the values below.
# The assertions stay exact (sha256, size) matches.
_COMFY_PROVIDER_WITH_SAMPLING_V2_SHA256 = (
    "378e8e4bacf034888c01968a8925134778235f97b1588eab5cdb2d08c2e87a88",
    1910,
)
# Lane l130-video (VID-005, VID-007, VID-008, GEM-224): Frames and References gain the 3:2 / 2:3 aspect ratios,
# megapixels becomes a free range (min 0.1, max 16, step 0.01), sampler_name lists 64 samplers and scheduler 11
# schedulers. The four-target pin (2233dcf3.., 4217) and the sound pin (38a4d198.., 4408) move to the values below;
# the two-target pin is unchanged. The assertions stay exact (sha256, size) matches.
_COMFY_PROVIDER_WITH_H3_CONDITIONING_SHA256 = (
    "169d3bbdac59a7ae3db55ff222fa99a42a089ccf5370329b9f091d5b54889f93",
    6309,
)
# H3 sound (lane fs-h3aud): Frames gains sound_track, References gains reference_audios,
# reference_video_sound and sound_track, appended after their existing controls. With those three
# control ids taken out, the provider is byte-identical to the fs-h3b3 pin above; the full catalog is pinned here.
_H3_SOUND_CONTROL_IDS = ("reference_audios", "reference_video_sound", "sound_track")
_COMFY_PROVIDER_WITH_H3_SOUND_SHA256 = ("8b96fba9eeb0527a07e56f88a25e696feed37745d9dc92935f309c72b93defae", 6500)  # l130-video, see above
_COMFY_TARGET_IDS = ["minimax-h3-t2v", "minimax-h3-t2v-sampling-v2", "minimax-h3-frames-v1", "minimax-h3-references-v1"]
# H3 continuation (lane fs-obvb): three targets appended after the four above, which stay byte-identical.
_H3_CONTINUATION_TARGET_IDS = ["minimax-h3-extend-mctx-v1", "minimax-h3-prepend-mctx-v1", "minimax-h3-bridge-mctx-v1"]

_EXPECTED_WAN3_CONTROLS = [
    {"id": "prompt", "kind": "textarea", "required": True, "prompt_policy": "literal"},
    {"id": "negative_prompt", "kind": "textarea"},
    {"id": "first_frame", "kind": "image", "max": 1},
    {"id": "last_frame", "kind": "image", "max": 1},
    {"id": "reference_images", "kind": "image", "max": 10},
    {"id": "reference_videos", "kind": "video", "max": 5},
    {"id": "input_video", "kind": "video", "max": 1},
    {"id": "audio", "kind": "audio", "max": 1},
    {"id": "duration_seconds", "kind": "integer", "min": 2, "max": 30, "step": 1, "default": 5},
    {"id": "resolution", "kind": "select", "options": ["480P", "720P", "1080P"], "default": "720P"},
    {
        "id": "ratio",
        "kind": "select",
        "options": ["adaptive", "16:9", "9:16", "1:1", "4:3", "3:4"],
        "default": "adaptive",
    },
    {"id": "seed", "kind": "integer", "min": 0, "max": 2147483647},
    {"id": "prompt_extend", "kind": "boolean", "default": False},
]


# Stage 3 adds presentation-only metadata. Keep the original byte guard on
# the entire original contract projection; descriptor tests separately cover
# every additive field, including control labels and collapsed summaries.
def _legacy_target(target: dict) -> dict:
    keys = ("id", "label", "input_kind", "controls", "output", "admission", "health_policy")
    control_keys = {"id", "kind", "required", "min", "max", "step", "options", "default", "prompt_policy"}
    result = {key: target[key] for key in keys}
    result["controls"] = [{key: value for key, value in control.items() if key in control_keys} for control in target["controls"]]
    return result


def _legacy_provider(provider: dict) -> dict:
    result = {"id": provider["id"], "label": provider["label"], "targets": [_legacy_target(t) for t in provider["targets"]]}
    if "endpoint_label" in provider:
        result["endpoint_label"] = provider["endpoint_label"]
    return result


def _load_package() -> ModuleType:
    generation_dir = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
    spec = importlib.util.spec_from_file_location(
        _PACKAGE_NAME,
        generation_dir / "__init__.py",
        submodule_search_locations=[str(generation_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load generation package")
    package = importlib.util.module_from_spec(spec)
    sys.modules[_PACKAGE_NAME] = package
    spec.loader.exec_module(package)
    return package


class GmiCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.package = _load_package()
        cls.registry = importlib.import_module(f"{_PACKAGE_NAME}.registry")
        cls.contract = importlib.import_module(f"{_PACKAGE_NAME}.contract")

    @classmethod
    def tearDownClass(cls) -> None:
        for name in list(sys.modules):
            if name == _PACKAGE_NAME or name.startswith(f"{_PACKAGE_NAME}."):
                sys.modules.pop(name, None)

    def _catalog(self) -> dict:
        # Lane p5-vid: the kept GMI / FLUX provider projections, on a test-only registry (the product is local only).
        return self.registry.create_default_registry(paid_targets=True).to_catalog()

    def test_gmi_provider_projects_exactly_the_contract_target(self) -> None:
        catalog = self._catalog()
        provider = catalog["providers"][-1]
        self.assertEqual(provider["id"], "gmi-cloud")
        self.assertEqual(provider["label"], "GMI Cloud")
        self.assertNotIn("endpoint_label", provider)
        self.assertEqual(len(provider["targets"]), 1)
        target = provider["targets"][0]
        self.assertEqual(
            _legacy_target(target),
            {
                "id": "wan3-video",
                "label": "Wan 3.0",
                "input_kind": "references_to_video",
                "controls": _EXPECTED_WAN3_CONTROLS,
                "output": {"kind": "video", "fps": 30, "audio": "required_generated"},
                "admission": {"max_active_studio_jobs": 2, "min_submit_interval_seconds": 0},
                "health_policy": "static_only",
            },
        )
        self.assertEqual([control["id"] for control in target["controls"]], [c["id"] for c in _EXPECTED_WAN3_CONTROLS])

    def test_resolve_returns_wan3_target(self) -> None:
        resolved = self.registry.create_default_registry(paid_targets=True).resolve("gmi-cloud", "wan3-video")
        self.assertEqual(resolved.provider_label, "GMI Cloud")
        self.assertEqual(resolved.label, "Wan 3.0")
        self.assertEqual(resolved.input_kind, "references_to_video")
        with self.assertRaises(self.registry.InvalidRequestError):
            self.registry.create_default_registry(paid_targets=True).resolve("gmi-cloud", "wan3.0-video-prime")
        with self.assertRaises(self.registry.InvalidRequestError):
            self.registry.create_default_registry(paid_targets=True).resolve("comfyui-local", "wan3-video")

    def test_existing_provider_catalog_bytes_are_unchanged(self) -> None:
        catalog = self._catalog()
        seen = {}
        for provider in catalog["providers"]:
            if provider["id"] in _LEGACY_PROVIDER_SHA256:
                shipped = _LEGACY_PROVIDER_TARGETS[provider["id"]]
                self.assertEqual(tuple(t["id"] for t in provider["targets"])[: len(shipped)], shipped)
                legacy = dict(provider, targets=provider["targets"][: len(shipped)])
                encoded = json.dumps(
                    _legacy_provider(legacy), ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode("utf-8")
                seen[provider["id"]] = (hashlib.sha256(encoded).hexdigest(), len(encoded))
                if provider["id"] == "comfyui-local":
                    before_sound = [dict(t, controls=[c for c in t["controls"] if c["id"] not in _H3_SOUND_CONTROL_IDS]) for t in provider["targets"]]
                    for count, pin, targets in ((2, _COMFY_PROVIDER_WITH_SAMPLING_V2_SHA256, before_sound), (4, _COMFY_PROVIDER_WITH_H3_CONDITIONING_SHA256, before_sound),
                                                (4, _COMFY_PROVIDER_WITH_H3_SOUND_SHA256, provider["targets"])):
                        full = json.dumps(
                            _legacy_provider(dict(provider, targets=targets[:count])),
                            ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                        ).encode("utf-8")
                        self.assertEqual((hashlib.sha256(full).hexdigest(), len(full)), pin)
                    self.assertEqual([[c["id"] for c in t["controls"] if c["id"] in _H3_SOUND_CONTROL_IDS] for t in provider["targets"]],
                                     [[], [], ["sound_track"], list(_H3_SOUND_CONTROL_IDS), [], [], []])
                    self.assertEqual([t["id"] for t in provider["targets"]], _COMFY_TARGET_IDS + _H3_CONTINUATION_TARGET_IDS)
                    for target in provider["targets"][4:]:
                        self.assertEqual(target["input_kind"], "video_continuation")
                        self.assertEqual([c["id"] for c in target["controls"]][:7],
                                         ["prompt", "duration_seconds", "seed", "steps", "sampler_name", "scheduler", "source"])
                else:
                    self.assertEqual(len(provider["targets"]), len(shipped))
        self.assertEqual(seen, _LEGACY_PROVIDER_SHA256)
        self.assertEqual(
            [provider["id"] for provider in catalog["providers"]],
            ["flux3-managed", "comfyui-local", "gmi-cloud"],
        )

    def test_existing_targets_keep_text_to_video_input_kind(self) -> None:
        registry = self.registry.create_default_registry(paid_targets=True)
        # The pinned H3 conditioning targets (lane fs-h3b3) are new and declare
        # their own mode; every target that existed before keeps text_to_video.
        conditioning = {"minimax-h3-frames-v1": "keyframes_to_video", "minimax-h3-references-v1": "references_to_video",
                        # lane fs-obvb: the continuation targets are new and declare their own mode
                        **{target: "video_continuation" for target in _H3_CONTINUATION_TARGET_IDS}}
        for provider_id in ("flux3-managed", "comfyui-local"):
            for target_id in registry.target_ids(provider_id):
                expected = conditioning.get(target_id, "text_to_video")
                self.assertEqual(registry.resolve(provider_id, target_id).input_kind, expected)
        self.assertEqual(set(conditioning) & set(registry.target_ids("comfyui-local")), set(conditioning))

    def test_audio_control_kind_is_accepted_by_registry_and_contract(self) -> None:
        self.assertIn("audio", self.registry._ALLOWED_CONTROL_KINDS)
        capabilities = self.contract.ProviderCapabilities(
            provider_id="gmi-cloud",
            label="GMI Cloud",
            target_id="wan3-video",
            controls=[{"id": "audio", "kind": "audio", "max": 1}],
        ).to_dict()
        self.assertEqual(capabilities["controls"], [{"id": "audio", "kind": "audio", "max": 1}])
        with self.assertRaises(ValueError):
            self.registry.TargetSpec("x", "X", "text_to_video", controls=[{"id": "a", "kind": "sound"}])

    def test_gmi_catalog_text_is_public_and_key_free(self) -> None:
        serialized = json.dumps(self._catalog()).lower()
        for forbidden in ("gmicloud.ai", "https://", "http://", "bearer", "api_key", "gmi_api_key", "wan3.0-video"):
            self.assertNotIn(forbidden, serialized)


if __name__ == "__main__":
    unittest.main()
