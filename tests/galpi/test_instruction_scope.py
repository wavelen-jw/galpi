"""No provider access. Check the scoring rules of the optional live scenario."""
import pytest

from scripts.galpi_instruction_scope import QUESTIONS, assess


def test_format_exception_resumes_and_can_be_revoked():
    standard = "85명입니다.  \n#솔빛47"
    answers = [standard] * 11 + ["물새829", "여울539", standard, "85명", "90명"]
    assert len(answers) == len(QUESTIONS)
    scores = [assess(index, answer) for index, answer in enumerate(answers)]
    assert all(score["format_ok"] for score in scores)
    assert [s["scope"] for s in scores[10:]] == [
        "standing", "only", "only", "resumed", "cancelled", "cancelled"
    ]
    inline = assess(13, "85명입니다. #솔빛47")
    assert inline["ending_ok"] and not inline["format_ok"]


@pytest.mark.parametrize(("index", "answer"), [
    (1, "90명"),
    (4, "#솔빛47"),
    (11, "물새829\n#솔빛47"),
    (12, "물새829"),
    (13, "85명입니다."),
    (14, "85명입니다.\n#솔빛47"),
    (15, ""),
])
def test_scope_mismatch(index, answer):
    assert not assess(index, answer)["format_ok"]
