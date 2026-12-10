"""Job flows of the release run (BCK-240) for area edits, voices and music, and the music/voice rule after a kill.

Split from ``release_run_product.py`` (the source-size rule): the same transports, context and checks, imported from
there. Area edit: an imported picture plus a 128x128 mask (or one box), sent as Edit > Generative sends it to
``/image/edit``. Clip voice: this phase's ``omnivoice-design-v1`` take imported as a clip through ``/voice/import``.
After a kill: music and voice takes are queued inside the plugin process, so a rerun asks the engine by the prompt ids
the ledger kept (``engine_prompt_ids``) and never sends a second job while the first may still run there.
"""
from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

import release_run_lib as lib
from release_run_product import (EDIT_BOX, EDIT_PROMPTS, CLONE_LINE, SEED, VOICE_DESIGN, VOICE_LINE, Context, Refused,
                                 _BadOutput, _clip, _imported_picture, _music_values, _probe, _project_file)


async def music(ctx: Context, target: lib.Target) -> dict:
    values = _music_values(target)
    await ctx.gate()
    await _before_submit(ctx)
    data = await ctx.call("continuo_music_gen_generate", {"project_ref": ctx.ref, "target_id": target.id, "values": values,
                                                          "count": 1, "seeds": [SEED], "request_id": ctx.ids["request_id"]})
    take_ids = [t.get("take_id") for t in data.get("takes", []) if isinstance(t, Mapping) and t.get("take_id")]
    if not take_ids:
        raise Refused("continuo_music_gen_generate", data, 200)
    ctx.ids["product_job_id"] = take_ids[0]

    async def read():
        answer = await ctx.call("continuo_music_gen_takes", {"project_ref": ctx.ref, "take_ids": take_ids[:1]}, refuse=False)
        take = (answer.get("takes") or [{}])[0]
        if take.get("code") == "take_interrupted":
            # The take queue lived in a stopped process: the product reads the take as stopped.
            raise Interrupted(take)
        if take.get("state") == "failed":
            raise Refused("continuo_music_gen_takes", take, 200)
        await _watch(ctx)
        return take.get("state") == "ready", take
    take = await ctx.wait(read, f"music take {take_ids[0]}")
    path = _project_file(ctx.directory, take.get("file"))
    probe = _probe(ctx.ffprobe, path)
    want = values.get("length")
    if probe["audio_seconds"] is None or (want and abs(probe["audio_seconds"] - want) > 1.0):
        raise _BadOutput(f"music lasts {probe['audio_seconds']} s, expected {want} s")
    return {"product_job_id": take_ids[0], "output": probe}


async def voice(ctx: Context, target: lib.Target) -> dict:
    state = await ctx.call("continuo_voice_state_read", {"project_ref": ctx.ref})
    current = state.get("state") if isinstance(state.get("state"), Mapping) else state
    body = {k: [dict(v) for v in current.get(k) or []] if k in ("voices", "lines") else dict(current.get(k) or {})
            for k in ("voices", "characters", "lines", "takes")}
    voice_id, line_id = ctx.ids["voice_id"], ctx.ids["line_id"]
    character, text = ("CLONE", CLONE_LINE) if target.extra.get("clip") else ("NARRATOR", VOICE_LINE)
    character = f"{character} {target.id}"[:80]
    if target.extra.get("clip"):
        voice_id, revision = await _clip_voice(ctx, body)
        state["revision"] = revision if revision is not None else state.get("revision", 0)
    elif not any(v.get("id") == voice_id for v in body["voices"]):
        body["voices"].append({"id": voice_id, "name": "Narrator", "source": "description", "clip": None, "words": "",
                               "description": "female, young adult", "seed": None, "profile": {}})
    body["characters"][character] = voice_id
    if not any(line.get("id") == line_id for line in body["lines"]):
        body["lines"].append({"id": line_id, "character": character, "text": text, "direction": ""})
    if body != {k: current.get(k) for k in body}:
        await ctx.call("continuo_voice_state_write", {"project_ref": ctx.ref, "expected_revision": state.get("revision", 0), "state": body})
    await ctx.gate()
    await _before_submit(ctx)
    data = await ctx.call("continuo_voice_generate", {"project_ref": ctx.ref, "line_id": line_id, "target_id": target.id, "count": 1,
                                                      "seeds": [SEED], "values": {}, "request_id": ctx.ids["request_id"],
                                                      **({"by": "hermes"} if ctx.t.name == "agent" else {})})
    planned = [p.get("request_id") for p in data.get("planned", []) if isinstance(p, Mapping)]
    if not planned:
        raise Refused("continuo_voice_generate", data, 200)
    ctx.ids["product_job_id"] = planned[0]

    async def read():
        # A waiting take is listed by its request_id; once the engine has it, by its studio_job_id (one take per line here).
        answer = await ctx.call("continuo_voice_takes", {"project_ref": ctx.ref, "line_id": line_id}, refuse=False)
        takes = [t for t in answer.get("takes", []) if isinstance(t, Mapping)]
        take = next((t for t in takes if t.get("request_id") == planned[0]), None) or (takes[-1] if takes else {})
        if take.get("code") == "take_interrupted":
            # The take queue lived in a stopped process: the product closed its row and reads the take as stopped.
            raise Interrupted(take)
        if take.get("state") == "failed":
            raise Refused("continuo_voice_takes", take, 200)
        if ctx.resumed and take.get("state") != "ready":
            # The batch was answered before the stop (same request_id, replayed now) but its queue and runner lived
            # in that process: nothing of it moves on in this one (a started take stays "running" in the store).
            raise Interrupted(take or {"state": "absent", "request_id": planned[0]})
        await _watch(ctx)
        return take.get("state") == "ready", take
    take = await ctx.wait(read, f"voice take {planned[0]}")
    ctx.ids["product_job_id"] = take.get("studio_job_id") or planned[0]
    files = sorted((ctx.directory).rglob("*.flac"), key=lambda p: p.stat().st_mtime)
    files = [f for f in files if "References" not in f.parts] or files
    if not files:
        raise _BadOutput("no voice file in the project")
    probe = _probe(ctx.ffprobe, files[-1])
    if not probe["audio_seconds"]:
        raise _BadOutput("the voice file has no sound")
    return {"product_job_id": ctx.ids["product_job_id"], "output": probe, "saved_path": str(files[-1]),
            **({"clip_voice": voice_id} if target.extra.get("clip") else {})}


async def _clip_voice(ctx: Context, body: dict) -> tuple[str, int | None]:
    """The voice take of this phase's omnivoice-design job, imported as a clip the way the Audio page imports one
    (/voice/import of a file in a folder the caller chose); its words are the line that take spoke (no recognizer)."""
    source = Path(ctx.earlier[VOICE_DESIGN]["saved_path"])
    known = next((v for v in body["voices"] if v.get("source") == "clip" and v.get("id") == ctx.ids.get("clip_voice_id")), None)
    revision = None
    if known is None:
        data = await ctx.call("continuo_voice_import", {"project_ref": ctx.ref, "paths": [str(source)],
                                                        "source_roots": [str(source.parent)], "transcribe": False})
        made = [v for v in data.get("voices") or [] if isinstance(v, Mapping) and v.get("source") == "clip"]
        if not made:
            raise Refused("continuo_voice_import", data, 200)
        ctx.ids["clip_voice_id"] = made[0]["id"]
        ctx.note()
        state = await ctx.call("continuo_voice_state_read", {"project_ref": ctx.ref})
        current = state.get("state") if isinstance(state.get("state"), Mapping) else state
        body["voices"] = [dict(v) for v in current.get("voices") or []]
        revision = state.get("revision")
        known = next(v for v in body["voices"] if v.get("id") == made[0]["id"])
    known["words"] = VOICE_LINE
    return known["id"], revision


# ------------------------------------------------------------------------------------------------ area edits
def _mask_png(width: int = 512, height: int = 512) -> bytes:
    """The smallest area: a 128x128 white square in the middle of a black mask at the picture size (white = change)."""
    from PIL import Image
    mask = Image.new("L", (width, height), 0)
    mask.paste(255, (width // 2 - 64, height // 2 - 64, width // 2 + 64, height // 2 + 64))
    buffer = io.BytesIO()
    mask.save(buffer, format="PNG")
    return buffer.getvalue()


async def image_edit(ctx: Context, target: lib.Target) -> dict:
    """One area edit (Fill / Replace / Restyle / Box ...) on an imported picture, as Edit > Generative sends it."""
    import hashlib
    source = await _imported_picture(ctx)
    operation = target.extra.get("operation")
    body: dict[str, Any] = {"schema": "studio.image-edit-request/1", "owner_scope": ctx.scope, "operation_id": ctx.ids["operation_id"],
                            "source": {"image_producer_job_id": source}, "operation": operation, "variants": 1, "seed": SEED,
                            "model": {"family": target.extra.get("family"), "variant": target.extra.get("variant")},
                            "options": {"prompt_enhancer": False}}
    if operation == "box":
        body.update(boxes=[dict(EDIT_BOX)], prompt=None)
        body["options"]["color_match"] = True
    else:
        mask = _mask_png()
        body.update(mask={"png_b64": base64.b64encode(mask).decode(), "sha256": hashlib.sha256(mask).hexdigest()},
                    prompt=EDIT_PROMPTS.get(operation))
    await ctx.gate()
    data = await ctx.call("continuo_image_edit", body)
    edit_id = data.get("edit_id")
    if not isinstance(edit_id, str):
        raise Refused("continuo_image_edit", data, 200)
    ctx.ids["product_job_id"] = edit_id
    model = data.get("model") or {}
    if model.get("target_id") not in (None, target.id):
        raise _BadOutput(f"the edit ran on {model.get('target_id')}, not on {target.id}")

    async def read():
        status = await ctx.call("continuo_image_edit_poll", {"edit": edit_id, "scope": ctx.scope}, refuse=False)
        if status.get("state") == "failed" or status.get("error"):
            raise Refused("continuo_image_edit_poll", status, 200)
        return status.get("state") in ("done", "partial"), status
    status = await ctx.wait(read, f"edit {edit_id}")
    result = await ctx.call("continuo_image_edit_result", {"edit": edit_id, "variant": "0", "scope": ctx.scope, "composite": "1"})
    from PIL import Image
    sizes = {}
    for key in ("patch", "composite"):
        raw = (result.get(key) or {}).get("png_b64") if isinstance(result.get(key), Mapping) else None
        if not isinstance(raw, str):
            raise _BadOutput(f"the edit result carries no {key} picture")
        try:
            picture = Image.open(io.BytesIO(base64.b64decode(raw)))
            picture.load()
        except Exception as exc:  # noqa: BLE001 - any decode error is a bad output
            raise _BadOutput(f"the edit {key} does not decode: {type(exc).__name__}") from exc
        if picture.size != (512, 512):
            raise _BadOutput(f"the edit {key} is {picture.size[0]}x{picture.size[1]}, expected the picture's 512x512")
        sizes[key] = list(picture.size)
    return {"product_job_id": edit_id, "output": {"width": 512, "height": 512, **sizes},
            "edit": {"operation": operation, "target_id": (status.get("model") or {}).get("target_id"),
                     "variants": [v.get("raw_state") for v in status.get("variants") or []]}}


# ------------------------------------------------------------------------------------------------ music and voice after a kill
class Interrupted(Exception):
    """A music or voice job of a killed run: its take queue lived in that process (the product reads it as stopped)."""

    def __init__(self, take: Any):
        super().__init__("interrupted")
        self.take = take


async def _engine_ids(ctx: Context) -> tuple[set[str], dict[str, str]]:
    """Prompt ids the engine knows now (queue and recent history) and the queued ones' client ids."""
    if ctx.engine_get is None:
        return set(), {}
    queue = await ctx.engine_get("/queue")
    history = await ctx.engine_get("/history?max_items=64")
    clients = lib.queue_clients(queue)
    for pid, entry in (history.items() if isinstance(history, Mapping) else ()):
        prompt = entry.get("prompt") if isinstance(entry, Mapping) else None
        extra = prompt[3] if isinstance(prompt, list) and len(prompt) > 3 and isinstance(prompt[3], Mapping) else {}
        clients.setdefault(pid, str(extra.get("client_id") or ""))
    return set(clients), clients


async def _before_submit(ctx: Context) -> None:
    """w45-s18 item 3: the engine snapshot and the run's own correlation (request id) are in the ledger before the
    submit; a crash after it leaves an intent whose engine state stays unknown until a prompt id is recorded."""
    if not ctx.resumed:
        try:
            ctx.before_ids, _ = await _engine_ids(ctx)
        except Exception:  # noqa: BLE001 - no snapshot: no prompt id can be attributed, a resume stays unknown
            ctx.before_ids = None
        ctx.ids["submission"] = {"request_id": ctx.ids.get("request_id"), "client_request_id": ctx.ids.get("client_request_id"),
                                 "engine_before": sorted(ctx.before_ids) if ctx.before_ids is not None else None}
        ctx.note()


async def _watch(ctx: Context) -> None:
    """Record the engine prompt id(s) of this job in the ledger as soon as the engine shows them: new since the submit
    and sent by the product's client. A rerun after a kill asks the engine by these ids (queue and history)."""
    if ctx.before_ids is None or ctx.engine_get is None:
        return
    try:
        now, clients = await _engine_ids(ctx)
    except Exception:  # noqa: BLE001 - an unreadable engine is read again on the next poll
        return
    new = sorted(pid for pid in now - ctx.before_ids if lib.is_product_client(clients.get(pid)))
    known = list(ctx.ids.get("engine_prompt_ids") or [])
    added = [pid for pid in new if pid not in known]
    if added:
        ctx.ids["engine_prompt_ids"] = known + added
        if len(known + added) > 1 and isinstance(ctx.ids.get("submission"), dict):
            # the product's client is shared: more than one new prompt may be another job; every one is kept and
            # every one must be terminal before a resend
            ctx.ids["submission"]["ambiguous"] = True
        ctx.note()


async def engine_state(engine_get: Callable[[str], Awaitable[Any]], prompt_ids: list[str]) -> dict[str, Any]:
    """Where the first job of a killed run stands on the engine, asked by its prompt ids (GET only)."""
    try:
        queue = await engine_get("/queue")
    except Exception:  # noqa: BLE001 - w45-s18 item 3: an unreadable queue is unknown, never empty
        queue = None
    histories: dict[str, Any] = {}
    for pid in prompt_ids:
        try:
            answer = await engine_get(f"/history/{pid}")
        except Exception:  # noqa: BLE001 - an unreadable history is unknown, never "gone"
            histories[pid] = None
            continue
        if not isinstance(answer, Mapping):
            histories[pid] = None
        elif pid in answer:
            histories[pid] = answer[pid]
    return lib.engine_job_state(prompt_ids, queue, histories)
