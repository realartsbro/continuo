#!/usr/bin/env python3
"""Fetch Apple's FCPXML 1.9 DTD for the export tests and accept it only with its pinned sha256.

    python ci/fetch-fcpxml-dtd.py [folder]

Writes <folder>/<sha256>.dtd (default folder: <temp>/fcpxml-dtd-cache, the cache checks/fcpxml-dtd.cjs and
tests/backend/helpers.py pinned_fcpxml_dtd read) and prints its path. A copy already there with the pinned sha256 is
kept and nothing is downloaded. The DTD text is Apple's ("All rights reserved"), so it is never committed. Anything
else than the pinned bytes is refused and nothing is written (fail closed): exit code 1. A temporary failure of the
server or the connection is tried again a few times first.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# The same source and digest as checks/fcpxml-dtd.cjs; tests/backend/test_fcpxml_dtd_fetch.py keeps the three in step.
DTD_URL = "https://raw.githubusercontent.com/CommandPost/CommandPost/develop/src/extensions/cp/apple/fcpxml/dtd/FCPXMLv1_9.dtd"
DTD_SHA256 = "a93b8974035de3b7da4956800db64078c5dee0dab5e5d985f4b21be9ea912db2"
MAX_BYTES = 1 << 20  # the DTD is about 40 kB; a far larger answer is not the DTD
PAUSES = (2, 4, 8, 16)  # seconds before each new try after a temporary failure


def _temporary(exc: Exception) -> bool:
    """True for what may pass by itself: a busy or failing server, a broken connection, a timeout. Not a 404."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException))


def download(url: str = DTD_URL, opener=None, sleep=time.sleep) -> bytes:
    """The bytes at ``url``. ``opener`` and ``sleep`` stand in for the network and the clock (tests)."""
    for pause in (*PAUSES, None):
        try:
            with (opener or urllib.request.urlopen)(url, timeout=60) as response:  # noqa: S310 - a fixed https address, sha-checked below
                return response.read(MAX_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            if pause is None or not _temporary(exc):
                raise
            print(f"FCPXML DTD: {exc}; trying again in {pause} s", file=sys.stderr)
            sleep(pause)


def fetch(folder: Path, read=None) -> Path:
    """The pinned DTD in ``folder``; raises ValueError when the bytes on offer are not the pinned ones. ``read``
    stands in for the download (tests)."""
    target = folder / f"{DTD_SHA256}.dtd"
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == DTD_SHA256:
        return target
    data = (read or download)()
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != DTD_SHA256:
        raise ValueError("the downloaded file is not the pinned FCPXML 1.9 DTD (sha256 mismatch)")
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".{target.name}.{os.getpid()}.part"
    try:
        partial.write_bytes(data)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def main(argv: list[str]) -> int:
    folder = Path(argv[1]) if len(argv) > 1 else Path(tempfile.gettempdir()) / "fcpxml-dtd-cache"
    try:
        print(fetch(folder))
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"FCPXML DTD: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
