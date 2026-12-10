"""Lane l130-video: every new Video value through the Suite's own /submit and through Hermes' tool handlers.

The fake engine and admission are the ones of tests/backend/test_h3_controls.py (H3ControlsRouteTests.setUp):
the submitted ComfyUI graph is read from the fake client, nothing reaches a real ComfyUI.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import unittest
from unittest import mock

import tests.backend.test_h3_controls as h3_controls_tests
from tests.backend.helpers import repository_root

FRAMES, REFS, _scalars = h3_controls_tests.FRAMES, h3_controls_tests.REFS, h3_controls_tests._scalars
_BASE = h3_controls_tests.H3ControlsRouteTests  # its fake engine (deleted below so pytest does not collect it twice)

ROOT = repository_root()


def _tools():
    spec = importlib.util.spec_from_file_location("t_l130_video_agent_tools", ROOT / "backend" / "film-suite" / "agent_tools.py")
    tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)
    return tools


def _selector(w_ratio, h_ratio, megapixels):
    """ComfyUI 0.45.0 ResolutionSelector.execute (comfy_extras/nodes_resolution.py:80-86), multiple 32."""
    scale = (megapixels * 1024 * 1024 / (w_ratio * h_ratio)) ** 0.5
    return round(w_ratio * scale / 32) * 32, round(h_ratio * scale / 32) * 32


class L130VideoRouteTests(unittest.TestCase):
    setUpClass = _BASE.__dict__["setUpClass"]
    setUp = _BASE.setUp
    _submit = _BASE._submit
    _finish = _BASE._finish

    def _body(self, args, crid, target=FRAMES):
        return {"schema": "studio.generation-request/1", "provider_id": "comfyui-local", "target_id": target, "args": args,
                "client_request_id": crid, "save_to": str(self.out), "requested_basename": f"{crid}.mp4",
                "approved_roots": [str(self.root)]}

    def test_free_size_reaches_the_graph_through_hermes_and_the_page(self) -> None:
        tools = _tools()
        text = next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_video_submit")
        for words in ("any size from 0.1 to 16 MP", "megapixels_not_offered", "1 MP = 1024x1024 px", "3:2 and 2:3"):
            self.assertIn(words, text)
        handlers = tools.handlers_for(self.api)
        args = _scalars(megapixels=2.0, aspect_ratio="2:3 (Portrait Photo)")
        sent = json.loads(asyncio.run(handlers["continuo_video_submit"](self._body(args, "cr-l130-size"))))
        self.assertTrue(sent["ok"], sent)
        graph = self.client.submit_bodies[0]["prompt"]
        self.assertEqual((graph["8"]["inputs"]["width"], graph["8"]["inputs"]["height"]), _selector(2, 3, 2.0))
        self._finish(sent["data"]["details"]["id"])
        page = self._submit(_scalars(megapixels=0.3), "cr-l130-size-page", target=REFS)
        self.assertIn("details", page, page)
        graph = self.client.submit_bodies[1]["prompt"]
        self.assertEqual((graph["8"]["inputs"]["width"], graph["8"]["inputs"]["height"]), _selector(16, 9, 0.3))

    def test_a_size_outside_the_limit_is_refused_before_the_ledger(self) -> None:
        store = self.api._comfy_store()
        with mock.patch.object(store, "create_or_get_v4", wraps=store.create_or_get_v4) as create:
            for index, value in enumerate((16.5, 0.05)):
                with self.subTest(megapixels=value):
                    result = self._submit(_scalars(megapixels=value), f"cr-l130-size-bad-{index}")
                    # The submit route answers a request refusal payload_invalid; the text carries the code and the limit.
                    self.assertEqual(result.get("reason_code"), "payload_invalid", result)
                    self.assertIn("megapixels_not_offered", result["reason_text"])
                    self.assertIn("0.1 to 16 MP", result["reason_text"])
            create.assert_not_called()
        self.assertEqual(self.client.submit_bodies, [])

    def test_every_sampler_reaches_the_graph_and_a_name_the_engine_lacks_is_refused(self) -> None:
        tools = _tools()
        handlers = tools.handlers_for(self.api)
        read = json.loads(asyncio.run(handlers["continuo_h3_controls"]({})))
        names = read["data"]["sampling_names"]
        self.assertEqual((len(names["samplers"]), len(names["schedulers"])), (64, 11))
        self.assertIn("sampling_names", next(d for n, _m, _p, d in tools.ROUTE_TOOLS if n == "continuo_h3_controls"))
        self.info["KSamplerSelect"] = {"input": {"required": {"sampler_name": [["er_sde", "euler", "dpmpp_2m"], {}]}}}
        self.info["BasicScheduler"] = {"input": {"required": {"scheduler": [["beta", "simple", "karras"], {}]}}}
        sent = json.loads(asyncio.run(handlers["continuo_video_submit"](self._body(
            _scalars(sampler_name="dpmpp_2m", scheduler="karras"), "cr-l130-sampler"))))
        self.assertTrue(sent["ok"], sent)
        graph = self.client.submit_bodies[0]["prompt"]
        self.assertEqual((graph["11"]["inputs"]["sampler_name"], graph["12"]["inputs"]["scheduler"]), ("dpmpp_2m", "karras"))
        self._finish(sent["data"]["details"]["id"])
        store = self.api._comfy_store()
        with mock.patch.object(store, "create_or_get_v4", wraps=store.create_or_get_v4) as create:
            refused = self._submit(_scalars(sampler_name="res_2s"), "cr-l130-sampler-missing")
            create.assert_not_called()
        self.assertEqual(refused.get("reason_code"), "missing_node", refused)
        self.assertIn("does not offer the sampler res_2s", refused["error"])
        self.assertEqual(len(self.client.submit_bodies), 1)


del _BASE

if __name__ == "__main__":
    unittest.main()
