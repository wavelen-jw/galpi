"""Map explicit location fields to province names without exposing source addresses."""
import re


PROVINCE_GROUP = "시도(주소·지역명)"

# Match only a province label. In particular, 광주시 and 제주시 can be cities
# inside a province. Do not infer a province from a municipality or provider.
_NAMES = (
    ("서울특별시", "서울", "서울시"),
    ("부산광역시", "부산", "부산시"),
    ("대구광역시", "대구", "대구시"),
    ("인천광역시", "인천", "인천시"),
    ("광주광역시", "광주"),
    ("전남광주통합특별시", "광주특별시"),
    ("대전광역시", "대전", "대전시"),
    ("울산광역시", "울산", "울산시"),
    ("세종특별자치시", "세종", "세종시"),
    ("경기도", "경기"),
    ("강원특별자치도", "강원", "강원도"),
    ("충청북도", "충북"),
    ("충청남도", "충남"),
    ("전북특별자치도", "전북", "전라북도"),
    ("전라남도", "전남"),
    ("경상북도", "경북"),
    ("경상남도", "경남"),
    ("제주특별자치도", "제주", "제주도"),
)
_ALIASES = {alias: labels[0] for labels in _NAMES for alias in labels}
_PREFIX = re.compile(r"[가-힣]{2,10}(?=\s|$)")
_ATTACHED = re.compile(
    r"(" + "|".join(name for name in _ALIASES if len(name) >= 3) + r")"
    r"[가-힣]{1,6}(?:시|군|구|읍|면|동)(?=\s|$)")
_LABEL = re.compile(r"(?:소재지|설치|광역)?시도(?:명|별)?|지역명?|행정구역(?:명|별)?")
_LOCATION = re.compile(
    r"(?:시설|설치)?(?:소재지)?(?:지번|도로명)?주소|(?:시설)?소재지|주소\((?:지번|도로명)\)")


def province(text: str, *, strict: bool = True) -> str | None:
    """Strict matching is for totals; prefix matching is for location columns only."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if strict:
        return _ALIASES.get(text)
    token = _PREFIX.match(text)
    if token and token[0] in _ALIASES:
        return _ALIASES[token[0]]
    # Some exports join a full province name to the municipal name.
    # A short alias by itself is ambiguous in such a compound.
    attached = _ATTACHED.match(text)
    return _ALIASES[attached[1]] if attached else None


def mixed_boundaries(names) -> bool:
    """Do not fold either predecessor into a total for the merged province."""
    return "전남광주통합특별시" in names and any(name in names for name in ("전라남도", "광주광역시"))


def location_fields(header: list[str]) -> list[int]:
    # Explicit allowlist, including common portal land-lot and road addresses.
    # Never use provider, contact, or free-form descriptive fields as locations.
    if PROVINCE_GROUP in header:
        return []
    result = []
    for i, name in enumerate(header):
        key = re.sub(r"[\s_·ㆍ/-]", "", name)
        if _LABEL.fullmatch(key) or _LOCATION.fullmatch(key):
            result.append(i)
    return result


def locate(row: list[str], fields: list[int]) -> tuple[str | None, bool]:
    """Reconcile all recognized province labels; a conflict is never a vote."""
    found = None
    for i in fields:
        name = province(row[i], strict=False)
        if name and found and name != found:
            return None, True
        if name:
            found = name
    return found, False
