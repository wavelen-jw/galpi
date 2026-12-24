from galpi.recent_documents import history_page, position


def test_history_pages_break_timestamp_ties_and_skip_newer_open():
    items = sorted(
        (dict(key=str(i), touched=i // 9) for i in range(73)),
        key=position, reverse=True,
    )
    before = position(items[49])
    remaining = items[50:]
    items.insert(0, dict(key="new", touched=100))
    seen = []
    for size in (10, 10, 3):
        page = history_page(items, before)
        assert len(page) == size
        assert page[-1]["more"] == (size == 10)
        seen.extend(d["key"] for d in page)
        before = position(page[-1])
    assert seen == [d["key"] for d in remaining]
    assert not history_page(items, before)
