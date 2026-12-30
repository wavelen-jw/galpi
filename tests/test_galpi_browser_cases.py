import os
from subprocess import CompletedProcess
from unittest import TestCase, mock

from scripts import galpi_browser_cases as cases


class BrowserCasesTest(TestCase):
    @mock.patch.dict(os.environ, {"CHECK_OTHER": "1", "BASH_ENV": "ignored", "ENV": "ignored", "GALPI_QA_SUPERVISED": "1"})
    @mock.patch.object(cases.subprocess, "run")
    def test_each_case_isolated(self, invoke):
        invoke.side_effect = [
            CompletedProcess([], 0, stdout=cases.CASES[name][1] + "\n")
            for name in ("auth", "default")
        ]
        code, results = cases.run(["auth", "default"])
        self.assertEqual(code, 0)
        self.assertEqual([r["status"] for r in results], ["passed", "passed"])
        self.assertEqual(invoke.call_count, 2)
        for call, flag in zip(invoke.call_args_list, ["CHECK_EMAIL_PASSWORD", None]):
            self.assertIn("scripts/isolated_postgres.sh", call.args[0])
            self.assertEqual(call.kwargs["cwd"], cases.ROOT)
            env = call.kwargs["env"]
            self.assertNotIn("GALPI_QA_SUPERVISED", env)
            self.assertFalse({"BASH_ENV", "ENV"}.intersection(env))
            self.assertTrue(os.path.isabs(call.args[0][0]))
            self.assertEqual([k for k in env if k.startswith("CHECK_")], [flag] if flag else [])

    @mock.patch.object(cases.subprocess, "run")
    def test_early_return_failure_and_deferral(self, invoke):
        for rc, status, expected in [(0, "failed", 1), (1, "failed", 1), (75, "deferred", 75)]:
            with self.subTest(rc=rc):
                invoke.reset_mock()
                out = cases.CASES["selection" if rc else "auth"][1]
                invoke.return_value = CompletedProcess([], rc, stdout=out + "\n")
                code, results = cases.run(["selection", "auth"])
                self.assertEqual(code, expected)
                self.assertEqual([r["status"] for r in results], [status, "skipped"])
                invoke.assert_called_once()
