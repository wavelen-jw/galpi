import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts.ci_scope import docs_only


class ScopeTest(unittest.TestCase):
    def test_changes(self):
        with TemporaryDirectory() as tmp:
            old = Path.cwd()
            try:
                os.chdir(tmp)
                self.check_paths(Path(tmp))
            finally:
                os.chdir(old)

    def check_paths(self, root):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                            *args], text=True).strip()

        def commit():
            git("add", "-A")
            git("commit", "-qm", "test")
            return git("rev-parse", "HEAD")

        git("init", "-q")
        code = root / "module.py"
        code.write_text("# app")
        base = commit()
        (root / "README.md").write_text("example")
        doc = commit()
        self.assertTrue(docs_only(base, doc))
        for unknown in ("", "0"*40, "f"*40, "--help", doc):
            self.assertFalse(docs_only(unknown, doc))
        (root / "docs").mkdir()
        code.rename(root / "docs/INSTALL.md")
        renamed = commit()
        self.assertFalse(docs_only(doc, renamed))
        (root / "SKILL.md").write_text("guide")
        (root / "README.md").write_text("updated")
        self.assertFalse(docs_only(renamed, commit()))
