"""Shared copies have independent, editable titles within the browser limit."""
from tests.galpi.test_accounts import SECOND, browsers, site, register
from tests.galpi.test_personal_skills import SKILL, act, pin


def test_copy_names_and_original_registration(browsers, site):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    for title in ("업무", "가"*80, "나"*74 + "😀" + "자료"):
        original = act(author, "save", **(SKILL | {"title": title}),
                       audience="people", emails=[SECOND]).json()
        assert act(reader, "add", **pin(original), added=True).is_success
        for i, suffix in enumerate((" (사본)", " (사본 2)")):
            copy = act(reader, "copy", **pin(original)).json()
            expected = title[:80-len(suffix)]
            if "😀" in expected:
                expected = expected.split("😀")[0]
            assert copy["title"] == expected + suffix
            assert copy["owned"] and copy["audience"] == "private"
            assert copy["key"] != original["key"]
            if not i:
                assert act(reader, "add", **pin(copy), added=False).is_success
        assert act(reader, "get", key=original["key"]).json()["added"]
        assert act(author, "get", key=original["key"]).json() == original
