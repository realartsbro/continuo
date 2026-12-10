"""What a video target renders for a wanted length: the take a shot of N seconds becomes on that target.

The page and Hermes ask this instead of carrying one model's numbers, so a new video model needs a target
description (its length setting, its frame rule, its canvas) and no page change. ``answer`` picks the shortest
length the target can render that is not shorter than the wanted one, on the target's own frame grid, and says in
words when the target cannot hold the wanted length (shorter than its shortest take, longer than its longest).

The rules of a target are a ``TargetRules``: the offered settings of its length control, the frame count each
setting renders (the target's own function, never a copy here), the frame rate and the canvas function. A target that
also takes a frame count on its grid (``lengths``: every grid length and the exact args that render it) answers on that
grid, so a take is the shortest grid length that holds the shot, not the next whole second. Standalone module (no
package-relative imports): the route unit and the page check stand-in pass the target modules in.
"""
from __future__ import annotations

import math
from functools import reduce
from typing import Any, Callable, Mapping, Sequence

SCHEMA = "studio.take-length/1"
_EPS = 1e-6


class TakeRulesUnknown(ValueError):
    """The target's length rules cannot be read; the message says why in words."""


class TargetRules:
    """One target's length rules. ``settings`` are the values its length control takes (seconds), ascending."""

    def __init__(self, *, fps: float, settings: Sequence[float], whole_seconds: bool,
                 frames_for: Callable[[float], int], canvas: Callable[[Any, Any], tuple[int, int]] | None = None,
                 canvas_note: str | None = None, lengths: Sequence[tuple[int, Mapping[str, Any]]] | None = None) -> None:
        if not settings:
            raise TakeRulesUnknown("its length control offers no length")
        if not (isinstance(fps, (int, float)) and fps > 0):
            raise TakeRulesUnknown("its frame rate is not known")
        self.fps = fps
        self.settings = tuple(sorted(settings))
        self.whole_seconds = whole_seconds
        self.frames_for = frames_for
        self.canvas = canvas
        self.canvas_note = canvas_note
        # (frames, the args that render exactly those frames), ascending; None = only the length control's settings
        self.lengths = tuple(sorted(lengths, key=lambda row: row[0])) if lengths else None


def settings_of(duration: Mapping[str, Any]) -> tuple[list[float], bool]:
    """The offered settings of a length description {min, max, step?, request_type?} and whether they are whole seconds."""
    try:
        low, high = float(duration["min"]), float(duration["max"])
    except (KeyError, TypeError, ValueError):
        raise TakeRulesUnknown("its length range is not stated") from None
    step = float(duration.get("step") or 1)
    # A catalog control of kind integer, or a manifest that requests integer_seconds, only takes whole seconds.
    whole = duration.get("kind") == "integer" or duration.get("request_type") == "integer_seconds"
    if whole:
        step = max(1.0, round(step))
    if step <= 0 or high < low:
        raise TakeRulesUnknown("its length range is not stated")
    count = int(math.floor((high - low) / step + _EPS)) + 1
    values = [round(low + i * step, 6) for i in range(count)]
    return ([int(v) for v in values] if whole else values), whole


def manifest_frames(rule: Mapping[str, Any], fps: float, named: Mapping[str, Callable[..., int]]) -> Callable[[float], int]:
    """The frame count of a manifest's named rule, through the function the backend renders with."""
    name = rule.get("rule") if isinstance(rule, Mapping) else None
    if name not in named:
        raise TakeRulesUnknown(f"its frame rule {name!r} is not one Continuo knows" if name else "its frame rule is not stated")
    return lambda seconds: int(named[name](seconds, fps, rule))


def h3_rules(module: Any, target: Mapping[str, Any], duration: Mapping[str, Any]) -> TargetRules:
    """The local H3 conditioning targets (Frames, References): the module's own effective_frames, canvas and frame grid
    (``frame_lengths`` with the whole second each goes with). Every grid length is sent as ``frames`` next to its whole
    second, so the take's length is explicit in the request, its recipe and on the page (a request without ``frames``
    still renders the whole second's own take, as it always did)."""
    settings, whole = settings_of(_length_control(target) or duration)
    fps = float((target.get("output") or {}).get("fps") or duration.get("fps") or 0)
    lengths = None
    if callable(getattr(module, "frame_lengths", None)) and callable(getattr(module, "duration_for_frames", None)):
        lengths = [(int(frames), {"duration_seconds": int(module.duration_for_frames(frames, int(fps))), "frames": int(frames)})
                   for frames in module.frame_lengths(int(fps))]
    return TargetRules(fps=fps, settings=settings, whole_seconds=whole,
                       frames_for=lambda s: int(module.effective_frames(s, int(fps))),
                       canvas=lambda aspect, mp: tuple(module.canvas(aspect, float(mp))), lengths=lengths)


def manifest_canvas(manifest: Mapping[str, Any] | None) -> Callable[[Any, Any], tuple[int, int]] | None:
    """A canvas a workflow manifest states by rule (``short_edge_multiple``), else None (the engine decides it)."""
    rule = ((manifest or {}).get("capabilities") or {}).get("canvas")
    if not isinstance(rule, Mapping) or rule.get("rule") != "short_edge_multiple":
        return None
    short, multiple = int(rule["short_edge"]), int(rule["multiple"])

    def canvas(aspect: Any, _megapixels: Any) -> tuple[int, int]:
        ratio = _ratio(aspect)
        if ratio is None:
            raise ValueError("no aspect")
        long_edge = max(multiple, round(short * max(ratio, 1 / ratio) / multiple) * multiple)
        return (long_edge, short) if ratio >= 1 else (short, long_edge)

    return canvas


def rules_for(target: Mapping[str, Any], *, manifest: Mapping[str, Any] | None, h3c: Any = None, h3x: Any = None,
              named: Mapping[str, Callable[..., int]] | None = None) -> TargetRules:
    """The length rules of one catalog target: from the module that renders it (H3 conditioning ``h3c``, H3
    continuation ``h3x``) where there is one, else from its workflow manifest's named frame rule (``named``)."""
    target_id = target.get("id")
    control = _length_control(target)
    if control is None:
        raise TakeRulesUnknown("it has no length setting")
    duration = ((manifest or {}).get("capabilities") or {}).get("duration")
    if h3c is not None and target_id in h3c.TARGET_IDS:
        return h3_rules(h3c, target, duration if isinstance(duration, Mapping) else {})
    settings, whole = settings_of(control)
    fps = float((target.get("output") or {}).get("fps") or (duration or {}).get("fps") or 0)
    if h3x is not None and target_id in h3x.TARGET_IDS:
        role = h3x.ROLES[target_id]
        return TargetRules(fps=fps, settings=settings, whole_seconds=whole,
                           frames_for=lambda s: int(h3x.new_frames(role, h3x.raw_frames(role, int(s)))),
                           canvas_note="A continuation keeps the canvas of the take it continues.")
    if not isinstance(duration, Mapping):
        raise TakeRulesUnknown("its workflow states no frame rule")
    frames_for = manifest_frames(duration.get("effective_frames") or {}, fps, named or {})
    canvas = manifest_canvas(manifest)
    return TargetRules(fps=fps, settings=settings, whole_seconds=whole, frames_for=frames_for, canvas=canvas,
                       canvas_note=None if canvas else "The engine sets the canvas from the aspect and size when it renders.")


def catalog_target(catalog: Mapping[str, Any], target_id: Any) -> Mapping[str, Any] | None:
    return next((t for provider in catalog.get("providers") or () for t in provider.get("targets") or ()
                 if t.get("id") == target_id), None)


def read(catalog: Mapping[str, Any], body: Mapping[str, Any], *, manifest_of: Callable[[str], Mapping[str, Any] | None],
         h3c: Any = None, h3x: Any = None, named: Mapping[str, Callable[..., int]] | None = None) -> dict[str, Any]:
    """The whole read: find the target, build its rules, answer for the wanted length and aspect."""
    target_id = body.get("target_id")
    target = catalog_target(catalog, target_id)
    if target is None:
        return unknown(target_id, None, "no video model of that name is offered", "take_target_unknown")
    try:
        rules = rules_for(target, manifest=manifest_of(str(target_id)), h3c=h3c, h3x=h3x, named=named)
    except TakeRulesUnknown as exc:
        return unknown(target_id, target.get("label"), str(exc))
    return answer(rules, target, body.get("seconds"), aspect=body.get("aspect"), megapixels=body.get("megapixels"))


def _length_control(target: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((c for c in target.get("controls") or () if isinstance(c, Mapping) and c.get("id") == "duration_seconds"), None)


def _control(target: Mapping[str, Any], control_id: str) -> Mapping[str, Any] | None:
    return next((c for c in target.get("controls") or () if isinstance(c, Mapping) and c.get("id") == control_id), None)


def has_length(target: Mapping[str, Any]) -> bool:
    return _length_control(target) is not None


def _ratio(text: Any) -> float | None:
    head = str(text or "").strip().split(" ", 1)[0]
    parts = head.split(":")
    if len(parts) != 2:
        return None
    try:
        w, h = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    return w / h if w > 0 and h > 0 else None


def _aspect_option(target: Mapping[str, Any], aspect: Any) -> str | None:
    """The target's aspect option nearest the wanted aspect ('w:h' or an option label); its default without one."""
    control = _control(target, "aspect_ratio")
    if control is None:
        return None
    options = [o for o in control.get("options") or () if _ratio(o) is not None]
    if not options:
        return None
    if isinstance(aspect, str) and aspect in options:
        return aspect
    wanted = _ratio(aspect)
    if wanted is None:
        default = control.get("default")
        return default if default in options else options[0]
    return min(options, key=lambda o: abs(_ratio(o) - wanted))


def _megapixels(target: Mapping[str, Any], megapixels: Any) -> Any:
    control = _control(target, "megapixels")
    if control is None:
        return None
    options = list(control.get("options") or ())
    if type(megapixels) in (int, float) and megapixels in options:
        return megapixels
    # Lane l130-video (VID-005): a target with a free size range (control min/max) takes any size inside it.
    low, high = control.get("min"), control.get("max")
    if (type(megapixels) in (int, float) and type(low) in (int, float) and type(high) in (int, float)
            and math.isfinite(megapixels) and low <= megapixels <= high):
        return megapixels
    return control.get("default", options[0] if options else None)


def seconds_text(value: float) -> str:
    """6.583 -> '6.58', 8.0 -> '8', 5.2 -> '5.2' (two decimals at most)."""
    return f"{round(value, 2):.2f}".rstrip("0").rstrip(".")


def answer(rules: TargetRules, target: Mapping[str, Any], seconds: Any, *, aspect: Any = None, megapixels: Any = None) -> dict[str, Any]:
    """The take of a wanted length on this target (see the module docstring); never raises for a wrong number."""
    label = str(target.get("label") or target.get("id") or "This model")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        return {"schema": SCHEMA, "target_id": target.get("id"), "known": True, "reason_code": "take_length_invalid",
                "message": "seconds must be a length in seconds above 0, for example 6.4."}
    if rules.lengths:
        return _grid_answer(rules, target, label, seconds, aspect=aspect, megapixels=megapixels)
    fps = rules.fps
    rows = [(s, rules.frames_for(s)) for s in rules.settings]
    need = seconds * fps - _EPS
    fitting = [row for row in rows if row[1] >= need]
    setting, frames = fitting[0] if fitting else rows[-1]
    shortest, longest = rows[0], rows[-1]
    take_seconds = frames / fps
    option, mp, width, height = _canvas_of(rules, target, aspect, megapixels)
    unit = "whole seconds" if rules.whole_seconds else "seconds"
    limit = (f"{label} sets its length in {unit} from {seconds_text(shortest[0])} to {seconds_text(longest[0])} s and renders "
             f"{shortest[1]} to {longest[1]} frames at {seconds_text(fps)} fps")
    limit += ", so a take is one of those lengths, not the shot's own." if rules.whole_seconds else "."
    shot, take = seconds_text(seconds), seconds_text(take_seconds)
    set_as = f"set as {seconds_text(setting)} s" if rules.whole_seconds else f"{seconds_text(setting)} s"
    if not fitting:
        note = (f"The shot is {shot} s; the longest take {label} renders is {take} s ({frames} frames, {set_as}), "
                f"so the take ends {seconds_text(seconds - take_seconds)} s before the shot does.")
    elif abs(frames - seconds * fps) < 0.5:
        note = ""
    elif setting == shortest[0] and seconds < shortest[0] - _EPS:
        note = f"The shot is {shot} s; the shortest take {label} renders is {take} s ({frames} frames, {set_as})."
    else:
        note = (f"The shot is {shot} s; the take is {take} s ({frames} frames, {set_as}), the shortest length {label} "
                f"renders that holds the whole shot.")
    out = {
        "schema": SCHEMA, "target_id": target.get("id"), "label": label, "known": True,
        "wanted_seconds": seconds, "duration_seconds": setting, "frames": frames, "fps": fps,
        "seconds": round(take_seconds, 3), "holds_shot": bool(fitting),
        "aspect_ratio": option, "megapixels": mp, "width": width, "height": height,
        "length_unit": "whole_seconds" if rules.whole_seconds else "seconds",
        "args": {"duration_seconds": setting},
        "limit": limit, "note": note,
    }
    if rules.canvas is None:
        out["canvas_note"] = rules.canvas_note or f"The canvas of {label} is not known before the render."
    return out


def _canvas_of(rules: TargetRules, target: Mapping[str, Any], aspect: Any, megapixels: Any) -> tuple[Any, Any, Any, Any]:
    option = _aspect_option(target, aspect)
    mp = _megapixels(target, megapixels)
    width = height = None
    if rules.canvas is not None:
        try:
            width, height = (int(v) for v in rules.canvas(option, mp))
        except (TypeError, ValueError):
            width = height = None
    return option, mp, width, height


def _grid_answer(rules: TargetRules, target: Mapping[str, Any], label: str, seconds: float, *, aspect: Any,
                 megapixels: Any) -> dict[str, Any]:
    """The take on a target that renders any length on its frame grid: the shortest grid length that holds the shot,
    with the exact args that render it (``args``: the whole second and ``frames``)."""
    fps = rules.fps
    rows = list(rules.lengths or ())
    need = seconds * fps - _EPS
    fitting = [row for row in rows if row[0] >= need]
    frames, args = fitting[0] if fitting else rows[-1]
    (low, _), (high, _) = rows[0], rows[-1]
    step = reduce(math.gcd, (b[0] - a[0] for a, b in zip(rows, rows[1:])), 0) or 1
    take_seconds = frames / fps
    option, mp, width, height = _canvas_of(rules, target, aspect, megapixels)
    shot, take = seconds_text(seconds), seconds_text(take_seconds)
    first = ", ".join(str(row[0]) for row in rows[:3])
    limit = (f"{label} renders a take of {low} to {high} frames at {seconds_text(fps)} fps, on its grid of every {step} "
             f"frames ({first} … {high}); a take is one of those lengths. Its length setting is a whole second; the "
             f"take's frames are sent next to it (args).")
    if not fitting:
        note = (f"The shot is {shot} s; the longest take {label} renders is {take} s ({frames} frames), so the take ends "
                f"{seconds_text(seconds - take_seconds)} s before the shot does.")
    elif abs(frames - seconds * fps) < 0.5:
        note = ""
    elif frames == low and seconds * fps < low - _EPS:
        note = f"The shot is {shot} s; the shortest take {label} renders is {take} s ({frames} frames)."
    else:
        note = (f"The shot is {shot} s; the take is {take} s ({frames} frames), the shortest length {label} renders that "
                f"holds the whole shot.")
    out = {
        "schema": SCHEMA, "target_id": target.get("id"), "label": label, "known": True,
        "wanted_seconds": seconds, "duration_seconds": args["duration_seconds"], "frames": frames, "fps": fps,
        "seconds": round(take_seconds, 3), "holds_shot": bool(fitting),
        "aspect_ratio": option, "megapixels": mp, "width": width, "height": height,
        "length_unit": "frames", "args": dict(args), "limit": limit, "note": note,
    }
    if rules.canvas is None:
        out["canvas_note"] = rules.canvas_note or f"The canvas of {label} is not known before the render."
    return out


def unknown(target_id: Any, label: Any, why: str, reason_code: str = "take_rules_unknown") -> dict[str, Any]:
    """A target whose length rules cannot be read, in words."""
    name = label or target_id or "This target"
    return {"schema": SCHEMA, "target_id": target_id, "known": False, "reason_code": reason_code,
            "message": f"The length of a take on {name} cannot be worked out: {why}."}