"""NAVER WORKS wire fields and collection matching with synthetic messages only."""

import base64
from datetime import timedelta

import pytest

from galpi import collection_messages as messages
from galpi.collection_works import Works, WorksError
from tests.galpi.test_collection_messages import SENT, SUBJECT, table

REQUEST = 2**53 + 1  # The browser must never round a 64-bit mail ID.
RECIPIENT = dict(email="Garam@example.org", name="가람시")
MANAGER = dict(email="manager@example.org", name="총괄")
DOC = table(2, "교육 20명")
PART = dict(attachmentId=3, filename="가람시/교육 실적.HWPX", size=len(DOC))
FOLDERS = dict(mailFolders=[dict(folderId=0, folderType="S"), dict(folderId=1, folderType="S")])


def mail(number, title=SUBJECT):
    sent = number == REQUEST
    when = SENT if sent else SENT + timedelta(hours=1)
    return dict(
        mailId=number,
        folderId=int(sent),
        subject=title,
        status="Read",
        attachCount=1,
        sentTime=when.isoformat(),
        receivedTime=when.isoformat(),
        to=[RECIPIENT if sent else MANAGER],
        **{"from": MANAGER if sent else RECIPIENT},
    )


def detail(number, *parts):
    item = mail(number)
    item.update(status=260 if number == REQUEST else 4, body="<p>회신 기한 <b>1월 8일</b>까지</p>")
    return dict(mail=item, attachments=list(parts))


def test_sent_all_or_search_with_cursor_and_full_detail():
    def get(path, params=None):
        if path == "/mailfolders":
            return FOLDERS
        if path == f"/{REQUEST}":
            assert params == {"hasThreads": "true", "threadCount": 400}
            result = detail(REQUEST, PART, dict(attachmentId=4, filename="안내.pdf"))
            result["mail"].update(
                cc=[dict(email="garam@example.org")], bcc=[dict(email="nuri@example.org")]
            )
            result["threads"] = [mail(i) for i in range(1, 48)] + [mail(REQUEST)]
            return result
        if path == "/search":
            assert params["query"] == "교육" and params["folderId"] == 1
            assert params["previewMode"] == "attachment"
        else:
            assert path == "/mailfolders/1/children" and params["searchFilterType"] == "all"
        if "cursor" in params:
            assert params["cursor"] == "+a/=="
            subject = SUBJECT.replace("교육", "<mark>교육</mark>") if path == "/search" else SUBJECT
            return dict(mails=[mail(REQUEST, subject)])
        return dict(mails=[], responseMetaData={"nextCursor": "+a/=="})

    works = Works(get, None)
    for query in ("  ", " 교육 "):
        assert works.sent(query) == [dict(id=str(REQUEST), title=SUBJECT, time=int(SENT.timestamp()))]
    sent = works.detail(str(REQUEST))
    assert sent["sender"] == MANAGER["email"]
    assert sent["deadline"] == "2027-01-08"
    assert sent["recipients"] == [
        dict(email="garam@example.org", name="가람시"),
        dict(email="nuri@example.org", name="nuri@example.org"),
    ]
    assert sent["threads"] == [str(i) for i in range(1, 48)]
    assert sent["files"] == [dict(id="3", name="가람시_교육 실적.hwpx")]


def test_deadline_with_html_spans_on_numbers_and_nonbreaking_spaces():
    result = detail(REQUEST, PART)
    result["mail"]["body"] = (
        "<p><span>2027</span> 년&nbsp; <span>1</span> 월&nbsp; <span>8</span> 일까지 제출</p>"
    )
    assert Works(lambda *_: result, None).detail(str(REQUEST))["deadline"] == "2027-01-08"


def test_inbox_walks_read_attachment_pages_regardless_of_thread_search_or_mail_id_order():
    ids = [600, *range(1, 47)]
    pages = {None: ids[:12], "cursor+/==": ids[11:30], "tail": ids[30:]}

    def get(path, params=None):
        if path == "/mailfolders":
            return FOLDERS
        assert path == "/mailfolders/0/children"
        assert params["searchFilterType"] == "attach" and params["isUnread"] == "false"
        assert 5 <= params["count"] <= 200
        numbers = pages.pop(params.get("cursor"))
        return dict(
            mails=[mail(i, "별도 건명") for i in numbers],
            responseMetaData={"nextCursor": next(iter(pages), "")},
        )

    works = Works(get, None)
    assert [m["id"] for page in works.inbox(str(REQUEST)) for m in page] == list(map(str, ids))
    assert not pages


@pytest.mark.parametrize(
    "response", [{}, {"mails": None}, {"mails": [], "responseMetaData": {"nextCursor": "loop"}}]
)
def test_invalid_or_repeated_page_is_not_success(response):
    def get(path, params=None):
        return FOLDERS if path == "/mailfolders" else response

    with pytest.raises(WorksError):
        list(Works(get, None).inbox(str(REQUEST)))


def test_native_fields_without_imap_headers_match_period_filename_and_form():
    spec = dict(
        title=SUBJECT,
        addresses={"garam@example.org": "org"},
        time=int(SENT.timestamp()),
        shape=messages.shape(table(2)),
    )
    response = detail(1, PART)
    works = Works(lambda *_: response, None)
    reply = works.detail("1", sent=False)
    assert reply["time"] == int(SENT.timestamp()) + 3600
    changed = dict(reply, title="2027년 1월 제출합니다")
    header = works.header(changed, spec, False)
    assert header["target"] == "org" and header["message"] == "1" and not header["threaded"]
    assert not messages.evidence(header, spec, changed["files"][0]["name"], DOC, 1)["reason"]
    assert messages.evidence(header, spec, "교육 실적.hwpx", table(3), 1)["reason"]
    assert works.header(dict(reply, title="2026년 12월 교육 실적"), spec, True) is None
    assert works.header(dict(reply, time=spec["time"] - 1), spec, True) is None
    assert works.header(dict(changed, sender="other@example.org"), spec, False) is None
    assert works.header(dict(changed, sender="other@example.org"), spec, True)["reason"]
    assert works.header(dict(changed, title="정정본입니다"), spec, True)["threaded"]
    assert works.header(dict(changed, title="[수정] 회신"), spec, True)["correction"]
    assert works.header(dict(changed, title="회신"), spec, False)["reason"]
    assert works.header(dict(changed, time=0), spec, True)["reason"]
    file_only = dict(changed, files=[dict(name="2027년 1월 교육 실적.hwpx")], title="회신")
    assert not works.header(file_only, spec, False)["reason"]


def test_normal_and_timed_attachments_preserve_bytes_and_never_expose_download_capability():
    until = "2099-01-01T00:00:00+09:00"
    fid = "opaque+/==&rl=1"
    timed = dict(PART, attachmentId=-1, bigFileFid=fid, bigFileExpireTime=until)
    expired = dict(timed, bigFileFid="past", bigFileExpireTime="2000-01-01T00:00:00Z")
    fetched = []

    def get(path, params=None):
        if path == "/1":
            return detail(1, PART, timed, expired, dict(attachmentId=-2, contentDisposition="inline"))
        assert path == "/1/attachments/3"
        return dict(filename=PART["filename"], data=base64.b64encode(DOC).decode())

    def bigfile(value):
        fetched.append(value)
        return DOC

    works = Works(get, bigfile)
    normal, valid, old = works.detail("1", sent=False)["files"]
    assert valid["id"] != old["id"] and fid not in repr(valid)
    assert "expires" not in normal and not valid["expired"] and old["expired"]
    assert works.attachment("1", normal) == works.attachment("1", valid) == DOC
    with pytest.raises(WorksError, match="기한"):
        works.attachment("1", old)
    assert fetched == [fid]
    with pytest.raises(WorksError):
        Works(get, bigfile).attachment("1", valid)


@pytest.mark.parametrize(
    "response",
    [
        dict(filename="다른 서식.hwpx", data=base64.b64encode(DOC).decode()),
        dict(filename=PART["filename"], data="%%%broken%%%"),
        dict(filename=PART["filename"], data=base64.b64encode(DOC[:-1]).decode()),
        dict(filename=PART["filename"], data=base64.b64encode(b"x" * len(DOC)).decode()),
    ],
)
def test_failed_or_swapped_payload_is_never_complete(response):
    works = Works(lambda path, *_: detail(1, PART) if path == "/1" else response, None)
    file = works.detail("1", sent=False)["files"][0]
    with pytest.raises(WorksError, match="첨부"):
        works.attachment("1", file)


def test_scope_validation_and_retryable_provider_errors():
    class RetryLater(WorksError):
        pass

    def get(path, params=None):
        if path == "/1":
            return detail(1, PART)
        if path == "/2":
            return detail(3, PART)
        if path == "/1/attachments/3":
            raise RetryLater("잠시 뒤 다시 확인해 주세요.")
        pytest.fail("unexpected request")

    works = Works(get, None)
    with pytest.raises(WorksError):
        works.detail("1")
    with pytest.raises(WorksError):
        works.detail("2", sent=False)
    for value in ("0", str(2**63), "-1", "1/attachments/3", "../mailfolders"):
        with pytest.raises(WorksError):
            works.detail(value)
    file = works.detail("1", sent=False)["files"][0]
    with pytest.raises(RetryLater):
        works.attachment("1", file)
