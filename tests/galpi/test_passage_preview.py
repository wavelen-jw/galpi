"""A search preview keeps the original block address and local character offsets."""
import json

import pytest

from galpi.backend.materials import model_passage


@pytest.mark.parametrize("focus,start", [(None, 0), (1, 0), (6, 4), (9, 6), (100, 6)])
def test_preview_clamps_to_original_and_hides_focus(focus, start):
    row = dict(source="D", n=4, loc="page 2", ref="S1", body="0123456789", structure="{}")
    if focus is not None:
        row["_focus"] = focus
    hit = model_passage(row, preview=4)
    assert hit["span"] == [start, start + 4, 10]
    assert hit["body"] == row["body"][start:start + 4]
    assert hit["preview"] and "_focus" not in hit
    for width in (None, 10, 20):
        assert model_passage(row, preview=width) == dict(
            source="D", n=4, loc="page 2", ref="S1", body=row["body"]
        )


def test_preview_rebases_marks_and_review_parts_at_both_edges():
    meta = dict(notes=[
        dict(start=3, end=6, memo=1),
        dict(start=9, end=13, memo=2, paragraph=3),
    ])
    row = dict(body="01234🙂56789ABCD", structure=json.dumps(meta), _focus=8,
               marks=[dict(kind="underline", start=a, end=b)
                      for a, b in [(0, 1), (2, 7), (8, 10), (11, 14)]])
    hit = model_passage(row, preview=7)
    assert hit["span"] == [5, 12, 15]
    assert hit["parts"] == [
        dict(kind="review_comment", text="🙂", memo=1),
        dict(kind="body", text="567"),
        dict(kind="review_comment", text="89A", memo=2, paragraph=3),
    ]
    assert hit["marks"] == [dict(kind="underline", start=a, end=b)
                            for a, b in [(0, 2), (3, 5), (6, 7)]]
    assert "body" not in hit and "_focus" not in hit
    # A repeated projection at a narrower width starts from the original.
    smaller = model_passage(row, preview=1)
    assert smaller["span"] == [8, 9, 15] and smaller["body"] == "7"
    assert "parts" not in smaller
    assert smaller["marks"] == [dict(kind="underline", start=0, end=1)]
    full = model_passage(row)
    assert "".join(p["text"] for p in full["parts"]) == row["body"]
    assert full["marks"] == row["marks"] and "_focus" not in full


def test_citation_separates_review_text_and_hides_uncertain_boundaries():
    from galpi.backend.materials import passage_row

    row = dict(body="교육은 99명38명", structure=json.dumps(dict(notes=[dict(start=4, end=7, memo=1)])))
    assert passage_row(row, include_structure=False) == dict(body="교육은 38명")
    assert passage_row(row, include_structure=False, review_details=True) == dict(
        body="교육은 38명", reviewComments=["99명"])
    for notes in ("unknown", [dict(start=4, end=77)]):
        row["structure"] = json.dumps(dict(notes=notes))
        assert passage_row(row, include_structure=False, review_details=True) == dict(
            body="", reviewUnknown=True)
