"""Per-clip framing, the pure numbers (lane w46-d, issue #4): no imports outside the standard library, so the
export (timeline_export/frame_chain.py) loads it by path like speed_curve.py. Twin: src/timeline/ops/timeline-frame.js.

``frame {fit?, zoom, x, y, move?}`` is documented in ops_frame.py. ``value_at`` is the whole-permille value a split
hands on; ``progress`` is the exact share of a move on a record frame that the viewer and the export draw.
A split clip's ``move.part {at, of}`` (lane w47-p3) makes it show frames ``at ..`` of the original ``of``-frame move.

Cut part 2 (lane l130-cut2, CUT-154 / CUT-126) adds, all optional and absent in a part-1 frame (which reads exactly
as before):

- ``rotate``: hundredths of a degree about the picture's centre, clockwise, -36000..36000 (default 0);
- ``crop {left, top, right, bottom}``: pixels cut from each edge of the fitted picture at the cut's format,
  0..8192 each (the cut area shows black);
- ``opacity``: permille over black, 0..1000 (default 1000);
- ``shake {amp, freq, seed, at?}``: a camera shake of up to ``amp`` pixels (0..500) at ``freq`` hundredths of a hertz
  (1..3000), its path fixed by ``seed`` (0..2147483647); ``at`` (frames, default 0) is how far into the shake the
  clip's first frame is (a split's right part continues the shake);
- ``keys {name: [{frame, value, ease}]}``: keyframes at ANY record frame (counted from the clip's first frame; before
  it and after its last are allowed) for zoom, x, y, rotate, opacity, crop_left, crop_top, crop_right, crop_bottom
  and shake_amp, strictly rising, 1..MAX_KEYS per value. ``ease`` shapes the segment that starts at the key: linear,
  smooth (smoothstep) or hold (the key's value until the next key). Before the first key its value holds, after the
  last key the last value. A value with keys ignores its static value; zoom, x and y take keys only when the clip
  has no ``move`` (``migrate`` turns a move into the same keys, exact on every frame).

``transform_at`` is the one place of every value on a record frame (exact fractions; the shake in float pixels):
the film export (timeline_export/frame_chain.py) and the viewer's twin (src/timeline/ops/timeline-frame.js
transformAt) draw it.
"""
from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

FITS = ("fit", "fill", "stretch")  # the same three as schema.FITS (test_timeline_frame_export checks it)
ZOOM_MIN, ZOOM_MAX = 1000, 8000
SHIFT_MAX = 1000
FRAME_EASES = ("linear", "smooth")
NEUTRAL = {"zoom": 1000, "x": 0, "y": 0}
# Cut part 2 (lane l130-cut2): ranges and units of the new values, one place (the JS twin holds the same numbers).
ROTATE_MAX = 36000  # hundredths of a degree
OPACITY_MAX = 1000  # permille
CROP_MAX = 8192  # pixels
SHAKE_AMP_MAX = 500  # pixels
SHAKE_FREQ_MIN, SHAKE_FREQ_MAX = 1, 3000  # hundredths of a hertz
SEED_MAX = 2147483647
KEY_FRAME_MAX = 2 ** 40
MAX_KEYS = 500
KEY_EASES = ("linear", "smooth", "hold")
CROP_EDGES = ("left", "top", "right", "bottom")
# name -> (min, max, unit) of a keyed value
KEYABLE = {
    "zoom": (ZOOM_MIN, ZOOM_MAX, "permille of the fitted size"),
    "x": (-SHIFT_MAX, SHIFT_MAX, "permille of the frame"),
    "y": (-SHIFT_MAX, SHIFT_MAX, "permille of the frame"),
    "rotate": (-ROTATE_MAX, ROTATE_MAX, "hundredths of a degree"),
    "opacity": (0, OPACITY_MAX, "permille"),
    "crop_left": (0, CROP_MAX, "pixels"),
    "crop_top": (0, CROP_MAX, "pixels"),
    "crop_right": (0, CROP_MAX, "pixels"),
    "crop_bottom": (0, CROP_MAX, "pixels"),
    "shake_amp": (0, SHAKE_AMP_MAX, "pixels"),
}
PART2_KEYS = ("rotate", "crop", "opacity", "shake", "keys")
FRAME_KEYS = ("fit", "zoom", "x", "y", "move", *PART2_KEYS)


def check_frame(value: Any, path: str, duration: int | None = None) -> str | None:
    """Why ``value`` is not a valid clip frame (None when it is). Shared by the schema; ``duration`` (the clip's
    frames, when given) bounds ``move.part``."""
    if type(value) is not dict:
        return f"{path}: must be an object"
    keys = set(value)
    if "part" in value and "move" not in value:
        return f"{path}.part: a part belongs to a move, and this clip has no move"
    if not {"zoom", "x", "y"} <= keys or keys - set(FRAME_KEYS):
        return f"{path}: holds zoom, x, y and optionally fit, move, rotate, crop, opacity, shake and keys"
    if "fit" in value and (type(value["fit"]) is not str or value["fit"] not in FITS):
        return f"{path}.fit: must be one of " + "|".join(FITS)
    for name, part in (("", value), (".move", value.get("move"))):
        if name and "move" not in value:
            continue
        if name:
            if type(part) is not dict or set(part) - {"part"} != {"zoom", "x", "y", "ease"}:
                return f"{path}.move: holds zoom, x, y, ease and optionally part"
            if type(part["ease"]) is not str or part["ease"] not in FRAME_EASES:
                return f"{path}.move.ease: must be one of " + "|".join(FRAME_EASES)
            if "part" in part:
                why = _part(part["part"], path + ".move.part", duration)
                if why:
                    return why
        why = _values(part, path + name)
        if why:
            return why
    return check_part2(value, path)


def _ranged(value: Any, path: str, low: int, high: int, unit: str) -> str | None:
    if type(value) is not int or not low <= value <= high:
        return f"{path}: must be an integer in {low}..{high} ({unit})"
    return None


def check_part2(value: dict[str, Any], path: str) -> str | None:
    """Why the part-2 values of a frame are invalid (None when they are fine or absent)."""
    if "rotate" in value:
        why = _ranged(value["rotate"], path + ".rotate", -ROTATE_MAX, ROTATE_MAX, "hundredths of a degree")
        if why:
            return why
    if "opacity" in value:
        why = _ranged(value["opacity"], path + ".opacity", 0, OPACITY_MAX, "permille")
        if why:
            return why
    if "crop" in value:
        crop = value["crop"]
        if type(crop) is not dict or set(crop) != set(CROP_EDGES):
            return f"{path}.crop: holds left, top, right and bottom"
        for edge in CROP_EDGES:
            why = _ranged(crop[edge], f"{path}.crop.{edge}", 0, CROP_MAX, "pixels")
            if why:
                return why
    if "shake" in value:
        shake = value["shake"]
        if type(shake) is not dict or not {"amp", "freq", "seed"} <= set(shake) or set(shake) - {"amp", "freq", "seed", "at"}:
            return f"{path}.shake: holds amp, freq, seed and optionally at"
        for name, low, high, unit in (("amp", 0, SHAKE_AMP_MAX, "pixels"), ("freq", SHAKE_FREQ_MIN, SHAKE_FREQ_MAX, "hundredths of a hertz"),
                                      ("seed", 0, SEED_MAX, "a whole number"), ("at", -KEY_FRAME_MAX, KEY_FRAME_MAX, "frames")):
            if name in shake:
                why = _ranged(shake[name], f"{path}.shake.{name}", low, high, unit)
                if why:
                    return why
    if "keys" in value:
        keys = value["keys"]
        if type(keys) is not dict or not keys:
            return f"{path}.keys: holds one key list per value (" + ", ".join(KEYABLE) + ")"
        for name, track in keys.items():
            where = f"{path}.keys.{name}"
            if name not in KEYABLE:
                return f"{where}: not a keyable value (" + ", ".join(KEYABLE) + ")"
            if name in ("zoom", "x", "y") and value.get("move") is not None:
                return f"{where}: a clip with a move has no keys on zoom, x or y"
            if name == "shake_amp" and "shake" not in value:
                return f"{where}: a shake amplitude key needs the clip's shake (freq and seed)"
            if type(track) is not list or not 1 <= len(track) <= MAX_KEYS:
                return f"{where}: holds 1..{MAX_KEYS} keys"
            low, high, unit = KEYABLE[name]
            last = None
            for index, key in enumerate(track):
                at = f"{where}[{index}]"
                if type(key) is not dict or set(key) != {"frame", "value", "ease"}:
                    return f"{at}: holds frame, value and ease"
                if type(key["frame"]) is not int or not -KEY_FRAME_MAX <= key["frame"] <= KEY_FRAME_MAX:
                    return f"{at}.frame: must be a whole record frame (0 = the clip's first)"
                if last is not None and key["frame"] <= last:
                    return f"{at}.frame: keys rise strictly (frame {key['frame']} after frame {last})"
                last = key["frame"]
                why = _ranged(key["value"], at + ".value", low, high, unit)
                if why:
                    return why
                if type(key["ease"]) is not str or key["ease"] not in KEY_EASES:
                    return f"{at}.ease: must be one of " + "|".join(KEY_EASES)
    return None


def _part(part: Any, path: str, duration: int | None) -> str | None:
    if type(part) is not dict or set(part) != {"at", "of"}:
        return f"{path}: holds at and of"
    at, of = part["at"], part["of"]
    if type(at) is not int or type(of) is not int or at < 0 or of < 1:
        return f"{path}: at is a whole number from 0 and of a whole number from 1"
    if type(duration) is int and at + duration > of:
        return f"{path}: the clip's {duration} frames from frame {at} run past the move's {of} frames"
    return None


def _values(part: dict[str, Any], path: str) -> str | None:
    if type(part["zoom"]) is not int or not ZOOM_MIN <= part["zoom"] <= ZOOM_MAX:
        return f"{path}.zoom: must be an integer in {ZOOM_MIN}..{ZOOM_MAX}"
    for key in ("x", "y"):
        if type(part[key]) is not int or not -SHIFT_MAX <= part[key] <= SHIFT_MAX:
            return f"{path}.{key}: must be an integer in {-SHIFT_MAX}..{SHIFT_MAX}"
    return None


def _round_half_up(num: int, den: int) -> int:
    return (2 * num + den) // (2 * den)


def value_at(start: int, end: int, ease: str, k: int, duration: int) -> int:
    """The value on frame ``k`` (0-based) of a move from ``start`` (frame 0) to ``end`` (frame
    ``duration - 1``), rounded half up to a whole permille. linear: t = k / (D - 1);
    smooth: 3 t^2 - 2 t^3 (smoothstep)."""
    if duration <= 1 or k <= 0:
        return start
    if k >= duration - 1:
        return end
    n = duration - 1
    if ease == "smooth":
        return start + _round_half_up((end - start) * (3 * k * k * n - 2 * k * k * k), n * n * n)
    return start + _round_half_up((end - start) * k, n)


def progress(ease: str, k: int, duration: int) -> Fraction:
    """The share (0..1) of a move on record frame ``k`` of ``duration`` (frames past either end hold)."""
    if duration <= 1 or k <= 0:
        return Fraction(0)
    if k >= duration - 1:
        return Fraction(1)
    t = Fraction(k, duration - 1)
    return 3 * t * t - 2 * t * t * t if ease == "smooth" else t


# A split keeps the ORIGINAL move (lane w47-p3, #8): ``move.part {at, of}`` says this clip shows frames
# ``at .. at + duration - 1`` of a move that runs ``of`` frames; zoom/x/y and move.zoom/x/y stay the original
# start and end values. Without ``part`` a move runs over the clip itself (``at`` 0, ``of`` = its duration).

def part_span(move: dict[str, Any] | None, offset: int, whole: int) -> tuple[int, int]:
    """(frame index in the move, the move's frames) for frame ``offset`` of a ``whole``-frame clip."""
    part = (move or {}).get("part")
    return (part["at"] + offset, part["of"]) if part else (offset, whole)


def values_at(frame: dict[str, Any], k: int, duration: int) -> dict[str, int]:
    """zoom, x, y (whole permille) of a clip's frame on its record frame ``k`` (0-based) of ``duration``."""
    move = frame.get("move")
    if move is None:
        return {key: frame[key] for key in NEUTRAL}
    index, whole = part_span(move, k, duration)
    return {key: value_at(frame[key], move[key], move["ease"], index, whole) for key in NEUTRAL}


def progress_of(frame: dict[str, Any], k: int, duration: int) -> Fraction:
    """The exact share of the move on the clip's record frame ``k`` (0 without a move)."""
    move = frame.get("move")
    if move is None:
        return Fraction(0)
    index, whole = part_span(move, k, duration)
    return progress(move["ease"], index, whole)


def rebase(frame: dict[str, Any], duration: int) -> dict[str, Any]:
    """A frame with ``move.part`` as a move of its own: start and end become the values on this clip's first and
    last frame (whole permille), ``part`` is dropped. Any other frame comes back unchanged."""
    move = frame.get("move")
    if move is None or "part" not in move:
        return frame
    out = {key: value for key, value in frame.items() if key != "move"}
    out.update(values_at(frame, 0, duration))
    out["move"] = {**values_at(frame, duration - 1, duration), "ease": move["ease"]}
    return out


def part_fits(frame: Any, duration: int) -> bool:
    """False when a clip's ``move.part`` no longer holds its ``duration`` frames (an edit moved an edge past it)."""
    part = ((frame or {}).get("move") or {}).get("part")
    return part is None or (part["at"] >= 0 and part["at"] + duration <= part["of"])


# --- Cut part 2 (lane l130-cut2): keys, static values, shake, the transform on a record frame ----------------------

def _shape(ease: str, t: Fraction) -> Fraction:
    if ease == "hold":
        return Fraction(0)
    return 3 * t * t - 2 * t * t * t if ease == "smooth" else t


def key_value(track: list[dict[str, Any]], k: int | Fraction) -> Fraction:
    """The exact value of a key track on record frame ``k`` (held before the first key and after the last)."""
    if k <= track[0]["frame"]:
        return Fraction(track[0]["value"])
    for a, b in zip(track, track[1:]):
        if k < b["frame"]:
            t = Fraction(k - a["frame"], b["frame"] - a["frame"])
            return a["value"] + (b["value"] - a["value"]) * _shape(a["ease"], t)
    return Fraction(track[-1]["value"])


def _phases(seed: int) -> list[float]:
    """Six phases (radians) from the seed: a 31-bit linear congruential sequence, exact integers in both twins."""
    out, h = [], seed
    for _ in range(6):
        h = (h * 1103515245 + 12345) % 2147483648
        out.append(2 * math.pi * h / 2147483648)
    return out


SHAKE_PARTS = ((0.5, 1.0), (0.3, 2.13), (0.2, 3.71))  # (weight, frequency factor): the weights sum to 1


def shake_offset(amp: float, freq: int, seed: int, t: float) -> tuple[float, float]:
    """(dx, dy) pixels of a shake at ``t`` seconds into it: three sines per axis, never past ``amp``."""
    if not amp:
        return 0.0, 0.0
    f = freq / 100
    ph = _phases(seed)
    dx = sum(w * math.sin(2 * math.pi * f * m * t + ph[i]) for i, (w, m) in enumerate(SHAKE_PARTS))
    dy = sum(w * math.sin(2 * math.pi * f * m * t + ph[3 + i]) for i, (w, m) in enumerate(SHAKE_PARTS))
    return amp * dx, amp * dy


def statics(frame: dict[str, Any] | None) -> dict[str, int]:
    """The static part-2 values of a frame (neutral when absent)."""
    frame = frame or {}
    crop = frame.get("crop") or {}
    return {"rotate": frame.get("rotate", 0), "opacity": frame.get("opacity", OPACITY_MAX),
            **{f"crop_{edge}": crop.get(edge, 0) for edge in CROP_EDGES},
            "shake_amp": (frame.get("shake") or {}).get("amp", 0)}


def transform_at(frame: dict[str, Any] | None, k: int, duration: int, rate: Fraction | int) -> dict[str, Any]:
    """Every value of the clip on its record frame ``k`` (0 = its first): zoom, x, y (exact permille), rotate,
    opacity, crop_*, shake_amp (exact, in their units) and shake_x, shake_y (pixels, float)."""
    frame = frame or {}
    keys = frame.get("keys") or {}
    out: dict[str, Any] = {}
    move = frame.get("move")
    p = progress_of(frame, k, duration) if move is not None else Fraction(0)
    for key in ("zoom", "x", "y"):
        base = frame.get(key, NEUTRAL[key])
        out[key] = key_value(keys[key], k) if key in keys else \
            Fraction(base) + (Fraction(move[key] - base) * p if move is not None else 0)
    for key, value in statics(frame).items():
        out[key] = key_value(keys[key], k) if key in keys else Fraction(value)
    shake = frame.get("shake")
    if shake is None or not out["shake_amp"]:
        out["shake_x"], out["shake_y"] = 0.0, 0.0
    else:
        t = (k + shake.get("at", 0)) / float(Fraction(rate))
        out["shake_x"], out["shake_y"] = shake_offset(float(out["shake_amp"]), shake["freq"], shake["seed"], t)
    return out


def migrate(frame: dict[str, Any], duration: int) -> dict[str, Any]:
    """A frame whose part-1 ``move`` (with or without a split's ``part``) is the same keys on zoom, x and y, exact on
    every record frame; any other frame comes back unchanged."""
    move = frame.get("move")
    if move is None:
        return frame
    at, of = part_span(move, 0, duration)
    out = {key: value for key, value in frame.items() if key != "move"}
    keys = dict(out.get("keys") or {})
    if of <= 1:  # a one-frame move shows its start (progress 0)
        out.update({key: frame[key] for key in NEUTRAL})
    else:
        for key in NEUTRAL:
            keys[key] = [{"frame": -at, "value": frame[key], "ease": move["ease"]},
                         {"frame": of - 1 - at, "value": move[key], "ease": move["ease"]}]
        out["keys"] = keys
    return out


def shift_keys(frame: dict[str, Any], frames: int) -> dict[str, Any]:
    """The frame of a clip whose first frame moved ``frames`` record frames later in its own time: keys move
    ``frames`` earlier and the shake goes on from there (a split's right part, a trim of the in edge)."""
    if not frames or ("keys" not in frame and "shake" not in frame):
        return frame
    out = dict(frame)
    if "keys" in out:
        out["keys"] = {name: [{**key, "frame": key["frame"] - frames} for key in track] for name, track in out["keys"].items()}
    if "shake" in out:
        at = out["shake"].get("at", 0) + frames
        out["shake"] = {key: value for key, value in out["shake"].items() if key != "at"}
        if at:
            out["shake"]["at"] = at
    return out
