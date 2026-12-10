"""Lane l130-video item 6a (VID-226): SeedVR2 as a video upscale method on any finished video take.

Reference: the artist's installed blueprint ``ComfyUI/blueprints/Upscale Video (SeedVR2 3B Int8).json`` (core nodes
of ComfyUI 0.45.0, comfy_extras/nodes_seedvr.py): GetVideoComponents -> ResizeImageMaskNode -> SeedVR2Preprocess ->
VAEEncodeTiled(512, 128, 64, 8) -> SeedVR2Conditioning -> KSampler(1 step, cfg 1, euler / simple, denoise 1,
positive / negative of the conditioning) -> VAEDecodeTiled(512, 128, 64, 8) -> SeedVR2PostProcessing(color, the
resized frames as reference) -> CreateVideo(fps of the source) -> SaveVideo. The files are the ones already on disk
(7B int8 + ema VAE fp16); the blueprint's 3B file is not on disk and is never fetched. The custom node pack
seedvr2_videoupscaler downloads models on first use and is not used.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = "seedvr2-video-upscale-v1"
WF = ROOT / "workflows" / TARGET
FIXTURE = ROOT / "tests" / "backend" / "fixtures" / "vsr" / "object_info_seedvr2_0.45.0.json"
SRC = {"width": 864, "height": 480, "frames": 107, "fps": 24.0, "audio": True}


def _module():
    spec = importlib.util.spec_from_file_location(
        "l130_seedvr2", ROOT / "backend" / "film-suite" / "dashboard" / "generation" / "video_upscale_seedvr2.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SeedVR2PinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _module()
        cls.profile = cls.m.load_profile(ROOT / "workflows")

    def test_workflow_folder_is_pinned_like_relayvsr(self) -> None:
        manifest_raw = (WF / "manifest.json").read_bytes()
        api_raw = (WF / "workflow-api.json").read_bytes()
        self.assertEqual(hashlib.sha256(manifest_raw).hexdigest(), self.m._PINS["manifest_sha256"])
        self.assertEqual(hashlib.sha256(api_raw).hexdigest(), self.m._PINS["api_sha256"])
        manifest = json.loads(manifest_raw)
        self.assertEqual((manifest["id"], manifest["provider_id"], manifest["runtime_compatibility"]["policy"]),
                         (TARGET, "comfyui-local", "schema_verified"))
        self.assertEqual(manifest["policy"]["model_download"], "never_automatic")
        self.assertEqual(manifest["policy"]["custom_node_install"], "never")

    def test_graph_is_the_artists_blueprint_chain(self) -> None:
        g = self.profile.graph
        by = {n["class_type"]: (k, n["inputs"]) for k, n in g.items()}
        self.assertEqual(set(by), {"LoadVideo", "GetVideoComponents", "ImageFromBatch", "TrimAudioDuration", "ResizeImageMaskNode",
                                   "SeedVR2Preprocess", "VAELoader", "VAEEncodeTiled", "UNETLoader", "SeedVR2Conditioning",
                                   "KSampler", "VAEDecodeTiled", "SeedVR2PostProcessing", "CreateVideo", "SaveVideo"})
        for tiled in ("VAEEncodeTiled", "VAEDecodeTiled"):  # blueprint widgets [512, 128, 64, 8]
            i = by[tiled][1]
            self.assertEqual((i["tile_size"], i["overlap"], i["temporal_size"], i["temporal_overlap"]), (512, 128, 64, 8))
        k = by["KSampler"][1]
        cond = by["SeedVR2Conditioning"][0]
        self.assertEqual((k["steps"], k["cfg"], k["sampler_name"], k["scheduler"], k["denoise"]), (1, 1.0, "euler", "simple", 1.0))
        self.assertEqual((k["positive"], k["negative"], k["latent_image"]), ([cond, 0], [cond, 1], [by["VAEEncodeTiled"][0], 0]))
        self.assertEqual(by["SeedVR2Conditioning"][1]["vae_conditioning"], [by["VAEEncodeTiled"][0], 0])
        self.assertEqual(by["SeedVR2Preprocess"][1]["resized_images"], [by["ResizeImageMaskNode"][0], 0])
        post = by["SeedVR2PostProcessing"][1]
        self.assertEqual((post["images"], post["original_resized_images"]),
                         ([by["VAEDecodeTiled"][0], 0], [by["ResizeImageMaskNode"][0], 0]))
        self.assertEqual(by["CreateVideo"][1]["fps"], [by["GetVideoComponents"][0], 2])
        self.assertEqual(by["UNETLoader"][1]["unet_name"], "seedvr2_7b_int8_convrot.safetensors")
        self.assertEqual(by["VAELoader"][1]["vae_name"], "seedvr2_ema_vae_fp16.safetensors")

    def test_fingerprint_rederives_from_the_committed_object_info(self) -> None:
        spec = importlib.util.spec_from_file_location("l130_rp", ROOT / "backend" / "film-suite" / "dashboard" / "generation" / "runtime_policy.py")
        rp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rp)
        manifest = json.loads((WF / "manifest.json").read_text(encoding="utf-8"))
        info = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(rp.derive_fingerprint(self.profile.graph, manifest, info), manifest["schema_fingerprint"])
        self.assertIsNone(rp.schema_problem(manifest["schema_fingerprint"], info))
        self.assertEqual(info["LoadVideo"]["input"]["required"]["file"][1]["options"], [])  # no file names of the artist

    def test_a_drifted_graph_is_refused(self) -> None:
        with self.assertRaises(self.m.SeedVR2Error) as caught:
            self.m.load_profile(ROOT / "workflows", pins={**self.m._PINS, "api_sha256": "0" * 64})
        self.assertEqual(caught.exception.reason_code, "workflow_drift")


class SeedVR2SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _module()
        cls.profile = cls.m.load_profile(ROOT / "workflows")

    def compile(self, settings, source=SRC):
        plan = self.m.plan(self.m.normalize_settings(settings), source)
        return plan, self.m.compile_request(graph=self.profile.graph, manifest=self.profile.manifest, plan=plan,
                                            upload="filmsuite-vsr-" + "a" * 32 + ".mp4 [temp]")

    def test_defaults_are_the_blueprint_values(self) -> None:
        self.assertEqual(self.m.DEFAULTS, {"scale": "multiplier", "multiplier": 2.0, "color": "none", "seed": 0})
        options = self.m.settings_options()
        self.assertEqual(options["color"], ["lab", "wavelet", "adain", "none"])
        self.assertEqual(options["scale"], ["multiplier", "megapixels"])
        self.assertEqual((options["megapixels"]["min"], options["megapixels"]["max"]), (0.1, 16.0))
        self.assertEqual((options["multiplier"]["min"], options["multiplier"]["max"]), (1.0, 8.0))

    def test_multiplier_reaches_the_graph(self) -> None:
        plan, g = self.compile({"multiplier": 2.0, "color": "lab", "seed": 7})
        by = {n["class_type"]: n["inputs"] for n in g.values()}
        self.assertEqual((by["ResizeImageMaskNode"]["resize_type"], by["ResizeImageMaskNode"]["resize_type.multiplier"]),
                         ("scale by multiplier", 2.0))
        self.assertEqual((by["SeedVR2PostProcessing"]["color_correction_method"], by["KSampler"]["seed"]), ("lab", 7))
        self.assertEqual(plan["canvas"], {"width": 1728, "height": 960})

    def test_free_megapixels_reach_the_graph_and_the_canvas_follows_the_node(self) -> None:
        plan, g = self.compile({"scale": "megapixels", "megapixels": 1.5})
        node = next(n["inputs"] for n in g.values() if n["class_type"] == "ResizeImageMaskNode")
        self.assertEqual((node["resize_type"], node["resize_type.megapixels"]), ("scale total pixels", 1.5))
        self.assertNotIn("resize_type.multiplier", node)
        s = math.sqrt(int(1.5 * 1024 * 1024) / (864 * 480))  # comfy_extras/nodes_post_processing.scale_total_pixels
        self.assertEqual(plan["canvas"], {"width": round(864 * s), "height": round(480 * s)})

    def test_out_of_range_and_unknown_settings_are_refused_with_the_limit(self) -> None:
        for bad, words in (({"scale": "megapixels", "megapixels": 17}, "0.1 to 16"), ({"multiplier": 9}, "1 to 8"),
                           ({"color": "vivid"}, "lab, wavelet, adain or none"), ({"steps": 4}, "unknown setting")):
            with self.assertRaises(self.m.SeedVR2Error) as caught:
                self.m.normalize_settings(bad)
            self.assertIn(words, str(caught.exception), bad)

    def test_in_out_cuts_frames_and_audio_and_a_silent_take_has_no_audio_node(self) -> None:
        plan, g = self.compile({"in_frame": 4, "out_frame": 15})
        by = {n["class_type"]: n["inputs"] for n in g.values()}
        self.assertEqual((by["ImageFromBatch"]["batch_index"], by["ImageFromBatch"]["length"]), (4, 12))
        self.assertEqual(by["TrimAudioDuration"]["start_index"], round(4 / 24, 6))
        _plan, silent = self.compile({}, {**SRC, "audio": False})
        self.assertNotIn("TrimAudioDuration", {n["class_type"] for n in silent.values()})
        self.assertNotIn("audio", next(n["inputs"] for n in silent.values() if n["class_type"] == "CreateVideo"))

    def test_take_facts_name_the_method(self) -> None:
        plan, _g = self.compile({"scale": "megapixels", "megapixels": 2.0, "color": "wavelet"})
        facts = self.m.take_facts(plan, "studio:" + "e" * 32, "b" * 64)
        self.assertEqual((facts["relation"], facts["method"], facts["megapixels"], facts["color"]),
                         ("upscales", "seedvr2", 2.0, "wavelet"))


if __name__ == "__main__":
    unittest.main()
