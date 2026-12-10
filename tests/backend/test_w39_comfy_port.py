"""w39-p2-tester item 4: a ComfyUI on this machine on any port; the one configured address; the trust rule.

No test here reaches 127.0.0.1:8188 or :8000 (conftest blocks both); a fake engine runs on a free loopback port.
"""
from __future__ import annotations

import importlib.util
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
GEN = ROOT / "backend" / "film-suite" / "dashboard" / "generation"


def endpoint():
    spec = importlib.util.spec_from_file_location("film_suite_comfy_endpoint", GEN / "comfy_endpoint.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Fake(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        type(self).hits.append(self.path)
        if self.path == "/system_stats":
            body = json.dumps({"system": {"comfyui_version": "0.0.0-fake"}, "devices": []}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture()
def fake_engine():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Fake.hits = []
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def ep():
    module = endpoint()
    saved = (module._STATE.candidates, module._STATE.blocked)
    module.forget()
    yield module
    module._STATE.candidates, module._STATE.blocked = saved
    module.forget()


def test_the_test_session_never_asks_the_shared_engine(ep):
    assert set(ep.LOCAL_CANDIDATES) <= ep._STATE.blocked
    assert os.environ.get(ep.NO_PROBE_ENV) == "1"
    with mock.patch.object(ep._opener, "open", side_effect=AssertionError("8188/8000 asked")):
        assert ep.reachable("http://127.0.0.1:8188") is False and ep.reachable("http://127.0.0.1:8000") is False


def test_a_request_to_the_shared_engine_ports_is_refused_before_it_leaves_the_process(monkeypatch):
    """The search is blocked above; a client that falls back to 127.0.0.1:8188 must not reach an engine running there."""
    import errno
    import socket
    from urllib.parse import urlsplit

    from tests.backend import conftest

    module = endpoint()
    assert {urlsplit(origin).port for origin in module.LOCAL_CANDIDATES} <= conftest.ENGINE_PORTS_REFUSED
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:  # stands in for the artist's running engine
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(0.3)
        port = listener.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), 2):  # an ordinary local port still connects
            listener.accept()[0].close()
        monkeypatch.setattr(conftest, "ENGINE_PORTS_REFUSED", conftest.ENGINE_PORTS_REFUSED | {port})
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), 2)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            assert client.connect_ex(("127.0.0.1", port)) == errno.ECONNREFUSED
        with pytest.raises(TimeoutError):
            listener.accept()  # nothing arrived


def test_environment_address_wins_and_every_client_reads_it(ep, fake_engine):
    with mock.patch.dict(os.environ, {ep.ENV: fake_engine}):
        assert ep.comfy_origin() == fake_engine
        assert ep.comfy_label() == fake_engine.split("//")[1]
        assert ep.comfy_ws_url("x").startswith("ws://" + fake_engine.split("//")[1] + "/ws?clientId=x")
        assert ep.engine_state()["reachable"] is True


def test_local_ports_are_tried_in_order_and_the_answering_one_is_kept(ep, fake_engine):
    closed = "http://127.0.0.1:9"
    ep._STATE.candidates = (closed, fake_engine)
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop(ep.ENV, None)
        assert ep.comfy_origin() == fake_engine
        assert ep.comfy_origin() == fake_engine  # kept, no second probe round
        assert _Fake.hits.count("/system_stats") == 1


def test_nothing_answers_names_every_tried_address(ep):
    ep._STATE.candidates = ("http://127.0.0.1:9", "http://127.0.0.1:7")
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop(ep.ENV, None)
        state = ep.engine_state()
    assert state == {"reachable": False, "address": "127.0.0.1:9", "tried": ["127.0.0.1:9", "127.0.0.1:7"],
                     "reason": "No ComfyUI answers at 127.0.0.1:9 or 127.0.0.1:7"}


@pytest.mark.parametrize("bad", ["http://user:pw@127.0.0.1:8000", "http://127.0.0.1:8000/api", "http://127.0.0.1:8000?x=1",
                                 "http://127.0.0.1:8000#f", "file:///c:/x", "http://127.0.0.1", " http://127.0.0.1:8000"])
def test_trust_rule_origin_only(ep, bad):
    with pytest.raises(ValueError):
        ep.normalize(bad)


def test_engine_labels_are_this_machine_or_the_configured_host(ep):
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop(ep.ENV, None)
        assert ep.is_engine_label("127.0.0.1:8000") and ep.is_engine_label("localhost:8189")
        assert not ep.is_engine_label("example.com:8188") and not ep.is_engine_label("10.0.0.5:8188")
        assert not ep.is_engine_label("127.0.0.1:8000/x")
    with mock.patch.dict(os.environ, {ep.ENV: "http://studio-box:8188"}):
        assert ep.is_engine_label("studio-box:8188")


def test_comfyui_client_takes_the_configured_address(fake_engine):
    import sys
    # The import below registers ``dashboard.generation`` in sys.modules. test_route_loader.py asserts that the
    # installed loader never creates that name, so a run that puts both files in one process (the shard split
    # decides) went red there. The names this test adds are taken out again; names found before are left alone.
    before = set(sys.modules)
    sys.path.insert(0, str(ROOT / "backend" / "film-suite"))
    try:
        from dashboard.generation import comfyui_client
        with mock.patch.dict(os.environ, {"FILM_SUITE_COMFY_URL": fake_engine}):
            assert comfyui_client.ComfyUIClient().origin == fake_engine
            with pytest.raises(ValueError):
                comfyui_client.ComfyUIClient("http://127.0.0.1:8188")
    finally:
        sys.path.remove(str(ROOT / "backend" / "film-suite"))
        for name in set(sys.modules) - before:
            if name == "dashboard" or name.startswith("dashboard."):
                sys.modules.pop(name, None)


def test_no_client_keeps_a_fixed_8188():
    dash = ROOT / "backend" / "film-suite" / "dashboard"
    allowed = {"generation/comfy_endpoint.py"}
    offenders = []
    for path in dash.rglob("*.py"):
        rel = path.relative_to(dash).as_posix()
        if rel in allowed or "/tests/" in rel:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if "127.0.0.1:8188" in code and "DEFAULT_URL" not in code and "_ALLOWED_PUBLIC_TEXT" not in code:
                offenders.append(f"{rel}:{number}")
    assert offenders == []
