from pathlib import Path
import pytest
from scripts.image_guard import REVIEW, SANDBOX, inspect_file


@pytest.mark.parametrize("pattern", list(REVIEW))
def test_added_component_reopens_review(pattern):
    path = Path("usr/lib") / pattern.replace("*", "")
    assert inspect_file(path, 0o755) == set(REVIEW[pattern])


def test_privilege_allowance_is_exact():
    assert not inspect_file(Path(SANDBOX), 0o4755)
    assert not inspect_file(Path("usr/bin/mount"), 0o755)
    for path in ("usr/bin/mount", "opt/chrome-sandbox", "app/tool"):
        for mode in (0o2755, 0o4755):
            assert "unexpected-setid" in inspect_file(Path(path), mode)
    assert len(set().union(*REVIEW.values())) == 13
