from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from tests.backend.helpers import repository_root


def run_async(awaitable):
    return asyncio.run(awaitable)


_PACKAGE_NAME = "task7_comfyui_client_test_generation"


def _load_package() -> ModuleType:
    generation_dir = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
    spec = importlib.util.spec_from_file_location(
        _PACKAGE_NAME,
        generation_dir / "__init__.py",
        submodule_search_locations=[str(generation_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load generation package")
    package = importlib.util.module_from_spec(spec)
    sys.modules[_PACKAGE_NAME] = package
    spec.loader.exec_module(package)
    return package


class FakeResponse:
    """Minimal urllib response stand-in for mocked tests."""

    def __init__(
        self,
        body: bytes = b"",
        status: int = 200,
        headers: dict[str, str] | None = None,
        chunk_size: int | None = None,
    ) -> None:
        self._body = body
        self.status = status
        self.headers = headers or {}
        self._chunk_size = chunk_size
        self._pos = 0
        self.closed = False
        self._read_count = 0

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name, default)

    def getcode(self) -> int:
        return self.status

    def read(self, amount: int = -1) -> bytes:
        self._read_count += 1
        if self.closed:
            return b""
        if amount < 0 or self._chunk_size is None:
            chunk = self._body[self._pos :]
            self._pos = len(self._body)
            return chunk
        if self._chunk_size is not None:
            chunk = self._body[self._pos : self._pos + min(amount, self._chunk_size)]
            self._pos += len(chunk)
            return chunk
        return b""

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class ComfyUIClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.package = _load_package()
        cls.client_module = importlib.import_module(f"{_PACKAGE_NAME}.comfyui_client")

    @classmethod
    def tearDownClass(cls) -> None:
        for name in list(sys.modules):
            if name == _PACKAGE_NAME or name.startswith(f"{_PACKAGE_NAME}."):
                sys.modules.pop(name, None)

    def setUp(self) -> None:
        self.client = self.client_module.ComfyUIClient()

    def _patch_urlopen(self, fake):
        return mock.patch.object(self.client_module, "urlopen", return_value=fake)

    def test_default_origin_is_exact_loopback(self) -> None:
        self.assertEqual(self.client.origin, "http://127.0.0.1:8188")

    def test_constructor_rejects_any_origin_override(self) -> None:
        for origin in (
            "http://localhost:8188",
            "http://0.0.0.0:8188",
            "http://127.0.0.1:9999",
            "https://127.0.0.1:8188",
            "http://user:pass@127.0.0.1:8188",
            "http://example.com:8188",
        ):
            with self.subTest(origin=origin):
                with self.assertRaises(ValueError):
                    self.client_module.ComfyUIClient(origin=origin)

    def test_system_stats_builds_exact_loopback_url_and_decodes_json(self) -> None:
        payload = {"system": {"comfyui_version": "0.30.0"}}
        fake = FakeResponse(json.dumps(payload).encode())
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.system_stats())
        request = patched.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8188/system_stats")
        self.assertEqual(result, payload)

    def test_features_builds_exact_url(self) -> None:
        fake = FakeResponse(b'{"features": []}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.features())
        self.assertEqual(patched.call_args.args[0].full_url, "http://127.0.0.1:8188/features")
        self.assertEqual(result, {"features": []})

    def test_object_info_url_encodes_class_type(self) -> None:
        fake = FakeResponse(b'{"MiniMaxH3ImageToVideo": {}}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.object_info("MiniMaxH3ImageToVideo"))
        self.assertEqual(
            patched.call_args.args[0].full_url,
            "http://127.0.0.1:8188/object_info/MiniMaxH3ImageToVideo",
        )
        self.assertIn("MiniMaxH3ImageToVideo", result)

    def test_models_uses_exact_folder_and_encodes(self) -> None:
        fake = FakeResponse(b'{"models": ["a.safetensors"]}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.models("diffusion_models"))
        self.assertEqual(
            patched.call_args.args[0].full_url,
            "http://127.0.0.1:8188/models/diffusion_models",
        )
        self.assertEqual(result, {"models": ["a.safetensors"]})

    def test_queue_reads_json(self) -> None:
        fake = FakeResponse(b'{"queue_running": [], "queue_pending": []}')
        with self._patch_urlopen(fake):
            result = run_async(self.client.queue())
        self.assertEqual(result, {"queue_running": [], "queue_pending": []})

    def test_cancel_prompt_posts_encoded_exact_owned_id(self) -> None:
        fake = FakeResponse(b'{"cancelled": true}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.cancel_prompt("owned/prompt 1"))
        request = patched.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "http://127.0.0.1:8188/api/jobs/owned%2Fprompt%201/cancel",
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertIsNone(request.data)
        self.assertEqual(result, {"cancelled": True})

    def test_cancel_prompt_preserves_server_noop_result(self) -> None:
        fake = FakeResponse(b'{"cancelled": false}')
        with self._patch_urlopen(fake):
            result = run_async(self.client.cancel_prompt("owned-prompt-2"))
        self.assertEqual(result, {"cancelled": False})

    def test_submit_posts_prompt_and_returns_receipt(self) -> None:
        prompt = {"1": {"class_type": "SaveVideo"}}
        fake = FakeResponse(json.dumps({"prompt_id": "p-1", "number": 1}).encode())
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.submit(prompt))
        request = patched.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8188/prompt")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data), {"prompt": prompt})
        self.assertEqual(result, {"prompt_id": "p-1", "number": 1})

    def test_submit_includes_client_id_and_extra_data_when_provided(self) -> None:
        prompt = {"1": {"class_type": "SaveVideo"}}
        extra_data = {"studio": {"client_request_id": "cr-1"}}
        fake = FakeResponse(json.dumps({"prompt_id": "p-1", "number": 1}).encode())
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.submit(prompt, client_id="conn-1", extra_data=extra_data))
        request = patched.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"prompt": prompt, "client_id": "conn-1", "extra_data": extra_data})
        self.assertEqual(result, {"prompt_id": "p-1", "number": 1})

    def test_recent_history_builds_bounded_history_url(self) -> None:
        fake = FakeResponse(b'{"p-1": {"status": {"status_str": "success"}}}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.recent_history(max_items=50))
        self.assertEqual(
            patched.call_args.args[0].full_url,
            "http://127.0.0.1:8188/history?max_items=50",
        )
        self.assertIn("p-1", result)

    def test_history_url_encodes_prompt_id(self) -> None:
        fake = FakeResponse(b'{"p-1": {"status": {}}}')
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.history("  p-1  "))
        self.assertEqual(
            patched.call_args.args[0].full_url,
            "http://127.0.0.1:8188/history/p-1",
        )
        self.assertIn("p-1", result)

    def test_history_url_encodes_special_prompt_id_characters(self) -> None:
        fake = FakeResponse(b"{}")
        with self._patch_urlopen(fake) as patched:
            run_async(self.client.history("a b/c?d"))
        self.assertEqual(
            patched.call_args.args[0].full_url,
            "http://127.0.0.1:8188/history/a%20b%2Fc%3Fd",
        )

    def test_history_rejects_malformed_prompt_identity_before_http(self) -> None:
        for prompt_id in (None, 1, [], {}, "", "   ", "\t\n"):
            with self.subTest(prompt_id=prompt_id), mock.patch.object(
                self.client_module,
                "urlopen",
                side_effect=AssertionError("invalid identity must not reach HTTP"),
            ) as patched:
                with self.assertRaises(ValueError):
                    run_async(self.client.history(prompt_id))
                patched.assert_not_called()

    def test_view_url_encodes_output_ref_query_values(self) -> None:
        fake = FakeResponse(b"video-bytes", headers={"Content-Length": "11"})
        output_ref = {"filename": "MiniMax H3_00001.mp4", "subfolder": "a/b", "type": "output"}
        with self._patch_urlopen(fake) as patched:
            result = run_async(self.client.view(output_ref))
        self.assertEqual(result, b"video-bytes")
        full_url = patched.call_args.args[0].full_url
        self.assertIn("filename=MiniMax%20H3_00001.mp4", full_url)
        self.assertIn("subfolder=a%2Fb", full_url)
        self.assertIn("type=output", full_url)

    def test_redirect_response_is_rejected(self) -> None:
        import urllib.error

        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                http_error = urllib.error.HTTPError(
                    "http://127.0.0.1:8188/system_stats",
                    code,
                    "Redirect",
                    {},
                    None,
                )
                with mock.patch.object(
                    self.client_module, "urlopen", side_effect=http_error
                ):
                    with self.assertRaises(self.client_module.ComfyClientError) as caught:
                        run_async(self.client.system_stats())
                self.assertEqual(caught.exception.reason_code, "unreachable")
                self.assertIn("redirect", caught.exception.message.lower())

    def test_view_404_keeps_the_http_status_so_a_cleared_output_is_provable(self) -> None:
        import urllib.error

        http_error = urllib.error.HTTPError("http://127.0.0.1:8188/view", 404, "Not Found", {}, None)
        with mock.patch.object(self.client_module, "urlopen", side_effect=http_error):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.view({"filename": "x.png", "subfolder": "", "type": "temp"}))
        self.assertEqual(caught.exception.reason_code, "unreachable")
        self.assertEqual(caught.exception.http_status, 404)
        with mock.patch.object(self.client_module, "urlopen", side_effect=TimeoutError("read timed out")):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.view({"filename": "x.png", "subfolder": "", "type": "temp"}))
        self.assertIsNone(caught.exception.http_status, "no answer is not proof the output is gone")

    def test_connect_timeout_maps_to_domain_error(self) -> None:
        import socket

        with mock.patch.object(self.client_module, "urlopen", side_effect=socket.timeout("timed out")):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.system_stats())
        self.assertEqual(caught.exception.reason_code, "unreachable")

    def test_read_timeout_maps_to_domain_error(self) -> None:
        with mock.patch.object(self.client_module, "urlopen", side_effect=TimeoutError("read timed out")):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.system_stats())
        self.assertEqual(caught.exception.reason_code, "unreachable")

    def test_connection_refused_maps_to_domain_error(self) -> None:
        with mock.patch.object(
            self.client_module, "urlopen", side_effect=ConnectionRefusedError("refused")
        ):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.system_stats())
        self.assertEqual(caught.exception.reason_code, "unreachable")

    def test_malformed_json_raises_domain_error(self) -> None:
        fake = FakeResponse(b"{not-json")
        with self._patch_urlopen(fake):
            with self.assertRaises(self.client_module.ComfyClientError):
                run_async(self.client.system_stats())

    def test_json_response_over_16_mib_cap_is_rejected(self) -> None:
        oversized = FakeResponse(
            b" " * (self.client_module.MAX_JSON_BYTES + 1),
            headers={"Content-Length": str(self.client_module.MAX_JSON_BYTES + 1)},
        )
        with self._patch_urlopen(oversized):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.system_stats())
        self.assertEqual(caught.exception.reason_code, "unreachable")

    def test_json_response_with_absent_content_length_still_capped(self) -> None:
        oversized = FakeResponse(b" " * (self.client_module.MAX_JSON_BYTES + 1))
        with self._patch_urlopen(oversized):
            with self.assertRaises(self.client_module.ComfyClientError):
                run_async(self.client.system_stats())

    def test_view_default_cap_is_two_gib(self) -> None:
        self.assertEqual(self.client_module.VIEW_MAX_BYTES, 2 * 1024 * 1024 * 1024)

    def test_view_rejects_content_length_over_two_gib_before_reading(self) -> None:
        fake = FakeResponse(
            b"",
            headers={"Content-Length": str(self.client_module.VIEW_MAX_BYTES + 1)},
        )
        with self._patch_urlopen(fake) as patched:
            with self.assertRaises(self.client_module.ComfyClientError):
                run_async(self.client.view({"filename": "x.mp4", "type": "output"}))
        self.assertEqual(fake._read_count, 0)
        self.assertTrue(fake.closed)
        self.assertIsNotNone(patched.call_args)

    def test_view_rejects_false_content_length(self) -> None:
        fake = FakeResponse(b"x" * 100, headers={"Content-Length": "0"})
        with self._patch_urlopen(fake):
            with self.assertRaises(self.client_module.ComfyClientError):
                run_async(self.client.view({"filename": "x.mp4", "type": "output"}))

    def test_view_streams_under_cap_and_closes(self) -> None:
        body = b"x" * 5000
        fake = FakeResponse(body, headers={"Content-Length": str(len(body))}, chunk_size=1024)
        with self._patch_urlopen(fake):
            result = run_async(
                self.client.view({"filename": "x.mp4", "type": "output"})
            )
        self.assertEqual(result, body)
        self.assertTrue(fake.closed)

    def test_view_aborts_when_stream_exceeds_cap_and_closes(self) -> None:
        with mock.patch.object(self.client_module, "VIEW_MAX_BYTES", 64):
            fake = FakeResponse(b"x" * 4096, chunk_size=32)
            with self._patch_urlopen(fake):
                with self.assertRaises(self.client_module.ComfyClientError) as caught:
                    run_async(
                        self.client.view({"filename": "x.mp4", "type": "output"})
                    )
            self.assertTrue(fake.closed)
            self.assertGreater(fake._read_count, 1)

    def test_static_methods_never_call_prompt(self) -> None:
        for method_name, call in (
            ("system_stats", lambda c: c.system_stats()),
            ("features", lambda c: c.features()),
            ("queue", lambda c: c.queue()),
            ("models", lambda c: c.models("diffusion_models")),
            ("object_info", lambda c: c.object_info("SaveVideo")),
            ("history", lambda c: c.history("p-1")),
        ):
            with self.subTest(method=method_name):
                with mock.patch.object(
                    self.client_module, "urlopen", wraps=self._recorded_urlopen
                ) as patched:
                    run_async(call(self.client))
                for request in patched.call_args_list:
                    self.assertNotIn("/prompt", request.args[0].full_url)

    def _recorded_urlopen(self, request, timeout=None):
        body = b"{}"
        fake = FakeResponse(body, headers={"Content-Length": str(len(body))})
        fake._request_url = request.full_url
        return fake

    def test_blocking_http_runs_in_worker_thread(self) -> None:
        import threading

        main_thread_id = threading.get_ident()
        http_thread_ids: list[int] = []

        def blocking_urlopen(request, timeout=None):
            http_thread_ids.append(threading.get_ident())
            body = b"{}"
            return FakeResponse(body, headers={"Content-Length": str(len(body))})

        with mock.patch.object(self.client_module, "urlopen", side_effect=blocking_urlopen):
            run_async(self.client.system_stats())
        self.assertTrue(http_thread_ids)
        for thread_id in http_thread_ids:
            self.assertNotEqual(thread_id, main_thread_id)

    def test_connect_timeout_bound_applied_to_socket_creation(self) -> None:
        fake_sock = mock.MagicMock()
        with mock.patch("socket.create_connection", return_value=fake_sock) as create:
            connection = self.client_module._BoundedHTTPConnection("127.0.0.1", 8188)
            connection.connect()
        self.assertEqual(
            create.call_args.args[0],
            ("127.0.0.1", 8188),
        )
        self.assertEqual(
            create.call_args.args[1],
            self.client_module.CONNECT_TIMEOUT_SECONDS,
        )
        fake_sock.settimeout.assert_called_once_with(
            self.client_module.READ_TIMEOUT_SECONDS
        )

    def test_opener_uses_bounded_http_handler(self) -> None:
        handler_types = {type(handler) for handler in self.client_module._OPENER.handlers}
        self.assertIn(self.client_module._BoundedHTTPHandler, handler_types)

    def test_http_client_protocol_errors_map_to_domain_error(self) -> None:
        import http.client

        for exc_type in (http.client.BadStatusLine, http.client.LineTooLong):
            with self.subTest(exc_type=exc_type):
                error = exc_type("garbage status line") if exc_type is http.client.BadStatusLine else exc_type("line too long")
                with mock.patch.object(
                    self.client_module, "urlopen", side_effect=error
                ):
                    with self.assertRaises(self.client_module.ComfyClientError) as caught:
                        run_async(self.client.system_stats())
                self.assertEqual(caught.exception.reason_code, "unreachable")

    def test_view_rejects_under_delivered_content_length(self) -> None:
        body = b"video-bytes"
        fake = FakeResponse(
            body,
            headers={"Content-Length": str(len(body) + 10)},
            chunk_size=4,
        )
        with self._patch_urlopen(fake):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.view({"filename": "x.mp4", "type": "output"}))
        self.assertEqual(caught.exception.reason_code, "unreachable")
        self.assertIn("truncated", caught.exception.message.lower())
        self.assertTrue(fake.closed)

    def test_json_rejects_under_delivered_content_length(self) -> None:
        body = b'{"ok": true}'
        fake = FakeResponse(
            body,
            headers={"Content-Length": str(len(body) + 10)},
            chunk_size=4,
        )
        with self._patch_urlopen(fake):
            with self.assertRaises(self.client_module.ComfyClientError) as caught:
                run_async(self.client.system_stats())
        self.assertEqual(caught.exception.reason_code, "unreachable")
        self.assertIn("truncated", caught.exception.message.lower())
    def test_stream_view_rejects_bounds_outside_contract_before_http(self) -> None:
        for min_bytes, max_bytes in ((65535, 1 << 30), (65536, (1 << 30) + 1), (2, 1)):
            with self.subTest(min_bytes=min_bytes, max_bytes=max_bytes), tempfile.TemporaryDirectory() as directory:
                sink = self.package.bounded_download.ExclusiveSink(Path(directory) / "owned.part")
                with mock.patch.object(self.client_module, "urlopen", side_effect=AssertionError("must not reach HTTP")):
                    with self.assertRaises(self.client_module.ComfyClientError) as caught:
                        run_async(self.client.stream_view_to_sink({"filename": "x.mp4", "type": "output"}, sink=sink, min_bytes=min_bytes, max_bytes=max_bytes))
                self.assertEqual(caught.exception.reason_code, "invalid_request")
                self.assertEqual(sink.state, "aborted")

    def test_stream_view_enforces_declared_missing_false_truncated_and_oversize(self) -> None:
        cases = (
            (b"x" * 65536, {"Content-Length": "65535"}, 65536, "declared"),
            (b"x" * 65535, {"Content-Length": "65536"}, 65536, "truncated"),
            (b"x" * 65537, {"Content-Length": "65536"}, 65537, "exceeds"),
            (b"x" * 65537, {}, 65536, "exceeds"),
        )
        for body, headers, max_bytes, marker in cases:
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                sink = self.package.bounded_download.ExclusiveSink(Path(directory) / "owned.part")
                fake = FakeResponse(body, headers=headers, chunk_size=32768)
                with self._patch_urlopen(fake):
                    with self.assertRaises(self.client_module.ComfyClientError) as caught:
                        run_async(
                            self.client.stream_view_to_sink(
                                {"filename": "x.mp4", "type": "output"},
                                sink=sink,
                                min_bytes=65536,
                                max_bytes=max_bytes,
                            )
                        )
                self.assertTrue(fake.closed)
                self.assertEqual(sink.state, "aborted")
                self.assertIn(marker, caught.exception.message.lower())

    def test_exclusive_sink_state_machine_rejects_late_write_and_flush_and_flushes_parent_on_abort(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"
            sink = self.package.bounded_download.ExclusiveSink(path)
            sink.request_abort()
            sink.request_abort()
            for operation in (lambda: sink.write(b"late"), sink.flush_and_close):
                with self.assertRaises(self.package.bounded_download.DownloadError):
                    operation()
            sink.worker_finished()
            with mock.patch.object(self.package.bounded_download, "_flush_parent", wraps=self.package.bounded_download._flush_parent) as flushed:
                sink.abort_owned()
                sink.abort_owned()
            self.assertEqual(sink.state, "aborted")
            self.assertFalse(path.exists())
            self.assertGreaterEqual(flushed.call_count, 1)

    def test_abort_owned_preserves_foreign_replacement_after_abort_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"
            sink = self.package.bounded_download.ExclusiveSink(path)
            sink.write(b"owned-partial")
            sink.request_abort()

            path.unlink()
            path.write_bytes(b"foreign-replacement")
            sink.worker_finished()

            try:
                sink.abort_owned()
            except self.package.bounded_download.DownloadError:
                # POSIX has no portable unlink-by-fd primitive; a failed proof
                # is acceptable, provided cleanup fails closed.
                pass
            self.assertEqual(path.read_bytes(), b"foreign-replacement")

    def test_stream_cancellation_waits_for_worker_and_never_allows_late_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gate = threading.Event()
            entered = threading.Event()
            class GatedResponse(FakeResponse):
                def read(self, amount: int = -1) -> bytes:
                    if self._read_count == 0:
                        self._read_count += 1
                        entered.set()
                        gate.wait(2)
                        return b"x" * 65536
                    return b""
            fake = GatedResponse(headers={})
            sink = self.package.bounded_download.ExclusiveSink(Path(directory) / "owned.part")
            with self._patch_urlopen(fake):
                async def run_and_cancel():
                    task = asyncio.create_task(self.client.stream_view_to_sink({"filename": "x.mp4", "type": "output"}, sink=sink, min_bytes=65536, max_bytes=1 << 30))
                    await asyncio.to_thread(entered.wait, 2)
                    task.cancel()
                    # Release the worker only once the cancellation has reached the sink. Released earlier, a fast
                    # worker can write and close the sink first; the sink then ends closed, with every byte.
                    for _ in range(1500):
                        if sink.state != "open":
                            break
                        await asyncio.sleep(0.001)
                    gate.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                run_async(run_and_cancel())
            self.assertTrue(fake.closed)
            self.assertEqual(sink.state, "aborted")
            self.assertFalse(Path(directory, "owned.part").exists())
            with self.assertRaises(self.package.bounded_download.DownloadError):
                sink.write(b"late")

    def test_stream_uses_one_blocking_worker_thread(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            main_thread = threading.get_ident()
            worker_threads = []
            fake = FakeResponse(b"x" * 65536, headers={"Content-Length": "65536"}, chunk_size=1024)
            def opened(request, timeout=None):
                worker_threads.append(threading.get_ident())
                return fake
            sink = self.package.bounded_download.ExclusiveSink(Path(directory) / "owned.part")
            with mock.patch.object(self.client_module, "urlopen", side_effect=opened) as opened_mock:
                run_async(self.client.stream_view_to_sink({"filename": "x.mp4", "type": "output"}, sink=sink, min_bytes=65536, max_bytes=1 << 30))
            self.assertEqual(opened_mock.call_count, 1)
            self.assertEqual(len(set(worker_threads)), 1)
            self.assertNotEqual(worker_threads[0], main_thread)

    def test_flush_parent_failure_keeps_exact_file_available_for_abort(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"
            sink = self.package.bounded_download.ExclusiveSink(path)
            sink.write(b"durable-bytes")
            with mock.patch.object(
                self.package.bounded_download,
                "_flush_parent",
                side_effect=self.package.bounded_download.DownloadError("injected parent flush failure"),
            ):
                with self.assertRaises(self.package.bounded_download.DownloadError):
                    sink.flush_and_close()
            self.assertEqual(sink.state, "abort_requested")
            sink.worker_finished()
            sink.abort_owned()
            self.assertFalse(path.exists())

    def test_abort_parent_flush_failure_keeps_exact_lifecycle_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"
            sink = self.package.bounded_download.ExclusiveSink(path)
            sink.write(b"abort-parent-flush")
            sink.worker_finished()
            with mock.patch.object(
                self.package.bounded_download,
                "_flush_parent",
                side_effect=self.package.bounded_download.DownloadError("injected abort parent flush failure"),
            ):
                with self.assertRaises(self.package.bounded_download.DownloadError):
                    sink.abort_owned()
            self.assertEqual(sink.state, "abort_requested")
            sink.abort_owned()
            self.assertEqual(sink.state, "aborted")
            self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows native handle lifecycle")
    def test_windows_open_osfhandle_failure_disposes_created_object(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"
            with mock.patch("msvcrt.open_osfhandle", side_effect=OSError("injected CRT adoption failure")):
                with self.assertRaises(OSError):
                    self.package.bounded_download._windows_create_exclusive(path)
            self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows CRT wrapper lifecycle")
    def test_windows_fdopen_failure_disposes_created_object_after_fd_close(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.part"

            def fail_after_closing(fd, *args, **kwargs):
                os.close(fd)
                raise OSError("injected FileIO wrapper failure")

            with mock.patch("os.fdopen", side_effect=fail_after_closing):
                with self.assertRaises(OSError):
                    self.package.bounded_download._windows_create_exclusive(path)
            self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows wrapper construction lifecycle")
    def test_wrapper_construction_reports_exact_cleanup_failure(self) -> None:
        closed = []
        disposed = []
        parent = SimpleNamespace(close=lambda: closed.append("parent"))
        child = SimpleNamespace(raw=1, close=lambda: closed.append("child"))
        identity = SimpleNamespace(is_directory=False, size=0)

        def dispose(*args, **kwargs):
            disposed.append((args, kwargs))
            raise OSError("injected exact-dispose failure")

        boundary = SimpleNamespace(dispose_exclusive_child=dispose)
        with mock.patch("msvcrt.open_osfhandle", side_effect=OSError("injected CRT adoption failure")):
            with self.assertRaises(self.package.bounded_download.DownloadError) as caught:
                self.package.bounded_download.ExclusiveSink(
                    Path(tempfile.gettempdir()) / "never-created.part",
                    boundary=boundary,
                    parent_handle=parent,
                    created_handle=child,
                    created_identity=identity,
                )
        self.assertEqual(str(caught.exception), "partial cleanup failed")
        self.assertEqual(len(disposed), 1)
        self.assertIn("child", closed)
        self.assertIn("parent", closed)

    @unittest.skipUnless(os.name == "nt", "Windows handle-relative creation")
    def test_pinned_stage_parent_controls_creation_after_path_rebind(self) -> None:
        boundary_path = repository_root() / "backend" / "film-suite" / "dashboard" / "studio_core" / "path_boundary.py"
        spec = importlib.util.spec_from_file_location("f3_path_boundary_test", boundary_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        path_boundary = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = path_boundary
        spec.loader.exec_module(path_boundary)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hermes_home = root / "hermes-home"
            stage_root = root / "stage"
            stage_root.mkdir()
            boundary = path_boundary.PathBoundary(hermes_home=hermes_home)
            parent, _identity = boundary.open_existing(stage_root, directory=True)
            displaced = root / "displaced-stage"
            stage_root.rename(displaced)
            stage_root.mkdir()
            sink = self.package.bounded_download.ExclusiveSink(
                stage_root / ".owned.part",
                boundary=boundary,
                parent_handle=parent,
            )

            sink.write(b"pinned-parent")
            self.assertTrue((displaced / ".owned.part").exists())
            self.assertFalse((stage_root / ".owned.part").exists())
            sink.flush_and_close()
            self.assertEqual((displaced / ".owned.part").read_bytes(), b"pinned-parent")
            self.assertFalse((stage_root / ".owned.part").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
