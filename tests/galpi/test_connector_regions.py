"""Korean statistical lookup must also work on an unconnected deployment."""

from galpi.connector_regions import _NAMES, aliases, mentioned


def test_long_short_and_case_insensitive_region_names():
    assert aliases(" kor ") == ("대한민국", "한국")
    assert aliases("JPN") == ("일본",)
    assert aliases("USA") == ("미국",)
    assert aliases("GBR") == ("영국",)
    assert aliases("XKX") == ("코소보",)
    assert "홍콩" in aliases("HKG")


def test_region_coverage_and_distinct_aliases():
    assert len(_NAMES) == 250
    for code, labels in _NAMES.items():
        assert len(code) == 3 and code.isascii() and code.isupper()
        assert labels and len(labels) == len(set(labels))
        assert all(any("가" <= c <= "힣" for c in label) for label in labels)
    for other in ("", "KR", "KOR Korea, Rep.", "WLD", "EUU", "NAC", "ZZZ"):
        assert aliases(other) == ()


def test_mentions_include_korean_particles_and_only_whole_region_names():
    assert mentioned("일본의 인구와 한국·미국을 비교하고 호주도 포함") == {"JPN", "KOR", "USA", "AUS"}
    assert mentioned("인도네시아에서만, 적도 기니와 파푸아뉴기니를 비교") == {"IDN", "GNQ", "PNG"}
    assert mentioned("영국령 버진아일랜드, 도미니카공화국과 홍콩(중국 특별행정구)의 자료") == {"VGB", "DOM", "HKG"}
    assert mentioned("한국어 자료와 일본어 표기") == set()
    for code, names in _NAMES.items():
        for name in names:
            assert mentioned(name + "의 통계") == {code}
