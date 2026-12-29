"""Synthetic responses from the portal's anonymous attachment workflow."""
import json
from urllib.parse import parse_qs

import httpx
import pytest

from galpi import connector_portal_attachment as files


NUMBER, DETAIL = "12345", "uddi:00000000-1234-1234-1234-a00000000000"
ID = "FILE_000000000012345"
PAGE = f"""<input type="hidden" id="publicDataPk" value="{NUMBER}">
<input type="hidden" id="publicDataDetailPk" value="{DETAIL}">
<button onclick="fileDetailObj.fn_fileDataDown('{NUMBER}', '{DETAIL}', '','1', '2')">다운로드</button>
<a href="https://other.invalid/test.csv">ignored</a>"""
CSV = "역명,인원\r\n가람,3\r\n누리,5".encode("cp949")
LOOKUP = dict(status=True, dpk=DETAIL, atchFileId=ID, fileDetailSn="1", dataSetFileDetailInfo=dict(
    publicDataPk=NUMBER, publicDataDetailPk=DETAIL, publicDataHistSn=2, publicDataTyCode="PR0051",
    fileDetailSn="1", infoPrcuseAmount=0, ctLevyUnitCode="COUN01", usePrmisnEnnc="N", deleteAt="N"))


def _run(*, number=NUMBER, page=PAGE, lookup=LOOKUP, limit='{"needCaptcha":false}', content=CSV,
         name="예시.CSV", check=lambda: None, calls=None, transform=lambda i, r: r):
    requested = [] if calls is None else calls

    def transport_for(endpoint):
        index = len(requested)
        assert endpoint == files.ENDPOINTS[index]
        requested.append(endpoint)

        def request(req):
            assert req.url.host == "www.data.go.kr" and req.url.scheme == "https"
            assert req.url.path == httpx.URL(endpoint.format(officialId=NUMBER)).path
            assert "authorization" not in req.headers and "cookie" not in req.headers
            assert req.method == ("POST" if index in (1, 2) else "GET")
            fields = dict(atchFileId=[ID], fileDetailSn=["1"])
            headers = {"Content-Type": "text/html;charset=UTF-8", "Set-Cookie": "example=ignored"}
            if index == 0:
                body = page.encode()
            elif index == 1:
                assert parse_qs(req.content.decode(), keep_blank_values=True) == dict(
                    publicDataPk=[NUMBER], publicDataDetailPk=[DETAIL], atchFileId=[""], fileDetailSn=["1"],
                    publicDataTyCode=["PR0051"], url=["/tcs/dss/selectFileDataDownload.do"])
                body = json.dumps(lookup).encode()
            elif index == 2:
                assert parse_qs(req.content.decode()) == fields
                body = limit.encode()
            else:
                assert parse_qs(req.url.query.decode()) == fields
                headers = {"content-disposition": f'attachment; filename="{name}"'.encode(),
                           "content-type": "application/octet-stream"}
                body = content
            return transform(index, httpx.Response(200, headers=headers, content=body))

        return httpx.MockTransport(request)

    return files.download(number, transport_for, check)


def test_public_download_preserves_bytes_resets_cookies_and_checks_each_hop():
    calls, checks = [], []
    assert _run(calls=calls, check=lambda: checks.append(len(calls))) == (CSV, "csv")
    assert tuple(calls) == files.ENDPOINTS and {0, 1, 2, 3, 4} <= set(checks)
    payload = b"PK\x03\x04test"
    assert _run(name="sample.xlsx", content=payload) == (payload, "xlsx")


@pytest.mark.parametrize("number", ["", "1/2", "123?token", "1" * 21, 123, None])
def test_untrusted_number_never_leaves_server(number):
    calls = []
    with pytest.raises(ValueError, match="^file_format$"):
        _run(number=number, calls=calls)
    assert not calls


@pytest.mark.parametrize("page", [
    PAGE.replace("button onclick", "button disabled onclick"),
    PAGE + PAGE, PAGE.replace(NUMBER, "34567", 1), PAGE.replace(DETAIL, "uddi:other", 1),
    PAGE.replace("','1'", "FILE_111111111111111','1'"),
    PAGE.replace("fileDetailObj", "untrusted"), PAGE.replace("onclick=", "data-tag="),
    PAGE.replace(DETAIL, "https://private.invalid/"), PAGE.replace("'2')", "'2');alert(1)"),
])
def test_only_one_matching_download_button(page):
    calls = []
    with pytest.raises(ValueError, match="^file_(format|unavailable)$"):
        _run(page=page, calls=calls)
    assert len(calls) == 1


@pytest.mark.parametrize("change", [
    dict(status=False), dict(status=1), dict(error="untrusted"), dict(dpk="new"),
    dict(atchFileId="FILE_../name"), dict(fileDetailSn="2"),
    *(dict(dataSetFileDetailInfo=dict(LOOKUP["dataSetFileDetailInfo"], **fields)) for fields in (
        dict(publicDataPk="54321"), dict(publicDataDetailPk="other"), dict(publicDataHistSn=4),
        dict(publicDataTyCode="other"), dict(fileDetailSn="3"), dict(infoPrcuseAmount=10),
        dict(usePrmisnEnnc="Y"), dict(deleteAt="Y"), dict(downloadUrl="https://other.invalid/"),
        dict(atchFileId="FILE_111111111111111"),
    )),
])
def test_mismatched_unavailable_or_paid_documents_terminate_lookup(change):
    calls = []
    with pytest.raises(ValueError, match="^file_(format|unavailable)$"):
        _run(lookup=dict(LOOKUP, **change), calls=calls)
    assert len(calls) == 2


@pytest.mark.parametrize("limit", [
    '{"needCaptcha":true}', '{"needCaptcha":0}', '{"needCaptcha":false,"error":true}',
    '{"needCaptcha":true,"needCaptcha":false}', '{}', '[]', '<html>login</html>',
])
def test_stop_at_challenge_or_ambiguous_limit_response(limit):
    calls = []
    with pytest.raises(ValueError, match="^file_(format|unavailable)$"):
        _run(limit=limit, calls=calls)
    assert len(calls) == 3


@pytest.mark.parametrize("index", range(4))
def test_no_redirect_or_request_after_permission_loss(index):
    calls = []
    with pytest.raises(ValueError, match="file_unavailable"):
        _run(calls=calls, transform=lambda i,r: httpx.Response(
            302, headers={"location":"https://untrusted.invalid"}) if i == index else r)
    assert len(calls) == index + 1
    sent = []

    def check():
        if len(sent) > index:
            raise PermissionError

    with pytest.raises(PermissionError):
        _run(check=check, transform=lambda i, r: sent.append(i) or r)
    assert len(sent) == index + 1


@pytest.mark.parametrize("name,body", [
    ("wrong.xls", CSV), ("wrong.xlsx", CSV), ("../file.csv", CSV), ("empty.csv", b""),
    ("login.csv", b"\xef\xbb\xbf <html>"), ("other.csv", b"PK\x03\x04"), ("binary.csv", b"x\0"),
])
def test_bad_content_or_name(name, body):
    with pytest.raises(ValueError, match="file_format"):
        _run(content=body, name=name)


def test_size_and_completeness(monkeypatch):
    monkeypatch.setattr(files, "_MAX_FILE", len(CSV))
    assert _run() == (CSV, "csv")
    with pytest.raises(ValueError, match="file_limit"):
        _run(content=CSV+b"x")
    for key, value in (("content-range","bytes 0-1/3"), ("content-length","2"), ("content-type","text/html")):
        with pytest.raises(ValueError, match="file_(format|unavailable)"):
            _run(transform=lambda i,r: (r.headers.update({key:value}) or r) if i == 3 else r)


def test_untrusted_error_detail_remains_private():
    def fail(_):
        raise httpx.ReadError("sensitive text")

    with pytest.raises(ValueError, match="^file_unavailable$"):
        files.download(NUMBER, fail, lambda: None)
