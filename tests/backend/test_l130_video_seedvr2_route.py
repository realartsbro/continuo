"""Lane l130-video item 6a (VID-226): SeedVR2 through the Video upscale route and Hermes' continuo_video_upscale.

The fake engine, ledger row and source take are the RelayVSR route tests' (test_w23_vsr_upscale.UpscaleRouteTests.setUp):
the submitted ComfyUI graph is read from the fake client, nothing reaches a real ComfyUI.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import unittest
from unittest import mock

import tests.backend.test_w23_vsr_upscale as vsr_tests
from tests.backend.helpers import repository_root

ROOT = repository_root()
_BASE = vsr_tests.UpscaleRouteTests
SEED = "seedvr2-video-upscale-v1"


def _tools():
    spec = importlib.util.spec_from_file_location("t_l130_seedvr2_tools", ROOT / "backend" / "film-suite" / "agent_tools.py")
    tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)
    return tools


class SeedVR2RouteTests(unittest.TestCase):
    setUpClass = _BASE.__dict__["setUpClass"]
    setUp = _BASE.setUp
    upscale = _BASE.upscale

    def test_seedvr2_submits_its_graph_and_links_the_new_take(self) -> None:
        result = self.upscale("cr-seed", method="seedvr2", scale="megapixels", megapixels=1.5, color="lab", seed=9,
                              in_frame=2, out_frame=13)
        self.assertIn("details", result, result)
        self.assertEqual(result["details"]["target_id"], SEED)
        graph = self.case.client.submit_bodies[0]["prompt"]
        by = {n["class_type"]: n["inputs"] for n in graph.values()}
        self.assertEqual(by["UNETLoader"]["unet_name"], "seedvr2_7b_int8_convrot.safetensors")
        self.assertEqual((by["ResizeImageMaskNode"]["resize_type"], by["ResizeImageMaskNode"]["resize_type.megapixels"]),
                         ("scale total pixels", 1.5))
        self.assertEqual((by["SeedVR2PostProcessing"]["color_correction_method"], by["KSampler"]["seed"]), ("lab", 9))
        self.assertEqual((by["ImageFromBatch"]["batch_index"], by["ImageFromBatch"]["length"]), (2, 12))
        self.assertEqual(by["LoadVideo"]["file"], self.uploads[0][0])
        facts = self.api._h3m_module.read_take_facts(self.facts_root, result["details"]["id"])
        up = facts["upscale"]
        self.assertEqual((up["relation"], up["method"], up["source_job"], up["megapixels"], up["color"]),
                         ("upscales", "seedvr2", self.source_job, 1.5, "lab"))
        self.assertEqual(self.take.read_bytes(), self.take_bytes)
        row = self.api._comfy_store().get_scoped(studio_job_id=result["details"]["id"], expected_project_id=None, field_present=True)
        self.assertEqual(row.request["args"]["take"], self.source_job)
        self.assertNotIn(str(self.case.root), row.request_json)

    def test_relayvsr_stays_the_default_method(self) -> None:
        result = self.upscale("cr-relay-default")
        self.assertEqual(result["details"]["target_id"], "relayvsr-video-upscale-v1")

    def test_settings_of_the_other_method_and_bad_values_are_refused_before_the_ledger(self) -> None:
        store = self.api._comfy_store()
        with mock.patch.object(store, "create_or_get_v4", wraps=store.create_or_get_v4) as create:
            for crid, settings, words in (("cr-s1", {"method": "seedvr2", "detail": 0.5}, "detail"),
                                          ("cr-s2", {"method": "seedvr2", "scale": "megapixels", "megapixels": 17.0}, "0.1 to 16"),
                                          ("cr-s3", {"method": "seedvr2", "color": "vivid"}, "lab, wavelet, adain or none"),
                                          ("cr-s4", {"color": "lab"}, "SeedVR2")):
                answer = self.upscale(crid, **settings)
                self.assertIn(words, answer.get("error", ""), (settings, answer))
            create.assert_not_called()
        self.assertEqual(self.case.client.submit_bodies, [])

    def test_settings_route_answers_the_seedvr2_options_and_plan(self) -> None:
        answer = asyncio.run(self.api.video_take_upscale_settings(self.api.VideoUpscaleSettingsRequest(
            studio_job_id=self.source_job, method="seedvr2", settings={"multiplier": 2.0})))
        self.assertEqual(answer["target_id"], SEED)
        self.assertEqual(answer["options"]["color"], ["lab", "wavelet", "adain", "none"])
        self.assertEqual(answer["plan"]["canvas"], {"width": 1920, "height": 1088})
        self.assertEqual(answer["methods"], ["relayvsr", "seedvr2"])

    def test_hermes_upscale_tool_reaches_seedvr2(self) -> None:
        tools = _tools()
        text = next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_video_upscale")
        for words in ("method relayvsr|seedvr2", "SeedVR2", "megapixels 0.1-16", "multiplier 1-8", "color lab|wavelet|adain|none"):
            self.assertIn(words, text)
        handlers = tools.handlers_for(self.api)
        body = {"client_request_id": "cr-seed-hermes", "studio_job_id": self.source_job, "method": "seedvr2", "multiplier": 1.5,
                "save_to": str(self.case.out), "requested_basename": "up.mp4", "approved_roots": [str(self.case.root)]}
        sent = json.loads(asyncio.run(handlers["continuo_video_upscale"](body)))
        self.assertTrue(sent["ok"], sent)
        self.assertEqual(sent["data"]["details"]["target_id"], SEED)
        resize = next(n["inputs"] for n in self.case.client.submit_bodies[0]["prompt"].values() if n["class_type"] == "ResizeImageMaskNode")
        self.assertEqual(resize["resize_type.multiplier"], 1.5)

    def test_seedvr2_is_a_registered_operation(self) -> None:
        resolved = self.api._generation_registry.DEFAULT_REGISTRY.resolve("comfyui-local", SEED)
        self.assertEqual(resolved.label, "SeedVR2 · Video upscale")


del _BASE

if __name__ == "__main__":
    unittest.main()
