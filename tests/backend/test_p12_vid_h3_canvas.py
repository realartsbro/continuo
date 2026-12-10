"""Lane p12-vid item 3 (VID-005): H3 sizes per the official reference.

Reference: the official MiniMax H3 node ``ComfyUI/comfy_extras/nodes_minimax_h3.py:32-34,54-67`` (``adapt_canvas``:
768 short edge, 768*1344 area cap, per-axis round to 32 -> native 1344x768 at 16:9) and the official docs
[PL docs.comfy.org minimax-h3]: Draft ~0.4 MP, Native 0.98 MP, sizes in steps of 32. The formula is copied here
verbatim (file:line above) so the test never imports ComfyUI. Maintainer review: saved values 0.5 / 1.0 are read as
Draft / Native (a mapping, never a refusal); only values that are neither are refused, with a named reason.
"""

from __future__ import annotations

import importlib.util
import math
import sys
import unittest

from tests.backend.helpers import repository_root

GEN = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"


def _load():
    spec = importlib.util.spec_from_file_location("p12_vid_h3c", GEN / "h3_conditioning.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["p12_vid_h3c"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop("p12_vid_h3c", None)
    return module


# Verbatim copy of the official node (nodes_minimax_h3.py:31-33 constants, :54-65 adapt_canvas).
CANVAS_MULTIPLE = 32
BASE_SHORT_EDGE = 768
MAX_PIXELS = 768 * 1344


def adapt_canvas(width, height):
    """768-short-edge canvas with 768*1344 area cap, per-axis round to 32."""
    ratio = width / height
    if ratio >= 1.0:
        nom_w, nom_h = BASE_SHORT_EDGE * ratio, BASE_SHORT_EDGE
    else:
        nom_w, nom_h = BASE_SHORT_EDGE, BASE_SHORT_EDGE / ratio
    if nom_w * nom_h > MAX_PIXELS:
        s = math.sqrt(MAX_PIXELS / (nom_w * nom_h))
        nom_w, nom_h = nom_w * s, nom_h * s
    return (max(CANVAS_MULTIPLE, round(nom_w / CANVAS_MULTIPLE) * CANVAS_MULTIPLE),
            max(CANVAS_MULTIPLE, round(nom_h / CANVAS_MULTIPLE) * CANVAS_MULTIPLE))


def _args(**overrides):
    args = {"prompt": "[Shot 1] A red kite rises over a beach at dusk.", "duration_seconds": 5, "seed": 7,
            "aspect_ratio": "16:9 (Widescreen)", "megapixels": 0.98, "steps": 12, "sampler_name": "er_sde", "scheduler": "beta"}
    args.update(overrides)
    return args


class H3OfficialCanvasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.h3c = _load()

    def test_native_is_the_official_adapt_canvas_for_every_aspect(self) -> None:
        for aspect, (w, h) in self.h3c.ASPECT_RATIOS.items():
            with self.subTest(aspect=aspect):
                self.assertEqual(self.h3c.canvas(aspect, 0.98), adapt_canvas(w, h))
        self.assertEqual(self.h3c.canvas("16:9 (Widescreen)", 0.98), (1344, 768))

    def test_draft_is_about_0_4_mp_on_the_32_grid(self) -> None:
        for aspect in self.h3c.ASPECT_RATIOS:
            with self.subTest(aspect=aspect):
                w, h = self.h3c.canvas(aspect, 0.4)
                self.assertEqual((w % 32, h % 32), (0, 0))
                # The official rule gives 0.98 MP only at 16:9 (1:1 native = 768x768); the docs' Draft 0.4 MP is the
                # same rule scaled by 0.4/0.98 in area, so per aspect Draft/Native area = 0.4/0.98 within 32-px rounding.
                nw, nh = self.h3c.canvas(aspect, 0.98)
                self.assertLess(abs((w * h) / (nw * nh) - 0.4 / 0.98), 0.05, (aspect, w, h, nw, nh))
                self.assertLess(abs(w / h - nw / nh), 0.1)
        w, h = self.h3c.canvas("16:9 (Widescreen)", 0.4)
        self.assertEqual((w, h), (864, 480))
        self.assertLess(abs(w * h / 1e6 - 0.4), 0.02)

    def test_saved_legacy_values_read_as_draft_and_native(self) -> None:
        for aspect in self.h3c.ASPECT_RATIOS:
            with self.subTest(aspect=aspect):
                self.assertEqual(self.h3c.canvas(aspect, 1.0), self.h3c.canvas(aspect, 0.98))
                self.assertEqual(self.h3c.canvas(aspect, 0.5), self.h3c.canvas(aspect, 0.4))

    def test_a_stored_1_0_step_renders_at_the_native_size(self) -> None:
        # A shot / chain step / recipe saved before this wave carries megapixels 1.0 (use-shot-chain.js STEP_ARGS).
        plan = self.h3c.validate_args("minimax-h3-frames-v1", _args(megapixels=1.0))
        self.assertEqual((plan["width"], plan["height"]), (1344, 768))
        plan = self.h3c.validate_args("minimax-h3-frames-v1", _args(megapixels=0.5, aspect_ratio="9:16 (Portrait Widescreen)"))
        self.assertEqual((plan["width"], plan["height"]), self.h3c.canvas("9:16 (Portrait Widescreen)", 0.4))

    def test_official_values_validate(self) -> None:
        for mp in (0.4, 0.98):
            plan = self.h3c.validate_args("minimax-h3-frames-v1", _args(megapixels=mp))
            self.assertEqual((plan["width"], plan["height"]), self.h3c.canvas("16:9 (Widescreen)", mp))

    def test_off_catalog_megapixels_are_refused_with_a_named_reason(self) -> None:
        # Lane l130-video item 1 (VID-005, any size, not two presets): 0.25 / 1.5 / 2.0
        # are sizes now (free range 0.1-16 MP, tests/backend/test_l130_video_size.py); outside it stays refused.
        for bad in (0.05, 16.5, 100.0, 0.0, True, "1.0"):
            with self.subTest(megapixels=bad):
                with self.assertRaises(self.h3c.H3ConditioningError) as caught:
                    self.h3c.validate_args("minimax-h3-frames-v1", _args(megapixels=bad))
                self.assertEqual(caught.exception.reason_code, "megapixels_not_offered")
                self.assertIn("megapixels_not_offered", str(caught.exception))
        with self.assertRaises(self.h3c.H3ConditioningError) as caught:
            self.h3c.canvas("16:9 (Widescreen)", 0.05)
        self.assertEqual(caught.exception.reason_code, "megapixels_not_offered")


if __name__ == "__main__":
    unittest.main()
