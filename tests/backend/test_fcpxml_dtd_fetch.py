"""The pinned FCPXML 1.9 DTD: one lookup for every export test, and a fetch that accepts only the pinned bytes.

The DTD text is Apple's and is never committed, so CI fetches it once (ci/fetch-fcpxml-dtd.py) and the export tests
find it through tests/backend/helpers.py pinned_fcpxml_dtd: FCPXML_DTD, then the sha-pinned cache in the temp folder
pytest was started with. A wrong file is refused everywhere (fail closed). No test here uses the network: the fetch
takes its download as an argument.
"""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import re
import urllib.error

import pytest

import tests.conftest as root_conftest
from tests.backend import helpers
from tests.backend.helpers import repository_root

WRONG = b"<!-- not the DTD -->\n"


@pytest.fixture(scope="module")
def fetcher():
    spec = importlib.util.spec_from_file_location("fetch_fcpxml_dtd_under_test", repository_root() / "ci" / "fetch-fcpxml-dtd.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pinned(monkeypatch):
    """Stand-in pinned bytes: the real DTD is not in the repository, the rule under test is the sha256 comparison."""
    data = b"<!ELEMENT fcpxml (resources?)>\n"
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(helpers, "FCPXML_DTD_SHA256", digest)
    return data, digest


def test_the_fetch_the_lookup_and_the_gate_check_pin_the_same_file(fetcher):
    gate = (repository_root() / "checks" / "fcpxml-dtd.cjs").read_text(encoding="utf-8")
    assert re.search(r"DTD_SHA256 = '([0-9a-f]{64})'", gate).group(1) == fetcher.DTD_SHA256 == helpers.FCPXML_DTD_SHA256
    assert re.search(r"DTD_URL = '([^']+)'", gate).group(1) == fetcher.DTD_URL


def test_a_wrong_download_is_refused_and_nothing_is_written(fetcher, tmp_path):
    with pytest.raises(ValueError, match="sha256"):
        fetcher.fetch(tmp_path / "cache", read=lambda: WRONG)
    assert not (tmp_path / "cache").exists()


def test_main_answers_1_for_a_wrong_download(fetcher, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fetcher, "download", lambda: WRONG)
    assert fetcher.main(["fetch", str(tmp_path / "cache")]) == 1
    assert "sha256" in capsys.readouterr().err and not (tmp_path / "cache").exists()


def test_the_pinned_download_is_kept_under_its_sha_and_not_fetched_twice(fetcher, tmp_path, monkeypatch, pinned):
    data, digest = pinned
    monkeypatch.setattr(fetcher, "DTD_SHA256", digest)
    calls = []

    def read():
        calls.append(1)
        return data

    first = fetcher.fetch(tmp_path / "cache", read=read)
    second = fetcher.fetch(tmp_path / "cache", read=read)
    assert first == second == tmp_path / "cache" / f"{digest}.dtd" and first.read_bytes() == data
    assert calls == [1] and [p.name for p in (tmp_path / "cache").iterdir()] == [first.name]


def test_a_cached_file_with_other_bytes_is_fetched_again_not_trusted(fetcher, tmp_path, monkeypatch, pinned):
    data, digest = pinned
    monkeypatch.setattr(fetcher, "DTD_SHA256", digest)
    (tmp_path / f"{digest}.dtd").write_bytes(WRONG)
    assert fetcher.fetch(tmp_path, read=lambda: data).read_bytes() == data


def test_the_lookup_takes_fcpxml_dtd_first_and_fails_closed_on_a_wrong_one(tmp_path, monkeypatch, pinned):
    data, _digest = pinned
    good, bad = tmp_path / "good.dtd", tmp_path / "bad.dtd"
    good.write_bytes(data)
    bad.write_bytes(WRONG)
    monkeypatch.setenv("FCPXML_DTD", str(good))
    assert helpers.pinned_fcpxml_dtd() == good
    for wrong in (bad, tmp_path / "missing.dtd"):
        monkeypatch.setenv("FCPXML_DTD", str(wrong))
        with pytest.raises(AssertionError, match="FCPXML"):
            helpers.pinned_fcpxml_dtd()


def test_without_fcpxml_dtd_the_lookup_reads_the_sha_pinned_cache_of_the_starting_temp(tmp_path, monkeypatch, pinned):
    data, digest = pinned
    monkeypatch.delenv("FCPXML_DTD", raising=False)
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.delitem(root_conftest.DROPPED, name, raising=False)
    assert helpers.pinned_fcpxml_dtd() is None
    monkeypatch.setitem(root_conftest.DROPPED, "TMPDIR", str(tmp_path))
    cache = tmp_path / "fcpxml-dtd-cache"
    cache.mkdir()
    (cache / f"{digest}.dtd").write_bytes(WRONG)
    assert helpers.pinned_fcpxml_dtd() is None  # the name alone is not trusted
    (cache / f"{digest}.dtd").write_bytes(data)
    assert helpers.pinned_fcpxml_dtd() == cache / f"{digest}.dtd"


def _opener(*answers):
    """Stands in for urlopen: each call takes the next answer, an exception to raise or bytes to serve."""
    calls, left = [], list(answers)

    def open_url(url, timeout):
        calls.append(url)
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    return open_url, calls


def _http(code):
    return urllib.error.HTTPError("https://example.invalid/dtd", code, "answer", None, None)


@pytest.mark.parametrize("failure", [_http(429), _http(503), urllib.error.URLError("refused"), ConnectionResetError(), TimeoutError(),
                                     http.client.IncompleteRead(b"half")],
                         ids=["429", "503", "unreachable", "reset", "timeout", "cut off"])
def test_a_temporary_failure_is_tried_again_after_a_pause(fetcher, failure):
    opener, calls = _opener(failure, failure, b"dtd")
    pauses = []
    assert fetcher.download(opener=opener, sleep=pauses.append) == b"dtd"
    assert len(calls) == 3 and pauses == [2, 4]


def test_a_server_that_stays_busy_is_given_up_after_four_more_tries(fetcher):
    opener, calls = _opener(*[_http(503)] * 5)
    pauses = []
    with pytest.raises(urllib.error.HTTPError):
        fetcher.download(opener=opener, sleep=pauses.append)
    assert len(calls) == 5 and pauses == [2, 4, 8, 16]


def test_a_missing_file_and_a_wrong_checksum_are_not_tried_again(fetcher, tmp_path):
    opener, calls = _opener(_http(404))
    with pytest.raises(urllib.error.HTTPError):
        fetcher.download(opener=opener, sleep=pytest.fail)
    assert len(calls) == 1
    opener, calls = _opener(WRONG)
    with pytest.raises(ValueError, match="sha256"):
        fetcher.fetch(tmp_path / "cache", read=lambda: fetcher.download(opener=opener, sleep=pytest.fail))
    assert len(calls) == 1
