"""Synthetic offline and mocked-download checks. No editor installation required."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts.form_lab import bundle


class RuntimeTest(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.source = folder / "transfer"
        self.source.mkdir()
        self.cache = folder / "cache"
        self.enterContext(patch.object(bundle, "VENDOR", self.cache))
        self.download = self.enterContext(patch.object(bundle, "urlopen", side_effect=AssertionError("network")))
        lock = deepcopy(bundle.LOCK)
        self.files = {name: name.encode() for name in bundle.PINNED}
        for pin in lock["packages"].values():
            pin["sha256"] = sha256(self.files[pin["file_name"]]).hexdigest()
        self.upstream = {key: dict(data, depends=[]) for key, data in lock["packages"].items()}
        self.files["pyodide-lock.json"] = self.lockfile()
        self.enterContext(patch.object(bundle, "LOCK", lock))
        self.enterContext(patch.object(bundle, "PINNED",
                                      {k: sha256(v).hexdigest() for k, v in self.files.items()}))
        for name, data in self.files.items():
            (self.source / name).write_bytes(data)

    def lockfile(self):
        return json.dumps({"packages": self.upstream}).encode()

    def test_no_implicit_download_and_allowlisted_transfer(self):
        with self.assertRaisesRegex(SystemExit, "forms-runtime-install"):
            bundle.runtime()
        self.assertFalse(self.cache.exists())
        (self.source / "unrelated").write_text("unrelated")
        bundle.prepare(self.source)
        self.assertEqual({p.name for p in self.cache.iterdir()}, set(self.files))
        self.assertEqual(set(bundle.runtime()), set(self.files))
        self.download.assert_not_called()

    def test_corrupt_wheel_cannot_replace_installed_runtime(self):
        bundle.prepare(self.source)
        name = bundle.LOCK["packages"]["pillow"]["file_name"]
        (self.source / name).write_bytes(b"incomplete")
        with self.assertRaisesRegex(SystemExit, "pillow"):
            bundle.prepare(self.source)
        self.assertEqual(bundle.runtime()[name].read_bytes(), self.files[name])
        (self.cache / name).write_bytes(b"changed")
        with self.assertRaisesRegex(SystemExit, "pillow"):
            bundle.runtime()

    def test_locked_wheel_must_match_upstream_even_if_lock_hash_is_updated(self):
        for change in ({"depends": ["additional"]}, {"sha256": "0" * 64}, {"file_name": "elsewhere.whl"}):
            with self.subTest(change=change):
                self.upstream["lxml"] = {**bundle.LOCK["packages"]["lxml"], "depends": [], **change}
                data = self.lockfile()
                bundle.PINNED["pyodide-lock.json"] = sha256(data).hexdigest()
                (self.source / "pyodide-lock.json").write_bytes(data)
                with self.assertRaisesRegex(SystemExit, "lxml"):
                    bundle.prepare(self.source)
                self.assertFalse(self.cache.exists())

    def test_explicit_preparation_rejects_hash_mismatch_before_installing(self):
        self.download.side_effect = lambda url, timeout: BytesIO(b"changed")
        with self.assertRaisesRegex(SystemExit, "Invalid runtime download"):
            bundle.prepare()
        self.assertFalse(self.cache.exists())

    def test_explicit_preparation_and_reuse(self):
        def artifact(url, timeout):
            self.assertTrue(url.startswith(bundle.SOURCE))
            return BytesIO(self.files[url.removeprefix(bundle.SOURCE)])

        self.download.side_effect = artifact
        bundle.prepare()
        self.assertEqual(self.download.call_count, 7)
        bundle.prepare()
        self.assertEqual(self.download.call_count, 7)
        self.assertEqual(set(bundle.runtime()), set(self.files))

    def test_built_worker_and_runtime_are_checked(self):
        self.cache.mkdir()
        (self.cache / "index.html").write_text("<html></html>")
        stage = self.cache / "local" / "test"
        stage.parent.mkdir()
        self.source.rename(stage)
        for name, data in self.files.items():
            if name.endswith(bundle.COMPRESSED):
                (stage / (name + ".gz")).write_bytes(gzip.compress(data))
        with patch.object(bundle, "archive", return_value=b"unit-test"):
            (stage / "forms.zip").write_bytes(b"unit-test")
            bundle.check_distribution(self.cache)
            (stage / "pyodide.asm.wasm.gz").write_bytes(gzip.compress(b"changed"))
            with self.assertRaisesRegex(SystemExit, "Invalid compressed"):
                bundle.check_distribution(self.cache)
            (stage / "pyodide.asm.wasm").write_bytes(b"changed")
            with self.assertRaisesRegex(SystemExit, "pyodide.asm.wasm"):
                bundle.check_distribution(self.cache)


class InstallationTest(TestCase):
    def test_fresh_and_upgrade_schema_match(self):
        ddl = (bundle.ROOT / "scripts/galpi_forms_upgrade.sql").read_text().strip()
        self.assertTrue(ddl.startswith("BEGIN;") and ddl.endswith("COMMIT;"))
        self.assertIn(ddl.split("END $scope$;", 1)[1].removesuffix("COMMIT;").strip(),
                      (bundle.ROOT / "galpi/postgres.sql").read_text())

    def test_candidate_requires_reachable_correct_editor_and_worker(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        assets = root / "assets"
        assets.mkdir(parents=True)
        engine = {"js": "engine-rhwp.js", "wasm": "engine-rhwp_bg.wasm"}
        entry = assets / "index-v1.js"
        worker = assets / "worker-v1.js"
        (root / "index.html").write_text("assets/index-v1.js assets/index-v1.css")
        (assets / "index-v1.css").write_text("html{}")
        (assets / "submissionEditor-v1.js").write_text("editor")
        entry.write_text("submissionEditor-v1.js worker-v1.js")
        with self.assertRaisesRegex(SystemExit, "Missing"):
            bundle.check_entry(root, "stamp", engine)
        worker.write_text("stamp engine-rhwp.js engine-rhwp_bg.wasm")
        bundle.check_entry(root, "stamp", engine)
        for missing in ("stamp", *engine.values()):
            data = worker.read_text()
            worker.write_text(data.replace(missing, "old"))
            with self.assertRaisesRegex(SystemExit, "mismatch"):
                bundle.check_entry(root, "stamp", engine)
            worker.write_text(data)
        entry.write_text("submissionEditor-v1.js")
        with self.assertRaisesRegex(SystemExit, "Unlinked"):
            bundle.check_entry(root, "stamp", engine)
