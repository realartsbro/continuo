"""Lane l130-video items 3 and 4 (VID-008, VID-009): the sampling set and the LoRA list, compiled against the artist's RC2.

Graph equivalence: for values the artist uses in H3 workbench graph RC2, the graph Continuo sends carries the same
node inputs as his workflow (node ids differ; the compare is by class and input values along the model / sigma chain).

RC2 nodes (read from the file):
- 968 MiniMaxH3SigmaShift [12, 3]; 978 LoraLoaderModelOnly turbo 0.8 on 968; 805 BasicScheduler [beta, 12, 1] on 978;
  804 KSamplerSelect er_sde.
- SPLIT LoRA: 1244 PrimitiveFloat 0.33 (turbo share of pass 1) -> 1235 SplitSigmasDenoise(sigmas 899, denoise 1244);
  1236 BasicGuider(model 968 = base, no turbo); 1238 SamplerCustomAdvanced PASS 1 HEAD (noise 886, guider 1236,
  sampler 897, sigmas 1235:0 high, latent init); the tail runs on the turbo guider with 1237 DisableNoise, sigmas
  1235:1 low and latent 1238:0 (switches 1239 / 1240 / 1241).
- USER LORAS 1364 Power Lora Loader (any number, each on/off + strength); 1367 LMS LoRA minimax_h3_lms_v1.0_r64 1.0.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import unittest

from tests.backend.helpers import repository_root

ROOT = repository_root()
GEN = ROOT / "backend" / "film-suite" / "dashboard" / "generation"
FRAMES = "minimax-h3-frames-v1"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, GEN / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _args(**over):
    args = {"prompt": "A harbour at dawn.", "duration_seconds": 4, "seed": 1, "aspect_ratio": "16:9 (Widescreen)",
            "megapixels": 0.5, "steps": 12, "sampler_name": "er_sde", "scheduler": "beta"}
    args.update(over)
    return args


def _by_class(graph, class_type):
    return {nid: n for nid, n in graph.items() if n["class_type"] == class_type}


class SamplingSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.h3c = _load("l130_ss_h3c", "h3_conditioning.py")
        cls.profile = cls.h3c.load_h3_profile(FRAMES, ROOT / "workflows")

    def _compile(self, **over):
        args = _args(**over)
        plan = self.h3c.validate_args(FRAMES, args)
        return self.h3c.compile_h3_conditioning_request(graph=self.profile.graph, manifest=self.profile.manifest,
                                                        args=args, media={})["graph"], plan

    def test_turbo_off_sends_no_turbo_lora(self) -> None:
        graph, plan = self._compile(turbo=False)
        loras = [n["inputs"]["lora_name"] for n in _by_class(graph, "LoraLoaderModelOnly").values()]
        self.assertFalse([name for name in loras if "turbo" in name])
        self.assertEqual(plan["controls"]["turbo"], False)

    def test_rc2_turbo_chain_is_equivalent(self) -> None:
        graph, _ = self._compile(turbo_strength=0.8, sigma_shift_video=12.0, sigma_shift_audio=3.0)
        shift = _by_class(graph, "MiniMaxH3SigmaShift")
        self.assertEqual([(n["inputs"]["shift_video"], n["inputs"]["shift_audio"]) for n in shift.values()], [(12.0, 3.0)])
        (turbo_id, turbo), = _by_class(graph, "LoraLoaderModelOnly").items()
        self.assertEqual(turbo["inputs"]["strength_model"], 0.8)                      # RC2 978: 0.8
        self.assertEqual(turbo["inputs"]["model"], [next(iter(shift)), 0])            # RC2 978 <- 968
        (sched_id, sched), = _by_class(graph, "BasicScheduler").items()
        self.assertEqual((sched["inputs"]["scheduler"], sched["inputs"]["steps"], sched["inputs"]["denoise"]), ("beta", 12, 1.0))
        self.assertEqual(sched["inputs"]["model"], [turbo_id, 0])                     # RC2 805 <- 978
        self.assertEqual([n["inputs"]["sampler_name"] for n in _by_class(graph, "KSamplerSelect").values()], ["er_sde"])

    def test_split_lora_is_the_rc2_split(self) -> None:
        graph, plan = self._compile(turbo_split=0.33)
        self.assertEqual(plan["controls"]["turbo_split"], 0.33)
        (split_id, split), = _by_class(graph, "SplitSigmasDenoise").items()
        (sched_id, _), = _by_class(graph, "BasicScheduler").items()
        self.assertEqual(split["inputs"], {"sigmas": [sched_id, 0], "denoise": 0.33})   # RC2 1235(899, 1244 = 0.33)
        runs = _by_class(graph, "SamplerCustomAdvanced")
        head = next(n for n in runs.values() if n["inputs"]["sigmas"] == [split_id, 0])
        tail = next(n for n in runs.values() if n["inputs"]["sigmas"] == [split_id, 1])
        head_id = next(k for k, v in runs.items() if v is head)
        guiders = _by_class(graph, "BasicGuider")
        shift_id = next(iter(_by_class(graph, "MiniMaxH3SigmaShift")))
        (turbo_id, _), = _by_class(graph, "LoraLoaderModelOnly").items()
        self.assertEqual(guiders[head["inputs"]["guider"][0]]["inputs"]["model"], [shift_id, 0])   # RC2 1236 <- 968 (no turbo)
        self.assertEqual(guiders[tail["inputs"]["guider"][0]]["inputs"]["model"], [turbo_id, 0])   # turbo on the tail
        self.assertEqual(graph[tail["inputs"]["noise"][0]]["class_type"], "DisableNoise")          # RC2 1237 / 1239
        self.assertEqual(tail["inputs"]["latent_image"], [head_id, 0])                             # RC2 1241 <- 1238
        self.assertEqual(graph[head["inputs"]["noise"][0]]["class_type"], "RandomNoise")
        self.assertEqual(head["inputs"]["sampler"], tail["inputs"]["sampler"])                      # RC2 897 both

    def test_split_needs_turbo_and_a_share_that_leaves_steps_on_both_sides(self) -> None:
        for bad in ({"turbo": False, "turbo_split": 0.33}, {"turbo_split": 0.0}, {"turbo_split": 1.0},
                    {"turbo_split": 0.01}, {"turbo_split": "0.3"}, {"turbo_split": 0.33, "engine": "shark"},
                    {"turbo_split": 0.33, "recipe": "sandwich"}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.h3c.validate_args(FRAMES, _args(**bad))

    def test_without_split_the_graph_is_unchanged(self) -> None:
        a, _ = self._compile(turbo_strength=0.7)
        self.assertFalse(_by_class(a, "SplitSigmasDenoise"))


class LoraListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.h3c = _load("l130_ll_h3c", "h3_conditioning.py")
        cls.profile = cls.h3c.load_h3_profile(FRAMES, ROOT / "workflows")

    def _compile(self, **over):
        args = _args(**over)
        plan = self.h3c.validate_args(FRAMES, args)
        return self.h3c.compile_h3_conditioning_request(graph=self.profile.graph, manifest=self.profile.manifest,
                                                        args=args, media={})["graph"], plan

    def test_any_number_of_loras_each_on_off_with_strength(self) -> None:
        loras = [{"file": f"h3/style_{i}.safetensors", "strength": round(0.1 * i, 2), "enabled": i % 3 != 0} for i in range(1, 13)]
        loras.append({"file": "minimax_h3_lms_v1.0_r64.safetensors", "strength": 1.0})     # RC2 1367, enabled by default
        graph, plan = self._compile(loras=loras)
        sent = [(n["inputs"]["lora_name"].replace("\\", "/"), n["inputs"]["strength_model"])
                for n in _by_class(graph, "LoraLoaderModelOnly").values() if "turbo" not in n["inputs"]["lora_name"]]
        on = [(x["file"], x["strength"]) for x in loras if x.get("enabled", True)]
        self.assertEqual(sorted(sent), sorted(on))
        self.assertEqual(len(plan["controls"]["loras"]), 13)                 # the take records off ones too
        self.assertEqual(sum(1 for x in plan["controls"]["loras"] if x.get("enabled") is False), 4)

    def test_all_off_is_the_graph_without_loras(self) -> None:
        graph, _ = self._compile(loras=[{"file": "h3/a.safetensors", "strength": 0.5, "enabled": False}])
        self.assertFalse(_by_class(graph, "H3AdaLNLoRAFix"))
        self.assertEqual(len(_by_class(graph, "LoraLoaderModelOnly")), 1)    # only the turbo LoRA

    def test_a_bad_row_is_refused(self) -> None:
        for bad in ([{"file": "a.safetensors", "strength": 1, "enabled": "yes"}], [{"file": "a.safetensors"}],
                    [{"file": "a.safetensors", "strength": 3}], [{"file": "a.safetensors", "strength": 1}] * 2,
                    [{"file": f"{i}.safetensors", "strength": 1} for i in range(65)]):
            with self.subTest(bad=json.dumps(bad)[:60]):
                with self.assertRaises(ValueError):
                    self.h3c.validate_args(FRAMES, _args(loras=copy.deepcopy(bad)))


if __name__ == "__main__":
    unittest.main()
