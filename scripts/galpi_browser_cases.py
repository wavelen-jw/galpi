"""Run selected Chrome checks serially, each with a new browser and PostgreSQL.

From a built checkout run
    .venv/bin/python -m scripts.galpi_browser_cases auth editor-return --report output/qa/cases.json
The existing smoke module and its CHECK_* entry points remain independently usable.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __package__:
    from .qa_tools import qa_tool
else:
    from qa_tools import qa_tool

ROOT = Path(__file__).resolve().parents[1]
# The smoke module has successful early returns. Check for the intended branch's
# completion marker as well as its exit status, never just a generic PASS line.
CASES = {
    "mobile-preload": ("CHECK_MOBILE_PRELOAD", "PASS delayed mobile preload and cancellation"),
    "auth": ("CHECK_EMAIL_PASSWORD", "PASS email-only signup"),
    "local-id": ("CHECK_LOCAL_ID", "PASS local ID desktop signup"),
    "institution": ("CHECK_INSTITUTION", "PASS institution login refusal"),
    "attachments": ("CHECK_ATTACHMENT_RETURN", "PASS preference cancellation and account focus"),
    "editor-return": ("CHECK_EDITOR_RETURN", "PASS editor-bound draft recovery"),
    "composer-return": ("CHECK_COMPOSER_RETURN", "PASS draft skill, explicit model preference"),
    "selection": ("CHECK_SAVED_SELECTION", "PASS layouts, both selection actions"),
    "selection-stages": ("CHECK_SELECTION_STAGES", "PASS selected edits before save"),
    "memo-edit": ("CHECK_MEMO_EDIT", "PASS personal memo creation"),
    "download-edit": ("CHECK_DOWNLOAD_EDIT", "PASS typing during download cleanup"),
    "press-fields": ("CHECK_PRESS_FIELDS", "PASS press headline, subheading, duplicate cleanup and HWPX export"),
    "market": ("CHECK_TOOL_FLOW", "PASS quick skill search, market handoff"),
    "weekly-merge": ("CHECK_WEEKLY_MERGE", "PASS local HWPX plugin merge"),
    "personal-skills": ("CHECK_PERSONAL_SKILLS", "PASS back from Onedit to original studio"),
    "writing": ("CHECK_WRITING_FLOW", "PASS press-release template opens and saves"),
    "turn-navigation": ("CHECK_TURN_NAVIGATION", "PASS turn navigation"),
    "default": (None, "PASS mobile opening during preload"),
}


def run(cases):
    results = []
    code = 0
    for name in cases:
        flag, marker = CASES[name]
        result = dict(case=name, flag=flag)
        results.append(result)
        if code:
            result.update(status="skipped", reason="previous case did not pass")
            continue
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CHECK_") and k not in {"GALPI_QA_SUPERVISED", "BASH_ENV", "ENV"}}
        if flag:
            env[flag] = "1"
        print(f"Running {name}", file=sys.stderr, flush=True)
        start = time.monotonic()
        check = subprocess.run(
            [qa_tool("bash"), "scripts/isolated_postgres.sh", ".venv/bin/python", "-u",
             "-m", "scripts.galpi_browser_smoke"],
            cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
        )
        elapsed = round(time.monotonic() - start, 2)
        print(check.stdout, file=sys.stderr, end="", flush=True)
        result.update(seconds=elapsed, exit_code=check.returncode)
        if check.returncode == 75:
            code = 75
            result.update(status="deferred", reason="QA resource guard")
        elif check.returncode:
            code = 1
            result.update(status="failed", reason="smoke process failed")
        elif not any(line.startswith(marker) for line in check.stdout.splitlines()):
            code = 1
            result.update(status="failed", reason=f"missing marker {marker}")
        else:
            result.update(status="passed")
    return code, results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", choices=CASES, nargs="+")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    code, results = run(args.cases)
    report = json.dumps(results, indent=2, ensure_ascii=False)
    print(report)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
