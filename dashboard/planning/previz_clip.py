"""The previz camera clip (lane w20-plan2 item B6, contract 5): a shot's camera move as a Video reference clip.

The page renders the active shot camera's NORMAL pass with the one pure ``evaluate(scene, shot, t)`` the live view uses
(src/planning/previz-eval.js), sampling t = i / (frames - 1) end-inclusive, at an EXPLICIT request: width, height,
rational fps (num/den) and frame count (the take target's canvas and frame grid, never the shot's decimal duration).
This module checks every frame is a PNG of exactly width x height, encodes them as H.264 mp4 (yuv420p, near-lossless,
the given rational rate) and verifies the written clip with ffprobe (size, frame count). H3 takes only .mp4 reference
clips, so that is the one file written; a lossless master would be a second copy nobody can submit. Next to it a
sidecar JSON carries the request, the pass, the source revisions, the resolved figure/element ids, the normal
convention and the prompt lines for ``<Video 1>``. Kind ``camera_reference``: the clip reaches H3 as
``reference_videos[0]`` (measured to follow the camera better than the Fun ControlNet ``control_video``), never as a
keyframe and never as a ``control_video``.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

# One minimal environment for every child process (lane w39-env): dashboard/engine_process, loaded by path.
import importlib.util as _child_env_import
_child_env_spec = _child_env_import.spec_from_file_location(
    "film_suite_engine_process", Path(__file__).resolve().parents[1] / "engine_process" / "__init__.py")
_child_env_module = _child_env_import.module_from_spec(_child_env_spec)
_child_env_spec.loader.exec_module(_child_env_module)
child_env = _child_env_module.child_env
# The clip under its name may be open in a player while it is replaced: the one Windows file-sharing retry rule
# (studio_core/win_io.py, stdlib, by path).
import importlib.util as _win_io_import
_win_io_spec = _win_io_import.spec_from_file_location("film_suite_previz_clip_win_io", Path(__file__).resolve().parents[1] / "studio_core" / "win_io.py")
_win_io = _win_io_import.module_from_spec(_win_io_spec)
_win_io_spec.loader.exec_module(_win_io)

KIND = "camera_reference"
PASS = "normal"
# The two prompt lines a clip of this pass needs: the <Video 1> role in subject_definitions and its retention line.
# Wording of the measured clip arms (weak_reference: only the camera path and its timing are followed).
PROMPT_FRAGMENT = {
    "definition": ("<Video 1> is the camera-movement reference for [Shot 1]: a surface-normal map of a rough grey-box "
                   "previsualisation of the same place that provides only the camera path and its timing, not its "
                   "shapes, colours, light or surfaces."),
    "retention": ("<Video 1> (appears in [Shot 1]): weak_reference - only the camera path and its timing are followed; "
                  "every surface keeps the look of the pictures and the prompt."),
}
# Near-lossless H.264: the normal colours stay readable, and yuv420p is what every H3 loader and player reads.
_CRF = "12"
NORMAL_CONVENTION = "view-space normals, +x right, +y up, +z toward the camera; rgb = n * 0.5 + 0.5 (three.js MeshNormalMaterial)"
MAX_FRAMES = 1201
_PNG = b"\x89PNG\r\n\x1a\n"


class ClipRefusal(Exception):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code, self.message = reason_code, message


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != _PNG or data[12:16] != b"IHDR":
        raise ClipRefusal("frame_invalid", "A frame is a PNG.")
    return struct.unpack(">II", data[16:24])


def _frame(raw: str) -> bytes:
    raw = re.sub(r"^data:image/png;base64,", "", raw)
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ClipRefusal("frame_invalid", "A frame is base64 PNG data.") from None


def probe(path: Path, ffmpeg: str) -> dict[str, Any]:
    ffprobe = str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix))
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=width,height,nb_read_frames,r_frame_rate,codec_name,pix_fmt", "-of", "json", str(path)],
                         capture_output=True, text=True, timeout=300, check=True, env=child_env())
    s = json.loads(out.stdout)["streams"][0]
    return {"width": int(s["width"]), "height": int(s["height"]), "frames": int(s["nb_read_frames"]), "rate": s["r_frame_rate"],
            "codec": s["codec_name"], "pix_fmt": s["pix_fmt"]}


def encode(folder: Path, shot: str, width: int, height: int, fps_num: int, fps_den: int, frames: list[str],
           sidecar: dict[str, Any], ffmpeg: str) -> dict[str, Any]:
    if not re.fullmatch(r"sh-[0-9a-f]{8}", shot):
        raise ClipRefusal("shot_invalid", "A shot id is sh-<8 hex>.")
    if not 1 <= len(frames) <= MAX_FRAMES:
        raise ClipRefusal("frames_invalid", f"1 to {MAX_FRAMES} frames.")
    if width % 2 or height % 2:
        raise ClipRefusal("size_invalid", "Width and height are even numbers.")
    decoded = []
    for i, raw in enumerate(frames):
        data = _frame(raw)
        if png_size(data) != (width, height):
            raise ClipRefusal("frame_size", f"Frame {i} is {png_size(data)[0]}x{png_size(data)[1]}, not {width}x{height}.")
        decoded.append(data)
    folder.mkdir(parents=True, exist_ok=True)
    # The name is the clip's content: the same frames at the same size and rate (and the same encoder settings) give the
    # same file, so a second request answers with the clip already there instead of a copy under a new name.
    key = content_key(width, height, fps_num, fps_den, decoded)
    name = f"{shot}-{PASS}-{width}x{height}-{len(frames)}f-{key[:8]}"
    target = folder / f"{name}.mp4"
    facts = _trusted(target, width, height, fps_num, fps_den, len(frames), ffmpeg)
    reused = facts is not None
    if not reused:
        facts = _encode_into(target, width, height, fps_num, fps_den, decoded, ffmpeg)
    # The sidecar describes the file beside it and the request that last asked for it (its revisions, its figures).
    meta = {"schema": "studio.previz-guide/1", "kind": KIND, "pass": PASS, "shot": shot, "width": width, "height": height,
            "fps": {"num": fps_num, "den": fps_den}, "frames": len(frames), "sampling": "t = i / (frames - 1), end-inclusive",
            "normal_convention": NORMAL_CONVENTION, "prompt_fragment": dict(PROMPT_FRAGMENT), "file": target.name,
            "content_sha256": key,
            **{k: v for k, v in sidecar.items() if k not in ("kind", "file", "pass", "prompt_fragment", "content_sha256")}}
    (folder / f"{name}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"kind": KIND, "pass": PASS, "path": str(target), "file": f"{folder.name}/{target.name}",
            "sidecar": f"{folder.name}/{name}.json", "probe": facts, "prompt_fragment": dict(PROMPT_FRAGMENT),
            "reused": reused, "camera_references": camera_references(folder)}


def content_key(width: int, height: int, fps_num: int, fps_den: int, frames: list[bytes]) -> str:
    """SHA-256 over what decides the clip's bytes: size, rate, the encoder settings and every frame in order."""
    digest = hashlib.sha256(json.dumps({"width": width, "height": height, "fps": [fps_num, fps_den], "frames": len(frames),
                                        "codec": "libx264", "crf": _CRF, "pix_fmt": "yuv420p"}, sort_keys=True).encode("utf-8"))
    for data in frames:
        digest.update(struct.pack(">Q", len(data)))
        digest.update(data)
    return digest.hexdigest()


def _trusted(target: Path, width: int, height: int, fps_num: int, fps_den: int, count: int, ffmpeg: str) -> dict[str, Any] | None:
    """The probe of a clip already under this name when it is what the request describes (size, frame count, rate, H.264
    yuv420p); None when there is none or it is not (cut short, another size, unreadable): then it is encoded again."""
    if not target.is_file():
        return None
    try:
        facts = probe(target, ffmpeg)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    wanted = (width, height, count, _rate(fps_num, fps_den), "h264", "yuv420p")
    return facts if (facts["width"], facts["height"], facts["frames"], _rate(*_ratio(facts["rate"])), facts["codec"], facts["pix_fmt"]) == wanted else None


def _ratio(rate: str) -> tuple[int, int]:
    num, _, den = str(rate).partition("/")
    return int(num), int(den or 1)


def _rate(num: int, den: int) -> str:
    g = math.gcd(num, den) or 1
    return f"{num // g}/{den // g}"


def _encode_into(target: Path, width: int, height: int, fps_num: int, fps_den: int, frames: list[bytes], ffmpeg: str) -> dict[str, Any]:
    """Encode beside the target and move it into place once it probes as the request: a file under the clip's name is
    always a whole, checked clip, and an untrusted one is replaced, never kept next to a second copy."""
    partial = target.with_name(f".{target.stem}.partial")
    try:
        with tempfile.TemporaryDirectory(prefix="previz-clip-") as tmp:
            for i, data in enumerate(frames):
                (Path(tmp) / f"{i:05d}.png").write_bytes(data)
            done = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-framerate", f"{fps_num}/{fps_den}",
                                   "-start_number", "0", "-i", str(Path(tmp) / "%05d.png"), "-frames:v", str(len(frames)),
                                   "-c:v", "libx264", "-preset", "medium", "-crf", _CRF, "-pix_fmt", "yuv420p",
                                   "-movflags", "+faststart", "-r", f"{fps_num}/{fps_den}", "-f", "mp4", str(partial)],
                                  capture_output=True, text=True, timeout=600, env=child_env())
            if done.returncode != 0:
                raise ClipRefusal("encode_failed", (done.stderr or "ffmpeg failed").strip()[-300:])
        facts = probe(partial, ffmpeg)
        if (facts["width"], facts["height"], facts["frames"]) != (width, height, len(frames)):
            raise ClipRefusal("encode_mismatch", f"The clip came out {facts}; nothing kept.")
        _win_io.replace(partial, target)
        return facts
    finally:
        partial.unlink(missing_ok=True)


_SIDECAR_MAX_BYTES = 256 * 1024


def camera_references(folder: Path) -> list[str]:
    """Every Previz blockout clip of this media folder: an mp4 whose own sidecar names it with kind camera_reference.
    Video keeps one blockout as Reference clip 1, so the page drops an earlier one from References by this list; the
    sidecar is the evidence (it survives a restart and is the same for the page and Hermes), never the file name."""
    found: list[str] = []
    for car in sorted(folder.glob("*.json")):
        try:
            if car.stat().st_size > _SIDECAR_MAX_BYTES:
                continue
            meta = json.loads(car.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or meta.get("schema") != "studio.previz-guide/1" or meta.get("kind") != KIND:
            continue
        clip = folder / str(meta.get("file") or "")
        if clip.suffix == ".mp4" and clip.parent == folder and clip.stem == car.stem and clip.is_file():
            found.append(str(clip))
    return found
