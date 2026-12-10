"""NamedProjectLock on POSIX follows the rule of the Windows named mutex it stands in for.

A Windows mutex belongs to the thread that took it: that thread takes it again through any handle, every other thread
and process waits. A POSIX flock belongs to one open file, so a second lock object on the same lock file used to wait
for the first even in the thread that held it; a repeated ``PrivateOperations.prepare`` then waited the full
PROJECT_LOCK_WAIT_SECONDS and was refused as project_busy. These tests pin the mutex rule on POSIX: the holding thread
re-enters, another thread and another process wait, and the lock is free only after its last holder let go.
"""
from __future__ import annotations

import multiprocessing
import os
import threading
from unittest import mock

import pytest

from tests.backend.test_project_store import path_boundary

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows uses the named mutex itself")

NAME = "Local\\HermesFilmSuite-Test-posix-named-lock"


def _lock(lock_file):
    return path_boundary.NamedProjectLock(NAME, lock_file=lock_file)


def _free_for_another_thread(lock_file) -> bool:
    seen: list[bool] = []

    def probe() -> None:
        other = _lock(lock_file)
        try:
            seen.append(other.acquire(blocking=False))
        except path_boundary.ProjectError as exc:
            assert exc.code == "project_unavailable"
            seen.append(False)
        finally:
            other.close()

    thread = threading.Thread(target=probe)
    thread.start()
    thread.join(30)
    return seen == [True]


def _child_takes(lock_file: str, answer) -> None:
    other = path_boundary.NamedProjectLock(NAME, lock_file=lock_file)
    try:
        answer.put(other.acquire(blocking=False))
    except path_boundary.ProjectError as exc:
        answer.put(exc.code)
    finally:
        other.close()


def _free_for_another_process(lock_file) -> bool:
    context = multiprocessing.get_context("spawn")
    answer = context.Queue()
    child = context.Process(target=_child_takes, args=(lock_file, answer))
    child.start()
    try:
        return answer.get(timeout=90) is True
    finally:
        child.join(60)
        if child.is_alive():
            child.terminate()


def test_the_holding_thread_takes_the_lock_again_through_a_second_object(tmp_path):
    lock_file = tmp_path / "admission.lock"
    first, second = _lock(lock_file), _lock(lock_file)
    try:
        assert first.acquire()
        with mock.patch.object(path_boundary.time, "sleep", side_effect=AssertionError("the holder must not wait")):
            assert second.acquire()
            assert second.acquire(blocking=False)
    finally:
        second.close()
        first.close()
    assert _free_for_another_thread(lock_file)


def test_another_thread_and_another_process_wait_while_the_lock_is_held(tmp_path):
    lock_file = tmp_path / "admission.lock"
    holder = _lock(lock_file)
    try:
        assert holder.acquire()
        assert not _free_for_another_thread(lock_file)
        assert not _free_for_another_process(lock_file)
    finally:
        holder.close()
    assert _free_for_another_thread(lock_file)
    assert _free_for_another_process(lock_file)


def test_the_lock_stays_held_until_its_last_holder_lets_go(tmp_path):
    lock_file = tmp_path / "admission.lock"
    first, second = _lock(lock_file), _lock(lock_file)
    try:
        assert first.acquire() and second.acquire()
        first.close()  # the first holder's own file is closed: the second still holds the lock
        assert not _free_for_another_thread(lock_file)
        assert not _free_for_another_process(lock_file)
        second.release()
        second.release()  # a second release of one object gives nothing back twice
        assert _free_for_another_thread(lock_file)
    finally:
        second.close()
        first.close()


def test_a_blocking_wait_for_another_thread_is_bounded_and_answers_project_busy(tmp_path):
    lock_file = tmp_path / "admission.lock"
    holder = _lock(lock_file)
    answers: list[str] = []

    def contender() -> None:
        other = _lock(lock_file)
        try:
            other.acquire()
        except path_boundary.ProjectError as exc:
            answers.append(exc.code)
        finally:
            other.close()

    try:
        assert holder.acquire()
        with mock.patch.object(path_boundary, "PROJECT_LOCK_WAIT_SECONDS", 0.2):
            thread = threading.Thread(target=contender)
            thread.start()
            thread.join(30)
    finally:
        holder.close()
    assert answers == [path_boundary.PROJECT_BUSY]
