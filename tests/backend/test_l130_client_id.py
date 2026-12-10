"""BCK-249: each Continuo process talks to ComfyUI under its own client id (one shared prefix).

ComfyUI sends a prompt's progress and preview frames only to the websocket whose ``clientId`` is the prompt's
``client_id``, and a second websocket with the same ``clientId`` replaces the first (``server.py`` websocket_handler:
``self.sockets.pop(sid)`` then ``self.sockets[sid] = ws``). With one fixed id for every process, the second Hermes
that opened its preview reader took every frame and every progress message of the first: the first one's take showed
no live picture and no steps. Each process now has its own id, ``filmsuite-image-preview-<16 hex>``; the prefix stays,
so the release run still knows the product's jobs in the engine queue.

The fake ComfyUI here routes exactly like that (HTTP ``POST /prompt`` and ``/ws?clientId=``); two real child processes
each open the product's preview reader on it and submit under the product's own id. No real engine is reached.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from tests.backend.helpers import repository_root

GENERATION = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
CLIENT_ID_RE = re.compile(r"^filmsuite-image-preview-[0-9a-f]{16}$")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHILD = r'''
import asyncio, importlib.util, json, sys, urllib.request
path, origin = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("film_suite_comfyui_preview", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

async def main():
    hub = m.PreviewHub()  # the configured address (FILM_SUITE_COMFY_URL), as the plugin's own reader
    hub.ensure_started()
    for _ in range(500):
        if hub.connected:
            break
        await asyncio.sleep(0.01)
    body = json.dumps({"prompt": {"1": {"class_type": "X", "inputs": {}}}, "client_id": m.PREVIEW_CLIENT_ID}).encode()
    request = urllib.request.Request(origin + "/prompt", data=body, method="POST", headers={"Content-Type": "application/json"})
    prompt_id = json.loads(await asyncio.to_thread(lambda: opener.open(request, timeout=10).read()))["prompt_id"]
    hub.watch(prompt_id)  # as the submit route does with the prompt id the engine answered
    print("READY", prompt_id, flush=True)
    for _ in range(1500):
        if hub.snapshot(prompt_id)["state"] == "done":
            break
        await asyncio.sleep(0.01)
    snap = hub.snapshot(prompt_id)
    print(json.dumps({"client_id": m.PREVIEW_CLIENT_ID, "url": hub.url, "prompt_id": prompt_id, "state": snap["state"],
                      "step": snap["step"], "steps": snap["steps"], "frames": snap["frame_seq"]}))
    await hub.stop()

asyncio.run(main())
'''


class FakeComfy:
    """ComfyUI's routing of prompts to websockets, on a loopback port, in its own thread."""

    def __init__(self) -> None:
        self.sockets: dict[str, object] = {}
        self.connected: list[str] = []
        self.prompts: list[tuple[str, str]] = []
        self.ready = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.port = 0

    async def websocket(self, request):
        from aiohttp import web

        ws = web.WebSocketResponse()
        await ws.prepare(request)
        sid = request.rel_url.query.get("clientId", "") or uuid.uuid4().hex
        self.sockets.pop(sid, None)  # ComfyUI: "Reusing existing session, remove old"
        self.sockets[sid] = ws
        self.connected.append(sid)
        try:
            async for _message in ws:
                pass
        finally:
            if self.sockets.get(sid) is ws:
                self.sockets.pop(sid, None)
        return ws

    async def prompt(self, request):
        from aiohttp import web

        body = await request.json()
        prompt_id = uuid.uuid4().hex
        self.prompts.append((prompt_id, body.get("client_id") or ""))
        return web.json_response({"prompt_id": prompt_id, "number": len(self.prompts), "node_errors": {}})

    async def send(self, sid: str, message) -> None:
        ws = self.sockets.get(sid)  # ComfyUI sends to the prompt's client only, and only while it is connected
        if ws is None:
            return
        if isinstance(message, bytes):
            await ws.send_bytes(message)
        else:
            await ws.send_str(json.dumps(message))

    async def execute(self) -> None:
        frame = struct.pack(">II", 1, 1) + b"\xff\xd8\xff\xe0" + b"\x00" * 64  # PREVIEW_IMAGE, JPEG bytes
        for prompt_id, sid in self.prompts:
            await self.send(sid, {"type": "execution_start", "data": {"prompt_id": prompt_id}})
            for step in (1, 2, 3):
                await self.send(sid, {"type": "progress", "data": {"value": step, "max": 3, "prompt_id": prompt_id, "node": "3"}})
                await self.send(sid, frame)
            await self.send(sid, {"type": "executing", "data": {"node": None, "prompt_id": prompt_id}})

    def start(self) -> None:
        from aiohttp import web

        def run() -> None:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            app = web.Application()
            app.router.add_get("/ws", self.websocket)
            app.router.add_post("/prompt", self.prompt)
            self.runner = web.AppRunner(app)
            self.loop.run_until_complete(self.runner.setup())
            site = web.TCPSite(self.runner, "127.0.0.1", 0)
            self.loop.run_until_complete(site.start())
            self.port = site._server.sockets[0].getsockname()[1]
            self.ready.set()
            self.loop.run_forever()
            self.loop.run_until_complete(self.runner.cleanup())
            self.loop.close()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert self.ready.wait(10)

    def run_queue(self) -> None:
        """Execute every queued prompt, in order (called once every submitter watches its prompt)."""
        assert self.loop is not None
        asyncio.run_coroutine_threadsafe(self.execute(), self.loop).result(30)

    def stop(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)


def _children(server: FakeComfy, count: int) -> list[dict]:
    """``count`` processes, each with the product's reader; the queue runs once all of them watch their prompt (the
    order a real engine gives: it loads models before the first step), so no message can come before the watch."""
    origin = f"http://127.0.0.1:{server.port}"
    env = {**os.environ, "FILM_SUITE_COMFY_URL": origin, "PYTHONDONTWRITEBYTECODE": "1"}
    procs = [subprocess.Popen([sys.executable, "-c", CHILD, str(GENERATION / "comfyui_preview.py"), origin],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for _ in range(count)]
    try:
        for proc in procs:
            line = proc.stdout.readline()
            if not line.startswith("READY "):
                proc.wait(30)
                raise AssertionError(f"a child ended before it watched its prompt: {line!r} {proc.stderr.read()[-2000:]}")
        server.run_queue()
        answers = []
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            assert proc.returncode == 0, err[-2000:]
            answers.append(json.loads(out.strip().splitlines()[-1]))
        return answers
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)


def test_two_processes_on_one_comfyui_each_see_their_own_progress_and_preview():
    server = FakeComfy()
    server.start()
    try:
        first, second = _children(server, 2)
    finally:
        server.stop()
    assert first["client_id"] != second["client_id"], (first, second)
    for child in (first, second):
        assert CLIENT_ID_RE.match(child["client_id"]), child
        assert child["url"] == f"ws://127.0.0.1:{server.port}/ws?clientId={child['client_id']}", child
        # its own prompt ran to the end with every step and every frame, in its own reader
        assert (child["state"], child["step"], child["steps"], child["frames"]) == ("done", 3, 3, 3), child
    assert sorted(sid for _pid, sid in server.prompts) == sorted([first["client_id"], second["client_id"]])
    assert len(set(server.connected)) == 2, server.connected


def test_one_process_uses_one_id_in_every_module_that_submits_or_listens():
    """The reader, the catalog runtime, the Krea and Qwen adapters (and the voice, music and audio routes, which pass
    the reader's own id) submit under the same id: the one of this process, whichever copy of a module asks."""
    endpoint = _load("bck249_endpoint_a", GENERATION / "comfy_endpoint.py")
    other_copy = _load("bck249_endpoint_b", GENERATION / "comfy_endpoint.py")
    preview = _load("bck249_preview", GENERATION / "comfyui_preview.py")
    own = endpoint.process_client_id()
    assert CLIENT_ID_RE.match(own), own
    assert other_copy.process_client_id() == own == preview.PREVIEW_CLIENT_ID
    assert preview.DEFAULT_URL == "ws://127.0.0.1:8188/ws?clientId=" + own
    for name in ("image_workflow_runtime.py", "krea2_create_adapter.py", "qwen_image_edit_adapter.py"):
        text = (GENERATION / name).read_text(encoding="utf-8")
        assert '"filmsuite-image-preview"' not in text, name  # no module keeps a fixed id of its own
    assert endpoint.is_product_client_id(own)
    assert endpoint.is_product_client_id("filmsuite-image-preview")  # jobs a 1.2.x process sent
    assert not endpoint.is_product_client_id("filmsuite-image-preview-x") and not endpoint.is_product_client_id("someone-else")
    assert not endpoint.is_product_client_id(None)


def test_two_processes_get_two_ids_with_the_same_prefix():
    code = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('e', sys.argv[1]); "
            "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.process_client_id())")
    ids = [subprocess.run([sys.executable, "-c", code, str(GENERATION / "comfy_endpoint.py")], capture_output=True,
                          text=True, timeout=60, check=True).stdout.strip() for _ in range(2)]
    assert ids[0] != ids[1] and all(CLIENT_ID_RE.match(value) for value in ids), ids


def test_the_release_run_knows_the_product_jobs_of_every_process_in_the_engine_queue():
    name = "bck249_release_run_lib"
    spec = importlib.util.spec_from_file_location(name, repository_root() / "scripts" / "release_run_lib.py")
    lib = importlib.util.module_from_spec(spec)
    sys.modules[name] = lib  # its dataclasses read the module while the file executes
    try:
        spec.loader.exec_module(lib)
    finally:
        sys.modules.pop(name, None)
    a, b = "filmsuite-image-preview-" + "0" * 16, "filmsuite-image-preview-" + "a1" * 8
    queue = {"queue_running": [[1, "p-a", {}, {"client_id": a}, []]],
             "queue_pending": [[2, "p-b", {}, {"client_id": b}, []], [3, "p-old", {}, {"client_id": "filmsuite-image-preview"}, []],
                               [4, "p-x", {}, {"client_id": "someone-else"}, []]]}
    state = lib.engine_job_state([], queue, {})
    assert state["product_jobs_queued"] == ["p-a", "p-b", "p-old"], state
