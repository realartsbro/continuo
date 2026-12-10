"""Lane l130-video item 5 (MOD-059 second part, MOD-021): a model file per role in a Video submit.

The listing exists (continuo_model_choices). Here: args.files {role: file} on Frames / References / Extend / Prepend /
Fill gap renders with exactly that file (written at the role's loader in the sent graph), the take records it, a file
that does not fit is refused before the ledger with the reason, and the H3 hybrid model is one such choice.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import unittest
from unittest import mock

import tests.backend.test_h3_controls as h3_controls_tests
from tests.backend.helpers import repository_root

ROOT = repository_root()
GEN = ROOT / "backend" / "film-suite" / "dashboard" / "generation"
FRAMES, REFS, _scalars = h3_controls_tests.FRAMES, h3_controls_tests.REFS, h3_controls_tests._scalars
_BASE = h3_controls_tests.H3ControlsRouteTests
HYBRID = "minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors"   # RC2 node 1361 (MOD-021)
VAE_FP16 = "minimax_h3_video_vae_fp16.safetensors"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, GEN / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FilesShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.h3c = _load("l130_files_h3c", "h3_conditioning.py")
        cls.h3x = _load("l130_files_h3x", "h3_continuation.py")

    def test_files_is_part_of_the_plan(self) -> None:
        plan = self.h3c.validate_args(FRAMES, _scalars(files={"diffusion_model": HYBRID, "video_vae": VAE_FP16}))
        self.assertEqual(plan["files"], {"diffusion_model": HYBRID, "video_vae": VAE_FP16})
        self.assertNotIn("files", self.h3c.validate_args(FRAMES, _scalars()))
        cont = {"prompt": "On.", "duration_seconds": 2, "seed": 1, "steps": 8, "sampler_name": "res_multistep",
                "scheduler": "simple", "source": "C:/t/a.mp4", "files": {"diffusion_model": HYBRID}}
        self.assertEqual(self.h3x.validate_args("minimax-h3-extend-mctx-v1", cont)["files"], {"diffusion_model": HYBRID})

    def test_bad_shapes_are_refused(self) -> None:
        for bad in ({}, [], {"diffusion_model": ""}, {"Diffusion": HYBRID}, {"diffusion_model": 3},
                    {"diffusion_model": "a\x00b.safetensors"}, {f"r{i}": "x.safetensors" for i in range(13)}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.h3c.validate_args(FRAMES, _scalars(files=bad))

    def test_turbo_lora_file_needs_turbo_on(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.h3c.validate_args(FRAMES, _scalars(turbo=False, files={"turbo_lora": "minimax_h3_turbo_v1.safetensors"}))
        self.assertIn("turbo", str(caught.exception))


class FilesRouteTests(unittest.TestCase):
    setUpClass = _BASE.__dict__["setUpClass"]
    setUp = _BASE.setUp
    _submit = _BASE._submit
    _finish = _BASE._finish

    def _fits(self, state="fits", reason="its layout matches"):
        def check(role, name, **kwargs):
            return {"name": name, "state": state if name != role["default"] else "fits", "reason": reason}
        return mock.patch.object(self.api._model_choice_module, "check", side_effect=check)

    def test_the_hybrid_model_renders_through_hermes_and_the_take_records_it(self) -> None:
        spec = importlib.util.spec_from_file_location("t_l130_files_tools", ROOT / "backend" / "film-suite" / "agent_tools.py")
        tools = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools)
        text = next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_video_submit")
        self.assertIn("args.files", text)
        self.assertNotIn("no submit takes the choice yet", next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_model_choices"))
        handlers = tools.handlers_for(self.api)
        body = {"schema": "studio.generation-request/1", "provider_id": "comfyui-local", "target_id": FRAMES,
                "args": _scalars(files={"diffusion_model": HYBRID}), "client_request_id": "cr-l130-hybrid",
                "save_to": str(self.out), "requested_basename": "hybrid.mp4", "approved_roots": [str(self.root)]}
        with self._fits():
            sent = json.loads(asyncio.run(handlers["continuo_video_submit"](body)))
        self.assertTrue(sent["ok"], sent)
        graph = self.client.submit_bodies[0]["prompt"]
        self.assertEqual(graph["1"]["inputs"]["unet_name"], HYBRID)
        self.assertEqual(sent["data"]["details"]["files"], {"diffusion_model": HYBRID})

    def test_a_file_that_does_not_fit_is_refused_before_the_ledger(self) -> None:
        store = self.api._comfy_store()
        with self._fits("does_not_fit", "3 of its 1200 tensors have another shape"), \
                mock.patch.object(store, "create_or_get_v4", wraps=store.create_or_get_v4) as create:
            refused = self._submit(_scalars(files={"video_vae": VAE_FP16}), "cr-l130-files-bad")
            create.assert_not_called()
        self.assertEqual(refused.get("reason_code"), "invalid_request", refused)
        self.assertIn("3 of its 1200 tensors have another shape", refused["error"])
        self.assertEqual(self.client.submit_bodies, [])

    def test_an_unknown_role_is_refused_with_the_roles_of_the_target(self) -> None:
        with self._fits():
            refused = self._submit(_scalars(files={"upscaler": "x.safetensors"}), "cr-l130-files-role")
        self.assertEqual(refused.get("reason_code"), "invalid_request", refused)
        self.assertIn("diffusion_model", refused["error"])


del _BASE

if __name__ == "__main__":
    unittest.main()
