"""Lane l130-video item 2 (VID-005, VID-008, GEM-224): every sampler and scheduler the installed ComfyUI offers, in every
H3 mode with a sampler (Text = Frames without keyframes, Frames, References, Extend / Prepend / Fill gap).

Stored list: ComfyUI 0.45.0 /object_info on the artist's machine (64 samplers, 11 schedulers, RES4LYF installed).
A name the live engine lacks is refused before the ledger in words; the graph carries the chosen names.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import unittest

from tests.backend.helpers import repository_root

_PACKAGE = "l130_video_samplers_generation"
GEN = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
H3_TARGETS = ("minimax-h3-frames-v1", "minimax-h3-references-v1", "minimax-h3-extend-mctx-v1",
              "minimax-h3-prepend-mctx-v1", "minimax-h3-bridge-mctx-v1")
# The artist's RC2 graph (H3 workbench graph RC2): KSamplerSelect 1026/804 er_sde, 815 res_multistep;
# BasicScheduler 1027/805/817 beta, 1335 simple; Hivemind practice: euler for sound (message 1572268888916496528).
ARTIST = (("er_sde", "beta"), ("res_multistep", "simple"), ("dpmpp_2m", "karras"), ("res_2s", "bong_tangent"),
          ("euler", "beta57"), ("uni_pc", "kl_optimal"))


def _load_package():
    for name in list(sys.modules):
        if name == _PACKAGE or name.startswith(f"{_PACKAGE}."):
            sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(_PACKAGE, GEN / "__init__.py", submodule_search_locations=[str(GEN)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[_PACKAGE] = package
    spec.loader.exec_module(package)
    return package


def _args(**over):
    args = {"prompt": "A harbour at dawn.", "duration_seconds": 4, "seed": 1, "aspect_ratio": "16:9 (Widescreen)",
            "megapixels": 0.5, "steps": 8, "sampler_name": "er_sde", "scheduler": "beta"}
    args.update(over)
    return args


def _cont_args(**over):
    args = {"prompt": "She walks on.", "duration_seconds": 2, "seed": 1, "steps": 8, "sampler_name": "res_multistep",
            "scheduler": "simple", "source": "C:/t/a.mp4"}
    args.update(over)
    return args


class SamplerListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _load_package()
        cls.lists = importlib.import_module(f"{_PACKAGE}.h3_samplers")
        cls.h3c = importlib.import_module(f"{_PACKAGE}.h3_conditioning")
        cls.h3x = importlib.import_module(f"{_PACKAGE}.h3_continuation")
        cls.ri = importlib.import_module(f"{_PACKAGE}.request_identity")
        cls.registry = importlib.import_module(f"{_PACKAGE}.registry")

    def test_the_stored_list_is_the_installed_engines(self) -> None:
        self.assertEqual(len(self.lists.SAMPLERS), 64)
        self.assertEqual(len(self.lists.SCHEDULERS), 11)
        self.assertEqual(len(set(self.lists.SAMPLERS)), 64)
        for name in ("er_sde", "res_multistep", "euler", "dpmpp_2m", "res_2s", "uni_pc", "lcm"):
            self.assertIn(name, self.lists.SAMPLERS)
        for name in ("beta", "simple", "karras", "beta57", "bong_tangent", "kl_optimal"):
            self.assertIn(name, self.lists.SCHEDULERS)

    def test_every_h3_mode_lists_every_sampler_and_scheduler(self) -> None:
        catalog = self.registry.catalog()
        controls = {t["id"]: {c["id"]: c for c in t.get("controls", [])} for p in catalog["providers"] for t in p["targets"]}
        for target in H3_TARGETS:
            with self.subTest(target=target):
                self.assertEqual(set(controls[target]["sampler_name"]["options"]), set(self.lists.SAMPLERS))
                self.assertEqual(set(controls[target]["scheduler"]["options"]), set(self.lists.SCHEDULERS))
        # Defaults unchanged (er_sde / beta on the conditioning targets, res_multistep / simple on continuation).
        self.assertEqual(controls["minimax-h3-frames-v1"]["sampler_name"]["default"], "er_sde")
        self.assertEqual(controls["minimax-h3-extend-mctx-v1"]["scheduler"]["default"], "simple")

    def test_the_artists_pairs_validate_and_reach_the_graph(self) -> None:
        for sampler, scheduler in ARTIST:
            with self.subTest(sampler=sampler, scheduler=scheduler):
                for target in ("minimax-h3-frames-v1", "minimax-h3-references-v1"):
                    plan = self.h3c.validate_args(target, _args(sampler_name=sampler, scheduler=scheduler))
                    self.assertEqual((plan["sampler_name"], plan["scheduler"]), (sampler, scheduler))
                plan = self.h3x.validate_args("minimax-h3-extend-mctx-v1", _cont_args(sampler_name=sampler, scheduler=scheduler))
                self.assertEqual((plan["sampler_name"], plan["scheduler"]), (sampler, scheduler))

    def test_an_unknown_name_is_refused_with_the_fact(self) -> None:
        for bad in ({"sampler_name": "dpmpp_9x"}, {"scheduler": "warp"}, {"sampler_name": ""}, {"scheduler": 3}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    self.h3c.validate_args("minimax-h3-frames-v1", _args(**bad))
                self.assertNotIn("approved preset", str(caught.exception))
                with self.assertRaises(ValueError):
                    self.h3x.validate_args("minimax-h3-extend-mctx-v1", _cont_args(**bad))

    def test_the_live_engine_decides_names_outside_the_old_three(self) -> None:
        info = {"KSamplerSelect": {"input": {"required": {"sampler_name": [["euler", "er_sde", "dpmpp_2m"], {}]}}},
                "BasicScheduler": {"input": {"required": {"scheduler": [["simple", "beta", "karras"], {}]}}}}
        self.assertIsNone(self.lists.live_problem("dpmpp_2m", "karras", info))
        self.assertIn("res_2s", self.lists.live_problem("res_2s", "beta", info))
        self.assertIn("bong_tangent", self.lists.live_problem("er_sde", "bong_tangent", info))
        self.assertIsNone(self.lists.live_problem("er_sde", "beta", None))  # the 1.2.6 names need no live read
        self.assertIn("KSamplerSelect", self.lists.live_problem("res_2s", "beta", None))

    def test_the_durable_identity_takes_every_listed_name(self) -> None:
        for sampler, scheduler in ARTIST:
            with self.subTest(sampler=sampler):
                result = self.ri._h3_conditioning_args(_args(sampler_name=sampler, scheduler=scheduler), "minimax-h3-frames-v1")
                self.assertEqual(result["sampler_name"], sampler)


if __name__ == "__main__":
    unittest.main()
