from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

from tests.backend.helpers import repository_root


def _load_installer() -> ModuleType:
    path = repository_root() / "scripts" / "install-local.py"
    spec = importlib.util.spec_from_file_location("install_local_probe", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load scripts/install-local.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_repo(root: Path, **files: str) -> None:
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


class InstallLocalTests(unittest.TestCase):
    """Task 16: drift-safe local plugin installer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.installer = _load_installer()

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.repo = self.base / "repo"
        self.hermes = self.base / "hermes"
        (self.repo / "desktop" / "film-suite").mkdir(parents=True)
        (self.repo / "backend" / "film-suite" / "dashboard").mkdir(parents=True)
        (self.repo / "workflows" / "minimax-h3-t2v").mkdir(parents=True)
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "tools").mkdir(parents=True)
        self.build_script = self.repo / "tools" / "build.cjs"
        # Tests execute a fixture checker, never a live install or generation.
        self.build_script.write_text("process.exit(0);\n", encoding="utf-8")
        (self.hermes / "plugins" / "film-suite" / "dashboard").mkdir(parents=True)
        (self.hermes / "desktop-plugins" / "film-suite").mkdir(parents=True)
        (self.hermes / "plugin-data" / "film-suite").mkdir(parents=True)
        (self.hermes / "cache" / "film-suite").mkdir(parents=True)
        self.desktop_src = self.repo / "desktop" / "film-suite" / "plugin.js"
        self.backend_src = self.repo / "backend" / "film-suite" / "dashboard" / "plugin_api.py"
        self.manifest_src = self.repo / "workflows" / "minimax-h3-t2v" / "manifest.json"
        self.agent_plugin_src = self.repo / "backend" / "film-suite" / "__init__.py"
        self.music_analysis_src = self.repo / "backend" / "film-suite" / "dashboard" / "music_analysis.py"
        self.known_recordings_src = self.repo / "backend" / "film-suite" / "dashboard" / "known-recordings.v1.json"
        self.music_core_src = self.repo / "backend" / "film-suite" / "dashboard" / "music_core"
        self.music_core_init = self.music_core_src / "__init__.py"
        self.desktop_src.write_text("desktop-surface-v1\n", encoding="utf-8")
        self.backend_src.write_text("backend-surface-v1\n", encoding="utf-8")
        self.manifest_src.write_text('{"schema": "studio.workflow-manifest/1"}\n', encoding="utf-8")
        self.agent_plugin_src.write_text("agent-plugin-v1\n", encoding="utf-8")
        self.music_analysis_src.write_text("music-analysis-v1\n", encoding="utf-8")
        self.known_recordings_src.write_text("known-recordings-v1\n", encoding="utf-8")
        self.music_core_src.mkdir(parents=True, exist_ok=True)
        self.music_core_init.write_text("music-core-v1\n", encoding="utf-8")
        self.music_source_pairs = (
            (self.agent_plugin_src, self.hermes / "plugins" / "film-suite" / "__init__.py"),
            (self.music_analysis_src, self.hermes / "plugins" / "film-suite" / "dashboard" / "music_analysis.py"),
            (self.known_recordings_src, self.hermes / "plugins" / "film-suite" / "dashboard" / "known-recordings.v1.json"),
        )
        # Baseline records the v1 hashes as the known-good repository state.
        baseline = {
            "schema": "studio.source-baseline/1",
            "captured_at": "2026-08-05",
            "installed_plugin_id": "film-suite",
            "sources": {
                "desktop": {
                    "repository_path": "desktop/film-suite/plugin.js",
                    "live_path_relative_to_hermes_home": "desktop-plugins/film-suite/plugin.js",
                    "sha256": self.installer._sha256(self.desktop_src),
                },
                "backend_api": {
                    "repository_path": "backend/film-suite/dashboard/plugin_api.py",
                    "live_path_relative_to_hermes_home": "plugins/film-suite/dashboard/plugin_api.py",
                    "sha256": self.installer._sha256(self.backend_src),
                },
                "agent_plugin": {
                    "repository_path": "backend/film-suite/__init__.py",
                    "live_path_relative_to_hermes_home": "plugins/film-suite/__init__.py",
                    "sha256": self.installer._sha256(self.agent_plugin_src),
                },
                "music_analysis": {
                    "repository_path": "backend/film-suite/dashboard/music_analysis.py",
                    "live_path_relative_to_hermes_home": "plugins/film-suite/dashboard/music_analysis.py",
                    "sha256": self.installer._sha256(self.music_analysis_src),
                },
                "known_recordings": {
                    "repository_path": "backend/film-suite/dashboard/known-recordings.v1.json",
                    "live_path_relative_to_hermes_home": "plugins/film-suite/dashboard/known-recordings.v1.json",
                    "sha256": self.installer._sha256(self.known_recordings_src),
                },
            },
            "workflows": {
                "minimax_h3_manifest": {
                    "repository_path": "workflows/minimax-h3-t2v/manifest.json",
                    "sha256": self.installer._sha256(self.manifest_src),
                }
            },
            "packages": {
                "music_core": {
                    "repository_directory": "backend/film-suite/dashboard/music_core",
                    "files": {
                        "__init__.py": self.installer._sha256(self.music_core_init),
                    },
                },
            },
        }
        self.baseline_path = self.repo / "docs" / "references" / "baseline.json"
        self.baseline_path.parent.mkdir(parents=True, exist_ok=True)
        self.baseline_path.write_text(json.dumps(baseline), encoding="utf-8")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_f6_config_backup_and_retirement_are_lossless(self) -> None:
        old = self.hermes / 'desktop-plugins' / 'flux3-console' / 'plugin.js'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'legacy renderer bytes')
        config = self.hermes / 'config.yaml'
        before = bytes([13, 10]).join([b'plugins:', b'  enabled:', b'  - flux3-console # preserve', b'  - other', b'other: flux3-console', b''])
        config.write_bytes(before)
        with mock.patch.object(self.installer, '_git_dirty', return_value=False), mock.patch.object(self.installer, '_git_head', return_value='f6-test'):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertEqual(config.read_bytes(), before.replace(b'- flux3-console #', b'- film-suite #'))
        self.assertFalse(old.exists(), 'old renderer is not discovered/loaded')
        self.assertEqual(old.with_name('plugin.js.film-suite-disabled').read_bytes(), b'legacy renderer bytes')
        record = json.loads(Path(result['backup_record']).read_text())
        config_backup = self.hermes / record['files']['config']['blob']
        self.assertEqual(config_backup.read_bytes(), before)
        self.assertTrue(old.parent.is_dir())
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(old.read_bytes(), b'legacy renderer bytes')

    def test_f6_dry_run_does_not_replay_recovery_or_edit_config(self) -> None:
        config = self.hermes / 'config.yaml'
        config.write_bytes(b'plugins:\n  enabled: [flux3-console]\n')
        with mock.patch.object(self.installer, '_replay_recovery') as replay, mock.patch.object(self.installer, '_git_head', return_value='f6-test'):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
        replay.assert_not_called()
        self.assertEqual(config.read_bytes(), b'plugins:\n  enabled: [flux3-console]\n')
        self.assertTrue(any(s['label'] == 'config' for s in result['surfaces']))

    def test_stale_bundle_is_refused_before_recovery_or_live_writes(self) -> None:
        self.build_script.write_text(
            "console.error('Stale Film Suite bundle'); process.exit(1);\n", encoding="utf-8"
        )
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), mock.patch.object(
                self.installer, "_replay_recovery"
            ) as recovery, mock.patch.object(self.installer, "_git_head", return_value="abc123"):
                with self.assertRaisesRegex(self.installer.InstallError, "[Ss]tale.*bundle"):
                    self.installer.install_local(
                        repository_root=self.repo, hermes_home=self.hermes, dry_run=dry_run
                    )
                recovery.assert_not_called()
                self.assertFalse((self.hermes / "desktop-plugins" / "film-suite" / "plugin.js").exists())

    def test_missing_build_script_is_refused(self) -> None:
        self.build_script.unlink()
        with self.assertRaisesRegex(self.installer.InstallError, "build.cjs"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)

    def test_unavailable_node_is_refused_without_live_writes(self) -> None:
        with mock.patch.dict(os.environ, {"NODE_EXE": "missing-film-suite-node"}), mock.patch.object(
            self.installer, "_replay_recovery"
        ) as recovery:
            with self.assertRaisesRegex(self.installer.InstallError, "Cannot verify.*bundle"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
            recovery.assert_not_called()

    def test_checker_timeout_is_refused_without_live_writes(self) -> None:
        with mock.patch.object(
            self.installer.subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 60)
        ), mock.patch.object(self.installer, "_replay_recovery") as recovery:
            with self.assertRaisesRegex(self.installer.InstallError, "Cannot verify.*bundle"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
            recovery.assert_not_called()

    def test_missing_node_packages_are_refused_with_the_lookup_reason(self) -> None:
        # w41-host item 3: tools/build.cjs exits 3 when tools/node-packages.cjs finds no folder; the installer names
        # that cause and passes on the lookup's own words (missing packages, every folder looked in).
        reason = "Node packages not found in HERMES_NODE_MODULES. Looked in: X (missing esbuild)."
        with mock.patch.object(
            self.installer.subprocess, "run", return_value=subprocess.CompletedProcess([], 3, "", reason)
        ), mock.patch.object(self.installer, "_replay_recovery") as recovery:
            with self.assertRaises(self.installer.InstallError) as caught:
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
            recovery.assert_not_called()
        self.assertIn("cannot be verified without its Node packages; refusing to install", str(caught.exception))
        self.assertTrue(str(caught.exception).endswith("\n" + reason))
        self.assertFalse((self.hermes / "desktop-plugins" / "film-suite" / "plugin.js").exists())

    def test_node_fallback_takes_the_newest_hermes_node(self) -> None:
        # w41-host item 3: Hermes' pnpm switch (commit 7062229090) added node-26.12.1 next to node-26.7.0; numeric order, not text order.
        tools = self.base / "AppData/Local/hermes/tools"
        for version in ("26.7.0", "26.12.1", "9.99.0"):
            exe = tools / f"node-{version}-win32-x64" / "node.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("fixture executable", encoding="utf-8")
        with mock.patch.dict(os.environ, {"NODE_EXE": ""}), mock.patch.object(
            self.installer.shutil, "which", return_value=None
        ), mock.patch.object(self.installer.Path, "home", return_value=self.base), mock.patch.object(
            self.installer.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")
        ) as run, mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
        self.assertEqual(run.call_args.args[0][0], str(tools / "node-26.12.1-win32-x64" / "node.exe"))

    def test_node_fallback_verifies_the_checker(self) -> None:
        fallback = self.base / "AppData/Local/hermes/tools/node-26.7.0-win32-x64/node.exe"
        fallback.parent.mkdir(parents=True)
        fallback.write_text("fixture executable", encoding="utf-8")
        with mock.patch.dict(os.environ, {"NODE_EXE": ""}), mock.patch.object(
            self.installer.shutil, "which", return_value=None
        ), mock.patch.object(self.installer.Path, "home", return_value=self.base), mock.patch.object(
            self.installer.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")
        ) as run, mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertEqual(run.call_args.args[0], [str(fallback), str(self.build_script.resolve()), "--check"])
            self.assertEqual(run.call_args.kwargs["cwd"], str(self.repo))
            self.assertEqual(run.call_args.kwargs["timeout"], 60)

    # -- dry run ------------------------------------------------------------

    def test_dry_run_reports_both_surfaces_and_writes_nothing(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(
                repository_root=self.repo,
                hermes_home=self.hermes,
                dry_run=True,
            )
        self.assertTrue(result["dry_run"])
        surfaces = result["surfaces"]
        self.assertTrue(any("desktop" in str(s.get("source", "")) for s in surfaces))
        self.assertTrue(any("plugin_api" in str(s.get("source", "")) for s in surfaces))
        # No live files changed.
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertFalse(live.exists())

    def test_dry_run_reports_live_drift_without_failing(self) -> None:
        # A dry run must be safe to run anytime: live drift is reported, not
        # fatal (a real install refuses).
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text("locally modified\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(
                repository_root=self.repo,
                hermes_home=self.hermes,
                dry_run=True,
            )
        self.assertTrue(result["dry_run"])
        self.assertTrue(any("drifted" in item for item in result["drift"]))
        # The drift is a hard refusal only for a real install.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            with self.assertRaisesRegex(self.installer.InstallError, "drift"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_dry_run_without_head_is_still_safe(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value=None):
            result = self.installer.install_local(
                repository_root=self.repo,
                hermes_home=self.hermes,
                dry_run=True,
            )
        self.assertTrue(result["dry_run"])

    # -- HEAD / dirty / baseline gates --------------------------------------

    def test_no_head_is_hard_failure(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value=None):
            with self.assertRaisesRegex(self.installer.InstallError, "HEAD"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_dirty_git_state_is_refused(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"), mock.patch.object(
            self.installer, "_git_dirty", return_value=True
        ):
            with self.assertRaisesRegex(self.installer.InstallError, "dirty"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_wrong_plugin_id_is_refused(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            with self.assertRaisesRegex(self.installer.InstallError, "film-suite"):
                self.installer.install_local(
                    repository_root=self.repo,
                    hermes_home=self.hermes,
                    plugin_id="other-plugin",
                )

    def test_repository_mismatch_is_refused(self) -> None:
        # A file that the baseline records is missing from the repository.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.desktop_src.write_text("drifted source\n", encoding="utf-8")
            with self.assertRaisesRegex(self.installer.InstallError, "baseline|mismatch"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    # -- first install ------------------------------------------------------

    def test_first_install_adopts_matching_unowned_music_sources(self) -> None:
        for source, live in self.music_source_pairs:
            live.parent.mkdir(parents=True, exist_ok=True)
            live.write_bytes(source.read_bytes())

        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

        self.assertTrue(result["installed"])
        for source, live in self.music_source_pairs:
            self.assertEqual(live.read_bytes(), source.read_bytes())

    def test_first_install_rejects_mismatching_unowned_music_source(self) -> None:
        _, live = self.music_source_pairs[1]
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_bytes(b"unowned-music-analysis-drift\n")

        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            with self.assertRaisesRegex(self.installer.InstallError, "live music_analysis drifted"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_rollback_restores_newly_owned_music_sources(self) -> None:
        initial = {source: source.read_bytes() for source, _ in self.music_source_pairs}
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

        for source, _ in self.music_source_pairs:
            source.write_bytes(source.read_bytes().replace(b"-v1", b"-v2"))
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

        result = self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["rolled_back"])
        for source, live in self.music_source_pairs:
            self.assertEqual(live.read_bytes(), initial[source])

    def test_first_install_copies_both_surfaces_and_workflow(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["installed"])
        desktop_live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        backend_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "plugin_api.py"
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v" / "manifest.json"
        self.assertEqual(desktop_live.read_text(encoding="utf-8"), "desktop-surface-v1\n")
        self.assertEqual(backend_live.read_text(encoding="utf-8"), "backend-surface-v1\n")
        self.assertTrue(workflow_live.exists())
        # Install manifest exists in the local plugin, not in Hermes core.
        manifest = self.hermes / "plugins" / "film-suite" / "install-manifest.json"
        self.assertTrue(manifest.exists())
        data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["source_commit"], "abc123")

    def test_install_manifest_not_in_hermes_core(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        core_candidates = [
            self.hermes / "install-manifest.json",
            self.hermes / "plugin-data" / "film-suite" / "install-manifest.json",
        ]
        for candidate in core_candidates:
            self.assertFalse(candidate.exists())

    # -- live drift ---------------------------------------------------------

    def test_live_drift_from_baseline_is_refused(self) -> None:
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text("locally modified\n", encoding="utf-8")
        # Drift means the live file differs from the last recorded baseline
        # and there is no install manifest claiming a different source.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            with self.assertRaisesRegex(self.installer.InstallError, "drift|modified|mismatch"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_accept_live_drift_installs_over_drift_with_backup(self) -> None:
        # An explicit, user-reviewed acknowledgment (first install over an
        # older plugin version) proceeds — but still backs up the drifted
        # file before replacement and writes the manifest.
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text("old plugin version\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(
                repository_root=self.repo,
                hermes_home=self.hermes,
                accept_live_drift=True,
            )
        self.assertTrue(result["installed"])
        self.assertEqual(live.read_text(encoding="utf-8"), "desktop-surface-v1\n")
        backup_dir = self.hermes / "plugins" / "film-suite" / "backups"
        records = list(backup_dir.glob("install-backup-*.json"))
        self.assertTrue(records)
        manifest = self.hermes / "plugins" / "film-suite" / "install-manifest.json"
        self.assertTrue(manifest.exists())

    def test_live_matching_install_manifest_is_accepted(self) -> None:
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text("desktop-surface-v1\n", encoding="utf-8")
        manifest = self.hermes / "plugins" / "film-suite" / "install-manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            json.dumps({"source_commit": "abc123", "files": {"desktop": self.installer._sha256(live)}}),
            encoding="utf-8",
        )
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["installed"])

    # -- partial second-surface failure -------------------------------------

    def test_partial_failure_restores_every_surface(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            # First install lands both surfaces.
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        # Now the source drifts so the next install's second surface fails.
        self.desktop_src.write_text("desktop-surface-v2\n", encoding="utf-8")
        self.backend_src.write_text("backend-surface-v2\n", encoding="utf-8")

        def failing_copy(source: Path, destination: Path) -> None:
            if "plugin_api" in str(source):
                raise OSError("simulated copy failure on backend surface")
            return self.installer._atomic_copy(source, destination)

        with mock.patch.object(self.installer, "_git_head", return_value="def456"), mock.patch.object(
            self.installer, "_atomic_copy", side_effect=failing_copy
        ):
            with self.assertRaises(self.installer.InstallError):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        # The desktop surface was changed first then restored to v1.
        desktop_live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertEqual(desktop_live.read_text(encoding="utf-8"), "desktop-surface-v1\n")
        # The backend surface was never changed.
        backend_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "plugin_api.py"
        self.assertEqual(backend_live.read_text(encoding="utf-8"), "backend-surface-v1\n")

    # -- rollback -----------------------------------------------------------

    def test_rollback_restores_previous_copied_files(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.desktop_src.write_text("desktop-surface-v2\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        # Rollback restores v1.
        result = self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["rolled_back"])
        desktop_live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertEqual(desktop_live.read_text(encoding="utf-8"), "desktop-surface-v1\n")

    def test_rollback_reverts_install_manifest_so_next_install_works(self) -> None:
        # After rollback the install manifest must reflect the restored
        # (pre-install) hashes, otherwise the next install refuses with
        # "live drifted" even though the live files are exactly the
        # pre-install state.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.desktop_src.write_text("desktop-surface-v2\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        result = self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["rolled_back"])
        manifest_path = self.hermes / "plugins" / "film-suite" / "install-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        desktop_live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertEqual(manifest["files"]["desktop"], self.installer._sha256(desktop_live))
        # A subsequent install over the restored state succeeds.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["installed"])

    def test_workflow_drift_is_refused_on_reinstall(self) -> None:
        # User edits to an installed workflow file must be refused, not
        # silently overwritten (the workflow surface is drift-protected too).
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        workflow_live = (
            self.hermes
            / "plugins"
            / "film-suite"
            / "dashboard"
            / "workflows"
            / "minimax-h3-t2v"
            / "manifest.json"
        )
        workflow_live.write_text('{"user": "edited"}\n', encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            with self.assertRaisesRegex(self.installer.InstallError, "drift"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_rollback_after_first_install_removes_workflow_directory(self) -> None:
        # The most common scenario: first install on a fresh machine.  The
        # backup records the workflow dir as non-existent; rollback must
        # remove the directory the install created (not fail on unlink).
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v"
        self.assertTrue(workflow_live.exists())
        result = self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertTrue(result["rolled_back"])
        self.assertFalse(workflow_live.exists())

    def test_rollback_blob_names_have_no_colon(self) -> None:
        # Workflow labels contain a colon (workflow:minimax-h3-t2v); on
        # Windows that writes an NTFS Alternate Data Stream.  Blob names must
        # be colon-free so backups survive copy/move/zip.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        backup_dir = self.hermes / "plugins" / "film-suite" / "backups"
        for blob in backup_dir.rglob("*.bak"):
            self.assertNotIn(":", blob.name)

    def test_manifest_write_failure_restores_surfaces(self) -> None:
        # The manifest write is part of the transaction: if it fails, every
        # changed surface is restored and no partial install is left.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"), mock.patch.object(
            self.installer, "_write_install_manifest", side_effect=OSError("disk full")
        ):
            with self.assertRaisesRegex(self.installer.InstallError, "restored"):
                self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        desktop_live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertFalse(desktop_live.exists())
        backend_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "plugin_api.py"
        self.assertFalse(backend_live.exists())
        manifest = self.hermes / "plugins" / "film-suite" / "install-manifest.json"
        self.assertFalse(manifest.exists())

    def test_rollback_prunes_newly_added_workflow_files(self) -> None:
        # An upgrade adds a new file to the workflow surface; rollback must
        # remove it (it was not present in the pre-install inventory) while
        # preserving the pre-install files themselves.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        new_license = self.repo / "workflows" / "minimax-h3-t2v" / "NEW-NOTICE.txt"
        new_license.write_text("added in v2\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v"
        self.assertTrue((workflow_live / "NEW-NOTICE.txt").exists())
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertFalse((workflow_live / "NEW-NOTICE.txt").exists())
        # The v1 manifest (pre-install content) survives the rollback — the
        # directory_root marker must never rmtree the whole surface.
        self.assertTrue((workflow_live / "manifest.json").exists())

    def test_rollback_of_upgrade_preserves_workflow_directory(self) -> None:
        # Upgrade then rollback must restore the pre-install workflow files,
        # not delete the whole directory surface.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.desktop_src.write_text("desktop-surface-v2\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="def456"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v"
        self.assertTrue((workflow_live / "manifest.json").exists())
        manifest = json.loads((workflow_live / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("schema"), "studio.workflow-manifest/1")

    def test_backup_records_survive_same_second_installs(self) -> None:
        # Second-resolution timestamps destroyed backup history on rapid
        # reinstalls; the monotonic suffix must keep every record.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        backup_dir = self.hermes / "plugins" / "film-suite" / "backups"
        records = list(backup_dir.glob("install-backup-*.json"))
        self.assertGreaterEqual(len(records), 2)

    # -- BCK-247 / BCK-248: a bounded backup folder, and a rollback record that names what it restored --------

    def _install(self, head: str, text: str, **kwargs):
        # The first install into an empty home must match the baseline (the v1 bytes); later ones may differ.
        first = not (self.hermes / "plugins" / "film-suite" / "install-manifest.json").exists()
        self.desktop_src.write_text("desktop-surface-v1\n" if first else text, encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value=head):
            return self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, **kwargs)

    def _backups(self) -> tuple[list[str], list[str]]:
        folder = self.hermes / "plugins" / "film-suite" / "backups"
        records = sorted(p.name for p in folder.glob("install-backup-*.json"))
        dirs = sorted(p.name for p in folder.iterdir() if p.is_dir())
        return records, dirs

    def test_bck247_the_backup_folder_keeps_only_the_newest_installs(self) -> None:
        keep = self.installer.DEFAULT_KEEP_BACKUPS
        self.assertGreaterEqual(keep, 2)
        for n in range(keep + 2):
            self._install(f"{n:040x}", f"desktop-surface-{n}\n")
        records, dirs = self._backups()
        self.assertEqual(len(records), keep, records)
        self.assertEqual(len(dirs), keep, dirs)  # every blob folder belongs to a kept record, none is left behind
        kept = [json.loads((self.hermes / "plugins" / "film-suite" / "backups" / r).read_text(encoding="utf-8")) for r in records]
        self.assertEqual(sorted(record["blob_dir"].rsplit("/", 1)[-1] for record in kept), dirs)
        # a dry run says what the next install would remove, and removes nothing
        with mock.patch.object(self.installer, "_git_head", return_value="e" * 40):
            plan = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=True)
        self.assertEqual(plan["backups"], {"kept": keep, "would_remove": 1, "finished_transactions": 0}, plan["backups"])
        self.assertEqual(self._backups(), (records, dirs))
        # the newest one restores: back to the install before the last one
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        live = self.hermes / "desktop-plugins" / "film-suite" / "plugin.js"
        self.assertEqual(live.read_text(encoding="utf-8"), f"desktop-surface-{keep}\n")

    def test_bck247_the_number_kept_is_a_setting(self) -> None:
        for n in range(4):
            self._install(f"{n:040x}", f"desktop-surface-{n}\n", keep_backups=1)
        records, dirs = self._backups()
        self.assertEqual((len(records), len(dirs)), (1, 1), (records, dirs))
        with self.assertRaisesRegex(self.installer.InstallError, "keep"):
            self._install("f" * 40, "x\n", keep_backups=0)
        with mock.patch.dict(os.environ, {self.installer.KEEP_BACKUPS_VARIABLE: "3"}):
            self.assertEqual(self.installer.keep_backups_setting(), 3)
            self.assertEqual(self.installer.keep_backups_setting(2), 2)  # the argument wins over the variable
        with mock.patch.dict(os.environ, {self.installer.KEEP_BACKUPS_VARIABLE: "many"}):
            with self.assertRaisesRegex(self.installer.InstallError, "1 to 1000"):
                self.installer.keep_backups_setting()

    def test_bck247_pruning_leaves_files_the_installer_did_not_write(self) -> None:
        folder = self.hermes / "plugins" / "film-suite" / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "notes-of-the-artist.txt").write_text("mine\n", encoding="utf-8")
        (folder / "own-folder").mkdir()
        for n in range(self.installer.DEFAULT_KEEP_BACKUPS + 2):
            self._install(f"{n:040x}", f"desktop-surface-{n}\n")
        self.assertTrue((folder / "notes-of-the-artist.txt").is_file())
        self.assertTrue((folder / "own-folder").is_dir())

    def test_bck248_a_rollback_record_names_the_version_it_went_back_to(self) -> None:
        old, new = "1" * 40, "2" * 40
        self._install(old, "desktop-surface-old\n")
        self._install(new, "desktop-surface-new\n")
        result = self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        manifest = json.loads((self.hermes / "plugins" / "film-suite" / "install-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source_commit"], old, manifest)
        self.assertEqual(manifest["rolled_back_from_commit"], new, manifest)
        self.assertEqual(result["source_commit"], old)
        self.assertEqual(result["rolled_back_from_commit"], new)
        # the same rollback again restores the same install and still names it
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        manifest = json.loads((self.hermes / "plugins" / "film-suite" / "install-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["source_commit"], manifest["rolled_back_from_commit"]), (old, old), manifest)

    def test_bck248_a_record_without_the_commit_before_it_names_none_rather_than_the_newer_one(self) -> None:
        self._install("1" * 40, "desktop-surface-old\n")
        self._install("2" * 40, "desktop-surface-new\n")
        folder = self.hermes / "plugins" / "film-suite" / "backups"
        newest = sorted(folder.glob("install-backup-*.json"))[-1]
        record = json.loads(newest.read_text(encoding="utf-8"))
        record.pop("previous_source_commit", None)  # a record written by an installer before this change
        newest.write_text(json.dumps(record), encoding="utf-8")
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)
        manifest = json.loads((self.hermes / "plugins" / "film-suite" / "install-manifest.json").read_text(encoding="utf-8"))
        self.assertNotEqual(manifest["source_commit"], "2" * 40, manifest)
        self.assertIsNone(manifest["source_commit"], manifest)

    def test_rollback_preserves_unrelated_dashboard_files(self) -> None:
        # The real backend dashboard holds files the installer never touches
        # (an old plugin_api .bak, a stray manifest.json, __pycache__).
        # Rollback must never delete them — the prune pass must be scoped to
        # directory surfaces the install actually wrote.  Note: music_analysis.py
        # and known-recordings.v1.json are now installer-OWNED sources (Task 2),
        # so they are deliberately excluded here; their ownership behaviour is
        # covered by the owned-source adoption/rollback tests.
        backend_dashboard = self.hermes / "plugins" / "film-suite" / "dashboard"
        backend_dashboard.mkdir(parents=True, exist_ok=True)
        unrelated = {
            "manifest.json": '{"name": "film-suite"}\n',
            "plugin_api.py.pre-save-destination-20260801-161051.bak": "old backup bytes",
        }
        for name, content in unrelated.items():
            (backend_dashboard / name).write_text(content, encoding="utf-8")
        cache_dir = backend_dashboard / "__pycache__"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "plugin_api.cpython-311.pyc").write_bytes(b"pyc-bytes")

        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)

        for name, content in unrelated.items():
            self.assertTrue(
                (backend_dashboard / name).exists(),
                f"rollback deleted unrelated file: {name}",
            )
        self.assertTrue((cache_dir / "plugin_api.cpython-311.pyc").exists())
        # The workflow directory surface (created by the install) IS removed.
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows"
        self.assertFalse((workflow_live / "minimax-h3-t2v").exists())

    def test_rollback_with_corrupt_backup_is_refused(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        backup_dir = self.hermes / "plugins" / "film-suite" / "backups"
        backups = list(backup_dir.glob("*.json"))
        self.assertTrue(backups)
        # Corrupt the recorded backup hash so validation fails.
        record = json.loads(backups[0].read_text(encoding="utf-8"))
        record["files"]["desktop"] = "0" * 64
        backups[0].write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(self.installer.InstallError, "corrupt|backup"):
            self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)

    def test_rollback_record_missing_path_is_refused_cleanly(self) -> None:
        # A backup record whose file entry lacks "path" must raise a clean
        # InstallError, not an uncaught TypeError.
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        backup_dir = self.hermes / "plugins" / "film-suite" / "backups"
        backups = list(backup_dir.glob("*.json"))
        self.assertTrue(backups)
        record = json.loads(backups[0].read_text(encoding="utf-8"))
        record["files"]["desktop"] = {"blob": None, "sha256": None, "surface_kind": "file"}
        backups[0].write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(self.installer.InstallError, "no path"):
            self.installer.rollback_local(repository_root=self.repo, hermes_home=self.hermes)

    # -- workflow omission and plugin-data preservation ---------------------

    def test_workflow_omission_skips_workflow_copy(self) -> None:
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(
                repository_root=self.repo,
                hermes_home=self.hermes,
                include_workflows=False,
            )
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v"
        self.assertFalse(workflow_live.exists())
        self.assertTrue(result["installed"])

    def test_license_notice_installed_with_workflow(self) -> None:
        # The approved workflow directory carries a license notice the plan
        # requires to be installed alongside the manifest/API/editor files.
        license_src = self.repo / "workflows" / "minimax-h3-t2v" / "COMFYUI-WORKFLOW-TEMPLATES-LICENSE.txt"
        license_src.write_text("MIT-style license text\n", encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        workflow_live = self.hermes / "plugins" / "film-suite" / "dashboard" / "workflows" / "minimax-h3-t2v"
        self.assertTrue((workflow_live / "COMFYUI-WORKFLOW-TEMPLATES-LICENSE.txt").exists())
        self.assertEqual(
            (workflow_live / "COMFYUI-WORKFLOW-TEMPLATES-LICENSE.txt").read_text(encoding="utf-8"),
            "MIT-style license text\n",
        )
        self.assertTrue(result["installed"])

    def test_backend_package_copied_to_dashboard(self) -> None:
        # The backend Python package (generation/) must be installed into the
        # dashboard so plugin_api.py can import it via the collision-safe
        # loader.
        pkg_dir = self.repo / "backend" / "film-suite" / "dashboard" / "generation"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("GENERATION_PACKAGE_V1\n", encoding="utf-8")
        (pkg_dir / "contract.py").write_text("CONTRACT_V1\n", encoding="utf-8")
        baseline = json.loads(self.baseline_path.read_text(encoding="utf-8"))
        generation_files = {
            str(path.relative_to(pkg_dir)).replace("\\", "/"): self.installer._sha256(path)
            for path in sorted(pkg_dir.rglob("*"))
            if path.is_file()
        }
        baseline.setdefault("packages", {})["generation"] = {
            "repository_directory": "backend/film-suite/dashboard/generation",
            "files": generation_files,
        }
        self.baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            result = self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        live_pkg = self.hermes / "plugins" / "film-suite" / "dashboard" / "generation"
        self.assertTrue((live_pkg / "__init__.py").exists())
        self.assertEqual(
            (live_pkg / "__init__.py").read_text(encoding="utf-8"),
            "GENERATION_PACKAGE_V1\n",
        )
        self.assertEqual((live_pkg / "contract.py").read_text(encoding="utf-8"), "CONTRACT_V1\n")
        self.assertTrue(result["installed"])

    def test_sha256_dir_ignores_pycache(self) -> None:
        # Python bytecode caches are runtime artifacts of importing the
        # installed package; they must not count toward the drift hash.
        pkg_dir = self.base / "pkg"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "module.py").write_text("SOURCE\n", encoding="utf-8")
        cache_dir = pkg_dir / "__pycache__"
        cache_dir.mkdir(parents=True)
        (cache_dir / "module.cpython-311.pyc").write_bytes(b"pyc-bytes")
        before = self.installer._sha256_dir(pkg_dir)
        # Re-importing regenerates bytecode; the hash must not change.
        (cache_dir / "module.cpython-311.pyc").write_bytes(b"different-pyc-bytes")
        after = self.installer._sha256_dir(pkg_dir)
        self.assertEqual(before, after)

    def test_plugin_data_and_cache_preserved(self) -> None:
        plugin_data = self.hermes / "plugin-data" / "film-suite" / "state.json"
        plugin_data.parent.mkdir(parents=True, exist_ok=True)
        plugin_data.write_text('{"user": "state"}\n', encoding="utf-8")
        cache_file = self.hermes / "cache" / "film-suite" / "staged.mp4"
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(b"cache-bytes")
        with mock.patch.object(self.installer, "_git_head", return_value="abc123"):
            self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes)
        self.assertEqual(plugin_data.read_text(encoding="utf-8"), '{"user": "state"}\n')
        self.assertEqual(cache_file.read_bytes(), b"cache-bytes")

    def test_legacy_pending_recovery_refuses_both_install_and_dry_run_without_writes(self) -> None:
        marker = self.hermes / 'plugins' / 'flux3-console' / 'backups' / 'install-recovery.json'
        marker.parent.mkdir(parents=True)
        marker.write_bytes(b'legacy transaction authority must not be rewritten')
        original = {str(p.relative_to(self.hermes)): p.read_bytes() for p in self.hermes.rglob('*') if p.is_file()}
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), mock.patch.object(self.installer, '_git_head', return_value='f6-test'), mock.patch.object(self.installer, '_git_dirty', return_value=False):
                with self.assertRaisesRegex(self.installer.InstallError, 'legacy.*recovery'):
                    self.installer.install_local(repository_root=self.repo, hermes_home=self.hermes, dry_run=dry_run)
            self.assertEqual({str(p.relative_to(self.hermes)): p.read_bytes() for p in self.hermes.rglob('*') if p.is_file()}, original)

    def test_refresh_baseline_records_current_hashes(self) -> None:
        verify = importlib.util.spec_from_file_location(
            "verify_baseline_probe", repository_root() / "scripts" / "verify-baseline.py"
        )
        if verify is None or verify.loader is None:
            self.fail("could not load verify-baseline.py")
        module = importlib.util.module_from_spec(verify)
        sys.modules[verify.name] = module
        verify.loader.exec_module(module)
        # The baseline records v1; the repo source drifts to v2 (a legit new
        # commit).  Refresh must pick up the new hash.
        self.desktop_src.write_text("desktop-surface-v2\n", encoding="utf-8")
        refreshed = module.refresh_baseline(
            repository_root=self.repo,
            baseline_path=self.baseline_path,
            captured_at="2026-08-05",
        )
        expected = self.installer._sha256(self.desktop_src)
        self.assertEqual(refreshed["sources"]["desktop"]["sha256"], expected)
        # Refreshed baseline verifies clean against the current repo.
        module.verify_baseline(repository_root=self.repo, baseline_path=self.baseline_path)


if __name__ == "__main__":
    unittest.main()
