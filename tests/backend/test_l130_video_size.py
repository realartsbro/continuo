"""Lane l130-video item 1 (VID-005, VID-007): a free H3 size on Frames / References (and Text = Frames without keyframes).

VID-005: not two presets (0.4 / 0.98 MP) but any size, e.g. 2, 0.3 or 5 MP.
Limits are the model's real ones: the H3 conditioning nodes take width/height
32-16384 in steps of 32 (ComfyUI 0.45.0 /object_info MiniMaxH3ImageToVideo, MiniMaxH3ReferenceToVideo) and the
artist's RC2 size node (ResolutionSelector, comfy_extras/nodes_resolution.py:80-86) takes 0.1-16 MP. A free value
gets the canvas of that node (1 MP = 1024*1024 px, each side rounded to 32), so the artist's own values give the
width/height his graph sends. The four size-tier numbers 0.4 / 0.5 (Draft) and 0.98 / 1.0 (Native) keep the official
canvas (saved shots unchanged). A value outside the limits is refused with ``megapixels_not_offered`` and the refusal
names the limit.
"""

from __future__ import annotations

import importlib
import importlib.util
import math
import sys
import unittest

from tests.backend.helpers import repository_root

_PACKAGE = "l130_video_size_generation"
GEN = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
FRAMES, REFS = "minimax-h3-frames-v1", "minimax-h3-references-v1"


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


def resolution_selector(w_ratio: int, h_ratio: int, megapixels: float, multiple: int = 32) -> tuple[int, int]:
    """Verbatim copy of ComfyUI 0.45.0 ResolutionSelector.execute (comfy_extras/nodes_resolution.py:80-86)."""
    total_pixels = megapixels * 1024 * 1024
    scale = math.sqrt(total_pixels / (w_ratio * h_ratio))
    return round(w_ratio * scale / multiple) * multiple, round(h_ratio * scale / multiple) * multiple


class FreeSizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _load_package()
        cls.mp = importlib.import_module(f"{_PACKAGE}.h3_megapixels")
        cls.h3c = importlib.import_module(f"{_PACKAGE}.h3_conditioning")
        cls.ri = importlib.import_module(f"{_PACKAGE}.request_identity")
        cls.registry = importlib.import_module(f"{_PACKAGE}.registry")

    def test_the_artists_values_render_on_frames_and_references(self) -> None:
        for target in (FRAMES, REFS):
            for value in (0.3, 2.0, 5.0, 0.25, 1.5, 0.1, 16.0):
                with self.subTest(target=target, mp=value):
                    self.assertEqual(self.mp.check(target, value), value)
                    plan = self.h3c.validate_args(target, _args(megapixels=value))
                    self.assertEqual((plan["width"], plan["height"]), resolution_selector(16, 9, value))
                    self.assertEqual(plan["megapixels"], value)

    def test_the_rc2_size_gives_the_rc2_canvas(self) -> None:
        # H3 workbench graph RC2 node 881 "H3 PARAMETERS": ["2:3 (Portrait Photo)", 0.9999999999999999, 32, ...].
        plan = self.h3c.validate_args(FRAMES, _args(aspect_ratio="2:3 (Portrait Photo)", megapixels=0.9999999999999999))
        self.assertEqual((plan["width"], plan["height"]), resolution_selector(2, 3, 0.9999999999999999))
        self.assertEqual((plan["width"], plan["height"]), (832, 1248))

    def test_presets_keep_their_canvas(self) -> None:
        self.assertEqual(self.h3c.canvas("16:9 (Widescreen)", 0.98), (1344, 768))
        self.assertEqual(self.h3c.canvas("16:9 (Widescreen)", 1.0), (1344, 768))
        self.assertEqual(self.h3c.canvas("16:9 (Widescreen)", 0.5), self.h3c.canvas("16:9 (Widescreen)", 0.4))
        self.assertEqual(self.h3c.canvas("1:1 (Square)", 1.0), (768, 768))

    def test_outside_the_limits_is_refused_and_the_refusal_names_the_limit(self) -> None:
        for value in (0.05, 0.0, 16.5, 100.0, True, "1.0", float("nan")):
            with self.subTest(mp=value):
                with self.assertRaises(ValueError) as caught:
                    self.h3c.validate_args(FRAMES, _args(megapixels=value))
                self.assertEqual(getattr(caught.exception, "reason_code", None), "megapixels_not_offered")
                self.assertIn("0.1", str(caught.exception))
                self.assertIn("16", str(caught.exception))
                with self.assertRaises(ValueError):
                    self.mp.check(FRAMES, value)

    def test_the_artists_aspect_2_3_and_3_2_are_offered(self) -> None:
        self.assertEqual(self.h3c.canvas("2:3 (Portrait Photo)", 0.98), (768, 1152))
        self.assertEqual(self.h3c.canvas("3:2 (Photo)", 0.98), (1152, 768))
        plan = self.h3c.validate_args(FRAMES, _args(aspect_ratio="2:3 (Portrait Photo)", megapixels=1.0))
        self.assertEqual((plan["width"], plan["height"]), (768, 1152))

    def test_the_durable_identity_takes_a_free_size(self) -> None:
        self.assertEqual(self.ri._megapixels(FRAMES, 2.0), 2.0)
        with self.assertRaises(ValueError) as caught:
            self.ri._megapixels(FRAMES, 17.0)
        self.assertIn("megapixels_not_offered", str(caught.exception))

    def test_the_catalog_control_names_the_range(self) -> None:
        catalog = self.registry.catalog()
        controls = {t["id"]: {c["id"]: c for c in t.get("controls", [])} for p in catalog["providers"] for t in p["targets"]}
        for target in (FRAMES, REFS):
            with self.subTest(target=target):
                control = controls[target]["megapixels"]
                self.assertEqual((control["min"], control["max"]), (0.1, 16.0))
                self.assertIn("2:3 (Portrait Photo)", controls[target]["aspect_ratio"]["options"])
        # The byte-stable v1 text target keeps its one size.
        self.assertNotIn("min", controls["minimax-h3-t2v"]["megapixels"])


if __name__ == "__main__":
    unittest.main()
