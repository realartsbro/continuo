"""Lane l130-video item 6b (VID-010): LBH latent upscale at any size, with the artist's Refine pass, on a finished H3 take.

The target is lbh-video-upscale-v1 (an upscale operation like relayvsr-video-upscale-v1, not a second H3 video graph).

Reference: the artist's RC2 graph (H3 workbench graph RC2): 1331 LTXVSeparateAVLatent -> 1332 MinimaxH3LatentUpscaler3D
(megapixels from 1063 UPSCALE TARGET, align 32, temporal chunking on, cuda, fp16) -> 1333 LTXVConcatAVLatent; Refine 1335
BasicScheduler(simple, 8, denoise 1) on the turbo model 978 -> 1336 SplitSigmas(4) -> 1337 H3V2VInit(samples = 1333) ->
1338 RandomNoise -> 1339 SamplerCustomAdvanced(guider 887 = BasicGuider on 1359 H3AdaLNLoRAFix port, sampler er_sde,
sigmas = low part) -> 1340 VAEDecode. Finish v1 (minimax-h3-finish-v1, 1.5 MP fixed) stays byte-identical.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import unittest

from tests.backend import test_h3_w1 as w1
from tests.backend.helpers import repository_root

ROOT = repository_root()
TARGET = "lbh-video-upscale-v1"
WF = ROOT / "workflows" / TARGET
FACTS = {"self_id": "a" * 64, "width": 864, "height": 480, "delivered_frames": 107, "pinned_head_frames": 0, "raw_frames": 107}


def _module():
    spec = importlib.util.spec_from_file_location("l130_h3_upscale", ROOT / "backend" / "film-suite" / "dashboard" / "generation" / "h3_upscale.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LbhCompileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _module()
        cls.profile = cls.m.load_profile(ROOT / "workflows")

    def compile(self, args, facts=FACTS, prompt="A red kite over a beach."):
        plan = self.m.validate_args({"take": "studio:" + "1" * 32, **args})
        return self.m.compile_request(graph=self.profile.graph, manifest=self.profile.manifest, plan=plan, facts=facts,
                                      staged="studio-h3/staged/abc_0.mp4", prompt=prompt)

    def test_pinned_like_finish(self) -> None:
        self.assertEqual(hashlib.sha256((WF / "manifest.json").read_bytes()).hexdigest(), self.m._PINS["manifest_sha256"])
        self.assertEqual(hashlib.sha256((WF / "workflow-api.json").read_bytes()).hexdigest(), self.m._PINS["api_sha256"])
        with self.assertRaises(self.m.H3UpscaleError) as caught:
            self.m.load_profile(ROOT / "workflows", pins={**self.m._PINS, "api_sha256": "0" * 64})
        self.assertEqual(caught.exception.reason_code, "workflow_drift")

    def test_lbh_carries_rc2_1332_with_a_free_size(self) -> None:
        compiled = self.compile({"megapixels": 2.25, "refine": False, "seed": 1})
        g = compiled["graph"]
        up = next(n["inputs"] for n in g.values() if n["class_type"] == "MinimaxH3LatentUpscaler3D")
        self.assertEqual((up["model_name"], up["mode"], up["mode.megapixels"], up["align"], up["enable_temporal_chunking"],
                          up["force_unload"], up["device"], up["precision"]),
                         ("minimax_h3_latent_upscaler_3d_fp16.safetensors", "megapixels", 2.25, 32, True, False, "cuda", "fp16"))
        self.assertNotIn("SamplerCustomAdvanced", {n["class_type"] for n in g.values()})  # refine off: no second pass
        self.assertEqual(compiled["canvas"], dict(zip(("width", "height"), self.m.upscaled_size(864, 480, 2.25))))
        self.assertEqual(compiled["finish"]["upscale_method"], "lbh")

    def test_refine_is_rc2_1335_to_1340(self) -> None:
        compiled = self.compile({"megapixels": 1.5, "refine": True, "seed": 77})
        g = compiled["graph"]
        by = {n["class_type"]: (k, n["inputs"]) for k, n in g.items()}
        sched = by["BasicScheduler"][1]
        self.assertEqual((sched["scheduler"], sched["steps"], sched["denoise"]), ("simple", 8, 1.0))
        self.assertEqual(by["SplitSigmas"][1]["step"], 4)
        self.assertEqual(by["KSamplerSelect"][1]["sampler_name"], "er_sde")
        self.assertEqual(by["RandomNoise"][1]["noise_seed"], 77)
        run = by["SamplerCustomAdvanced"][1]
        self.assertEqual(run["sigmas"], [by["SplitSigmas"][0], 1])  # the low part after step 4, as RC2 1336:1
        self.assertEqual(run["latent_image"], [by["H3V2VInit"][0], 0])
        self.assertEqual(by["H3V2VInit"][1]["samples"], [by["LTXVConcatAVLatent"][0], 0])  # the LBH latent, as RC2 1333
        guider = by["BasicGuider"][1]
        self.assertEqual(guider["model"], [by["H3AdaLNLoRAFix"][0], 0])
        self.assertEqual(by["H3AdaLNLoRAFix"][1]["mode"], "port")
        self.assertEqual(sched["model"], [by["LoraLoaderModelOnly"][0], 0])  # scheduler on the turbo model (RC2 978)
        lora = by["LoraLoaderModelOnly"][1]
        self.assertEqual(lora["strength_model"], 0.8)
        shift = by["MiniMaxH3SigmaShift"][1]
        self.assertEqual((shift["shift_video"], shift["shift_audio"]), (12.0, 3.0))
        self.assertEqual(by["MiniMaxH3ImageToVideo"][1]["prompt"], "A red kite over a beach.")
        self.assertEqual(by["VAEDecode"][1]["samples"], [by["SamplerCustomAdvanced"][0], 0])
        self.assertEqual(compiled["finish"]["upscale_method"], "lbh_refine")

    def test_audio_stays_the_takes_own(self) -> None:
        g = self.compile({"megapixels": 1.5, "refine": True, "seed": 0})["graph"]
        audio = next(n["inputs"] for n in g.values() if n["class_type"] == "VAEDecodeAudio")
        load = next(k for k, n in g.items() if n["class_type"] == "H3LoadMCtx")
        self.assertEqual(audio["samples"], [load, 2])

    def test_arguments_are_closed_and_named(self) -> None:
        for bad, words in (({"megapixels": 17, "refine": False, "seed": 0}, "0.1 to 16"),
                           ({"megapixels": 1.5, "refine": "yes", "seed": 0}, "refine is on or off"),
                           ({"megapixels": 1.5, "refine": False, "seed": 0, "rife": True}, "unknown")):
            with self.assertRaises(self.m.H3UpscaleError) as caught:
                self.m.validate_args({"take": "studio:" + "1" * 32, **bad})
            self.assertIn(words, str(caught.exception))
        plan = self.m.validate_args({"take": "studio:" + "1" * 32, "megapixels": 1.5, "refine": True, "seed": 0})
        with self.assertRaises(self.m.H3UpscaleError) as caught:
            self.m.compile_request(graph=self.profile.graph, manifest=self.profile.manifest, plan=plan, facts=FACTS,
                                   staged="studio-h3/staged/abc_0.mp4", prompt=None)
        self.assertIn("prompt", str(caught.exception))


class LbhRouteTests(unittest.TestCase):
    setUpClass = w1.FinishRouteTests.__dict__["setUpClass"]
    setUp = w1.FinishRouteTests.setUp

    def finish(self, crid, **fields):
        request = self.api.H3TakeFinishRequest(client_request_id=crid, studio_job_id=self.source_job, save_to=str(self.case.out),
                                               requested_basename="up.mp4", approved_roots=[str(self.case.root)], **fields)
        return asyncio.run(self.api.h3_take_finish(request))

    def test_lbh_refine_submits_through_the_finish_route_and_links_the_take(self) -> None:
        self.api._h3m_module.merge_take_facts(self.facts_root, self.source_job, {"prompt_sent": "A red kite over a beach."})
        result = self.finish("cr-lbh", megapixels=1.5, refine=True, seed=5)
        self.assertIn("details", result, result)
        self.assertEqual(result["details"]["target_id"], TARGET)
        graph = self.case.client.submit_bodies[0]["prompt"]
        by = {n["class_type"]: n["inputs"] for n in graph.values()}
        self.assertEqual((by["MinimaxH3LatentUpscaler3D"]["mode.megapixels"], by["RandomNoise"]["noise_seed"]), (1.5, 5))
        self.assertEqual(by["MiniMaxH3ImageToVideo"]["prompt"], "A red kite over a beach.")
        facts = self.api._h3m_module.read_take_facts(self.facts_root, result["details"]["id"])
        self.assertEqual((facts["finish"]["upscale_method"], facts["finish"]["megapixels"], facts["finish"]["source_job"]),
                         ("lbh_refine", 1.5, self.source_job))

    def test_old_finish_requests_keep_the_finish_target(self) -> None:
        result = self.finish("cr-old", upscale=True, rife=False)
        self.assertEqual(result["details"]["target_id"], "minimax-h3-finish-v1")

    def test_refine_without_a_prompt_and_rife_with_a_size_are_refused_before_the_ledger(self) -> None:
        store = self.api._comfy_store()
        from unittest import mock
        with mock.patch.object(store, "create_or_get_v4", wraps=store.create_or_get_v4) as create:
            no_prompt = self.finish("cr-np", megapixels=1.5, refine=True)
            self.assertIn("prompt", no_prompt.get("error", ""), no_prompt)
            rife = self.finish("cr-rife", megapixels=2.0, rife=True)
            self.assertIn("RIFE", rife.get("error", ""), rife)
            create.assert_not_called()
        self.assertEqual(self.case.client.submit_bodies, [])

    def test_hermes_finish_tool_names_size_and_refine(self) -> None:
        spec = importlib.util.spec_from_file_location("t_l130_lbh_tools", ROOT / "backend" / "film-suite" / "agent_tools.py")
        tools = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools)
        text = next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_take_finish")
        for words in ("megapixels 0.1-16", "refine", "LBH + Refine", "lbh-video-upscale-v1"):
            self.assertIn(words, text)
        self.api._h3m_module.merge_take_facts(self.facts_root, self.source_job, {"prompt_sent": "A kite."})
        body = {"client_request_id": "cr-lbh-hermes", "studio_job_id": self.source_job, "megapixels": 1.2, "refine": False,
                "save_to": str(self.case.out), "requested_basename": "up.mp4", "approved_roots": [str(self.case.root)]}
        sent = json.loads(asyncio.run(tools.handlers_for(self.api)["continuo_take_finish"](body)))
        self.assertTrue(sent["ok"], sent)
        self.assertEqual(sent["data"]["details"]["target_id"], TARGET)


if __name__ == "__main__":
    unittest.main()
