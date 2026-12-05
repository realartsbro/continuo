"""A Krea create job stored under an earlier pin of the create capability keeps decoding.

The create capability's pin is the sha256 of workflows/krea2-turbo-t2i-create/manifest.json. When that file changes,
the pin changes, and every job an install already holds carries the earlier one. Such a job must stay readable
(reference: Lightroom and Resolve open a catalog made by an older version and keep every picture in it); a new job
still carries the current pin only. The earlier pins are the ones recorded in workflow_pin_history.v1.json.
"""
from __future__ import annotations

import asyncio
import copy
import importlib
import importlib.util
import json
import sys
import unittest
from types import ModuleType

from tests.backend.helpers import repository_root

_PACKAGE_NAME = "krea_create_earlier_pin_test_generation"
GENERATION = repository_root() / "backend" / "film-suite" / "dashboard" / "generation"
# The pin of the create capability up to release 1.2.2 (manifest sha256, API graph sha256).
EARLIER = ("16da82babfa04c180d4576a2fe48af09c59def6e201e414b06d6c864d5f53206",
           "67cafc4d0cf88cf29d3b992d20455e63788307e32d846b581944a4e87892a02a")


def _load_package() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        _PACKAGE_NAME, GENERATION / "__init__.py", submodule_search_locations=[str(GENERATION)])
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load generation package")
    package = importlib.util.module_from_spec(spec)
    sys.modules[_PACKAGE_NAME] = package
    spec.loader.exec_module(package)
    return package


class KreaCreateEarlierPinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _load_package()
        cls.contract = importlib.import_module(f"{_PACKAGE_NAME}.image_contract")
        cls.store = importlib.import_module(f"{_PACKAGE_NAME}.image_job_store")
        cls.adapter_module = importlib.import_module(f"{_PACKAGE_NAME}.krea2_create_adapter")

    @classmethod
    def tearDownClass(cls) -> None:
        for name in list(sys.modules):
            if name == _PACKAGE_NAME or name.startswith(f"{_PACKAGE_NAME}."):
                sys.modules.pop(name, None)

    def current(self) -> dict:
        basis = {"context_id": "imgctx_" + "1" * 32, "work_id": "imgwork_" + "2" * 32, "basis_kind": "saved_revision",
                 "revision_id": "imgrev_" + "3" * 32, "draft_generation": None, "basis_content_sha256": "9" * 64}
        policy = {"mode": "current", "owner_token": "owner-token", "expected_revision": 0}
        return self.contract.build_snapshot("a harbour at dawn", 7, 1024, 1024, basis, policy)

    def stored_earlier(self) -> dict:
        # What a job made before the pin changed stores: the same snapshot with the pin of its day. The manifest
        # change touched two descriptive labels only, so nothing else in a snapshot differs.
        snapshot = self.current()
        snapshot["capability_manifest_sha256"], snapshot["api_graph_sha256"] = EARLIER
        return snapshot

    def test_the_earlier_pin_is_recorded_and_is_not_the_current_one(self) -> None:
        history = json.loads((GENERATION / "workflow_pin_history.v1.json").read_text(encoding="utf-8"))["earlier"]
        pairs = {(p["manifest_sha256"], p["api_sha256"]) for p in history[self.contract.TARGET_ID]}
        self.assertIn(EARLIER, pairs)
        self.assertNotEqual(EARLIER, (self.contract.CAPABILITY_SHA256, self.contract.GRAPH_SHA256))
        self.assertNotIn((self.contract.CAPABILITY_SHA256, self.contract.GRAPH_SHA256), pairs)

    def test_a_snapshot_stored_under_the_earlier_pin_still_validates(self) -> None:
        stored = self.stored_earlier()
        self.assertEqual(self.contract.validate_snapshot(copy.deepcopy(stored)), self.contract.canonical_bytes(stored))

    def test_the_job_ledger_reads_a_job_stored_under_the_earlier_pin(self) -> None:
        stored = self.stored_earlier()
        job = self.store.ImageProducerJobStore._make_job("key-0001", "client-0001", stored)
        self.assertEqual(job["capability_manifest_sha256"], EARLIER[0])
        self.assertEqual(self.contract.validate_job(copy.deepcopy(job))["request_snapshot"], stored)

    def test_a_new_snapshot_carries_the_current_pin_and_cannot_ask_for_an_earlier_one(self) -> None:
        new = self.current()
        self.assertEqual((new["capability_manifest_sha256"], new["api_graph_sha256"]),
                         (self.contract.CAPABILITY_SHA256, self.contract.GRAPH_SHA256))
        with self.assertRaises(self.contract.ContractError) as refused:
            self.contract.build_snapshot("a harbour at dawn", 7, 1024, 1024, new["context_basis"], new["attach_policy"],
                                         EARLIER[0], EARLIER[1])
        self.assertEqual(str(refused.exception), "unrecognized-capability-or-graph")

    def test_an_earlier_pin_opens_nothing_else(self) -> None:
        unknown = self.stored_earlier(); unknown["capability_manifest_sha256"] = "0" * 64
        other_graph = self.stored_earlier(); other_graph["api_graph_sha256"] = "1" * 64
        for snapshot in (unknown, other_graph):
            with self.assertRaises(self.contract.ContractError) as refused:
                self.contract.validate_snapshot(snapshot)
            self.assertEqual(str(refused.exception), "unrecognized-capability-or-graph")
        # Under the earlier pin every other field is checked exactly as under the current one.
        changed = self.stored_earlier(); changed["effective_input"]["steps"] = 9
        with self.assertRaises(self.contract.ContractError) as refused:
            self.contract.validate_snapshot(changed)
        self.assertEqual(str(refused.exception), "effective-input-or-shape-mismatch")
        size = self.stored_earlier(); size["artist_input"]["width"] = 1025
        with self.assertRaises(self.contract.ContractError):
            self.contract.validate_snapshot(size)

    def test_a_job_under_an_earlier_pin_is_read_but_never_sent_to_the_engine(self) -> None:
        # Reading is all an earlier pin grants. The adapter stamps what it sends with the current pin, so a stored
        # job of an earlier pin is refused before any request leaves, exactly as before it could be read at all.
        class Client:
            calls = 0

            async def submit(self, graph, *, client_id=None, extra_data=None):
                Client.calls += 1
                return {"prompt_id": "provider-0001"}

        adapter = self.adapter_module.Krea2CreateAdapter(Client())
        with self.assertRaises(self.adapter_module.Krea2AdapterError):
            adapter.compile_graph(self.stored_earlier())
        outcome = asyncio.run(adapter.submit(image_producer_job_id="imgjob_" + "b" * 32,
                                             request_snapshot=self.stored_earlier(), client_request_id="attempt-1"))
        self.assertEqual((outcome.kind, outcome.reason, outcome.provider_prompt_id), ("malformed", "invalid_request", None))
        self.assertEqual(Client.calls, 0)
        self.assertIsInstance(adapter.compile_graph(self.current()), dict)


if __name__ == "__main__":
    unittest.main()
