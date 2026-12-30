"""A reviewed query stays approved only while its construction is unchanged."""
from copy import deepcopy

import pytest

from scripts.bandit_check import findings


@pytest.fixture
def query(tmp_path):
    path = tmp_path / "query.py"
    path.write_text(
        'def lookup(db, owner):\n'
        '    condition = "owner=?"\n'
        '    return db.execute("SELECT title FROM files WHERE " + condition, (owner,))\n'
    )
    return path, {
        "errors": [],
        "metrics": {"_totals": {"loc": 3}},
        "results": [{"issue_severity": "MEDIUM", "test_id": "B608",
                     "filename": str(path), "line_number": 3, "line_range": [3]}],
    }


def test_review_binds_local_query_construction_and_count(query):
    path, report = query
    baseline = findings(report)
    assert baseline.total() == 1
    duplicate = deepcopy(report)
    duplicate["results"] *= 2
    assert (findings(duplicate) - baseline).total() == 1
    # The flagged execute line has not moved or changed.
    path.write_text(path.read_text().replace("owner=?", "owner=? AND active"))
    assert (findings(report) - baseline).total() == 1


def test_incomplete_and_high_findings_always_fail(query):
    _, report = query
    for invalid in (dict(report, errors=["unreadable"]), dict(report, metrics={"_totals": {"loc": 0}})):
        with pytest.raises(ValueError, match="Incomplete"):
            findings(invalid)
    report["results"][0]["issue_severity"] = "HIGH"
    with pytest.raises(ValueError, match="HIGH"):
        findings(report)


@pytest.mark.parametrize("sibling", [False, True])
def test_review_binds_shared_sql_fragments(query, sibling):
    path, report = query
    source = path.with_name("policy.py") if sibling else path
    binding = '_ACTIVE = "owner=?"\n'
    if sibling:
        source.write_text(binding)
    path.write_text(
        ('from . import policy as rules\n' if sibling else binding)
        + 'def lookup(db, owner):\n'
        + '    return db.execute("SELECT title FROM files WHERE " + '
        + ('rules.' if sibling else '') + '_ACTIVE, (owner,))\n'
    )
    baseline = findings(report)
    source.write_text(source.read_text().replace("owner=?", "owner=? AND active"))
    assert (findings(report) - baseline).total() == 1


def test_review_binds_interpolated_helper_and_its_constant(query):
    path, report = query
    source = (
        'def lookup(db, owner):\n'
        '    field = "name"\n'
        '    return db.execute(f"SELECT {column(field)} FROM files WHERE owner=?", (owner,))\n'
        '_FIELD = "name"\n'
        'def column(field):\n'
        '    return _FIELD\n'
        'def unrelated():\n'
        '    return 1\n'
    )
    path.write_text(source)
    baseline = findings(report)
    for before, after in [('return _FIELD', 'return "title"'), ('_FIELD = "name"', '_FIELD = "title"')]:
        path.write_text(source.replace(before, after))
        assert (findings(report) - baseline).total() == 1
    path.write_text(source.replace('return 1', 'return 2'))
    assert findings(report) == baseline
