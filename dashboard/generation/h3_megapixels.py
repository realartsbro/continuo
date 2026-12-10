"""One megapixel list per local H3 target (lane p13-vid, VID-005).

Reference: the official MiniMax H3 sizes Draft ~0.4 MP and Native 0.98 MP (1344x768 at 16:9)
[PL docs.comfy.org minimax-h3; ComfyUI comfy_extras/nodes_minimax_h3.py:32-34,54-67]. Owner VID-005: only
catalog values. The catalog (registry), the workflow manifest enum, the durable request identity, the ComfyUI
compilers and the H3 conditioning canvas all read THIS table; a value outside it is refused everywhere with the
reason code ``megapixels_not_offered``.

The stored values stay 0.5 / 1.0 (saved shots, chains and recipes carry them; the UI names them Draft / Native,
``src/shoot/parts/size-tier-label.js``). The conditioning targets compute their canvas from the size tier and
also accept the official numbers 0.4 / 0.98 as the same two tiers. ``minimax-h3-t2v`` is the byte-stable pinned
v1 graph (its manifest declares 1.0 only).

Lane l130-video item 1 (VID-005, VID-007): Frames and References (and Text = Frames without a
keyframe) take any size the model renders, not only the two tiers: ``FREE_RANGE`` 0.1-16 MP is the limit of ComfyUI's size node
(ResolutionSelector, comfy_extras/nodes_resolution.py:41-66, the node the artist's RC2 graph sizes with) and every
side stays inside the H3 nodes' 32-16384 px (MiniMaxH3ImageToVideo / ReferenceToVideo, /object_info 0.45.0). The
options stay the menu's presets; ``check`` accepts the free range on these targets and its refusal names the limit.
``minimax-h3-t2v`` (byte-stable v1) keeps its one size.

This module has no imports from the package so every loader (package import or a by-path load of a single
module) can read it: consumers load it by path next to themselves (``_load_h3_megapixels``).
"""

from __future__ import annotations

import math
from typing import Any

CODE = "megapixels_not_offered"
DRAFT = 0.5
NATIVE = 1.0
# Official H3 numbers read as the same two tiers by the conditioning targets (canvas from the tier).
OFFICIAL_ALIASES = {0.4: DRAFT, 0.98: NATIVE}

# ResolutionSelector's own limits (min 0.1, max 16.0, step 0.01) and its pixel unit (1 MP = 1024 * 1024 px).
FREE_RANGE = (0.1, 16.0)
FREE_STEP = 0.01
PIXELS_PER_MP = 1024 * 1024

H3_MEGAPIXELS: dict[str, dict[str, Any]] = {
    "minimax-h3-t2v": {"options": (NATIVE,), "default": NATIVE, "aliases": False, "free": False},
    # The legacy Text sampling graph keeps its pinned two sizes (tests pin them); Text with every new value is the
    # Frames target without a keyframe (h3_conditioning accepts none).
    "minimax-h3-t2v-sampling-v2": {"options": (DRAFT, NATIVE), "default": NATIVE, "aliases": False, "free": False},
    "minimax-h3-frames-v1": {"options": (DRAFT, NATIVE), "default": DRAFT, "aliases": True, "free": True},
    "minimax-h3-references-v1": {"options": (DRAFT, NATIVE), "default": DRAFT, "aliases": True, "free": True},
}


class MegapixelsNotOffered(ValueError):
    """A megapixel value that the target does not render (outside its free range or its list)."""

    reason_code = CODE
    code = CODE

    def __init__(self, target_id: str, value: Any) -> None:
        if target_id in H3_MEGAPIXELS and H3_MEGAPIXELS[target_id]["free"]:
            low, high = FREE_RANGE
            super().__init__(f"{CODE}: megapixels {value!r} is outside the {low:g} to {high:g} MP {target_id} renders "
                             f"(the size node's limit; each side a multiple of 32)")
            return
        offered = " / ".join(f"{v:g}" for v in accepted(target_id)) if target_id in H3_MEGAPIXELS else "none"
        super().__init__(f"{CODE}: megapixels {value!r} is not offered by {target_id} (offered: {offered})")


def options(target_id: str) -> tuple[float, ...]:
    """The catalog options of ``target_id`` (the list the menu shows)."""
    return tuple(H3_MEGAPIXELS[target_id]["options"])


def default(target_id: str) -> float:
    return float(H3_MEGAPIXELS[target_id]["default"])


def accepted(target_id: str) -> tuple[float, ...]:
    """Every value a request may carry: the options, plus the official aliases where the canvas reads the tier."""
    entry = H3_MEGAPIXELS[target_id]
    return tuple(entry["options"]) + (tuple(OFFICIAL_ALIASES) if entry["aliases"] else ())


def is_free(target_id: str) -> bool:
    """Whether ``target_id`` takes any size inside FREE_RANGE (not only its presets)."""
    return bool(target_id in H3_MEGAPIXELS and H3_MEGAPIXELS[target_id]["free"])


def in_free_range(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and FREE_RANGE[0] <= float(value) <= FREE_RANGE[1]


def control(target_id: str) -> dict[str, Any]:
    """The registry control for the megapixels field of ``target_id`` (presets; a free target adds its range)."""
    out: dict[str, Any] = {"id": "megapixels", "kind": "select", "options": list(options(target_id)), "default": default(target_id)}
    if is_free(target_id):
        out.update({"min": FREE_RANGE[0], "max": FREE_RANGE[1], "step": FREE_STEP})
    return out


def check(target_id: str, value: Any) -> float:
    """Return ``value`` as float when ``target_id`` renders it, else raise :class:`MegapixelsNotOffered`."""
    if target_id in H3_MEGAPIXELS and type(value) in (int, float) and float(value) in accepted(target_id):
        return float(value)
    if is_free(target_id) and in_free_range(value):
        return float(value)
    raise MegapixelsNotOffered(target_id, value)


def selector_canvas(w_ratio: int, h_ratio: int, megapixels: float, multiple: int = 32) -> tuple[int, int]:
    """ResolutionSelector.execute (ComfyUI 0.45.0 comfy_extras/nodes_resolution.py:80-86), sides at least ``multiple``."""
    scale = math.sqrt(megapixels * PIXELS_PER_MP / (w_ratio * h_ratio))
    return (max(multiple, round(w_ratio * scale / multiple) * multiple),
            max(multiple, round(h_ratio * scale / multiple) * multiple))


def any_tier(value: Any) -> str:
    """The size tier of ``value`` for the conditioning canvas ("draft" / "native"), else refuse with the code."""
    if type(value) in (int, float):
        number = OFFICIAL_ALIASES.get(float(value), float(value))
        if number == DRAFT:
            return "draft"
        if number == NATIVE:
            return "native"
    raise MegapixelsNotOffered("minimax-h3-frames-v1", value)
