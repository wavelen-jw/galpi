"""Synthetic mail parsing and scope checks, independent of IMAP, storage and the UI."""

from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from galpi import collection_messages as messages


SENT = datetime(2026, 12, 21, tzinfo=timezone.utc)
SUBJECT = "2027년 1월 교육 실적 취합"
REFERENCE = "<january@example.org>"
FORM = (Path(__file__).resolve().parents[2] / "galpi/onedit/blank-1.8.0.hwpx").read_bytes()


def table(columns, text=""):
    """Minimal synthetic XML package testing only the matching hint, never a deliverable."""
    cells = "".join(
        f'<tc><cellAddr colAddr="{i}" rowAddr="0"/><subList><p><run><t>{text}</t></run></p></subList></tc>'
        for i in range(columns)
    )
    data = BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("mimetype", "application/hwp+zip")
        package.writestr("Contents/content.hpf", "<package/>")
        package.writestr("Contents/header.xml", "<head/>")
        package.writestr("Contents/section0.xml", f"<sec><p><run><tbl><tr>{cells}</tr></tbl></run></p></sec>")
    return data.getvalue()


def mail(subject=SUBJECT, sender="가람시 <Garam@example.org>", when=SENT + timedelta(hours=2), parent=None):
    item = EmailMessage()
    item["From"] = sender
    item["Subject"] = subject
    item["Message-ID"] = "<reply@example.org>"
    if when:
        item["Date"] = when
    if parent:
        item["In-Reply-To"] = parent
    return item


def wire(item):
    return BytesParser(policy=policy.default).parsebytes(item.as_bytes(policy=policy.SMTP))


@pytest.fixture
def spec():
    return dict(title=SUBJECT, addresses={"garam@example.org": "target-a", "nuri@example.org": "target-b"},
                names={"가람시": "target-a", "누리군": "target-b"},
                time=int(SENT.timestamp()), message=REFERENCE, shape=messages.shape(table(2)))


def test_recipient_suggestions_keep_labels_and_deduplicate_addresses():
    item = mail()
    item["To"] = "가람시 <GARAM@example.org>, 누리군 <nuri@example.org>"
    item["Cc"] = "garam@example.org"
    item["Bcc"] = "extra@example.org"
    assert messages.recipients(wire(item)) == [
        {"email": "garam@example.org", "name": "가람시"},
        {"email": "nuri@example.org", "name": "누리군"},
        {"email": "extra@example.org", "name": "extra@example.org"},
    ]


@pytest.mark.parametrize("body, subtype, expected", [
    ("제출 기한 2027-01-08", "plain", "2027-01-08"),
    ("사전 안내 2026. 12. 29.\n마감 2027. 1. 8.(금) 18:00", "plain", "2027-01-08"),
    ("<p>회신일 <b>1월 8일</b>까지</p>", "html", "2027-01-08"),
    ("제출 기한 2027/01/08\n수정 마감 2027/01/10", "plain", ""),
    ("제출 기한 2026년 11월 2일", "plain", ""),
    ("제출 기한 2027년 2월 30일", "plain", ""),
])
def test_due_date_hints_need_unambiguous_future_date(body, subtype, expected):
    item = mail(when=SENT)
    item.set_content(body, subtype=subtype)
    assert messages.suggestions(wire(item)) == expected


def test_round_number_is_not_a_deadline():
    item = mail("2027년 1월 2차 교육 실적 취합", when=SENT)
    item.set_content("교육 인원을 회신해 주세요.")
    assert messages.suggestions(wire(item)) == ""


def test_self_addressed_request_is_not_a_reply(spec):
    item = mail(when=SENT)
    item["To"] = item["From"]
    item.replace_header("Message-ID", REFERENCE)
    assert messages.identify(wire(item), spec) is None
    # Neither the sender nor an identical timestamp rules out a real reply.
    reply = mail(when=SENT, parent=REFERENCE)
    assert messages.identify(wire(reply), spec)["threaded"]
    del reply["Message-ID"]
    del reply["In-Reply-To"]
    assert messages.identify(wire(reply), dict(spec, message=""))["target"] == "target-a"


def test_reference_chain_beats_retitled_reply_and_requires_known_address(spec):
    reply = mail("첨부했습니다")
    reply["References"] = f"{REFERENCE} <forward@example.org>"
    result = messages.identify(wire(reply), spec)
    assert result["threaded"] and result["target"] == "target-a" and result["reason"] == ""
    assert result["sender"] == "garam@example.org" and result["message"] == "<reply@example.org>"
    assert result["stamp"] == int(SENT.timestamp()) + 7200
    unknown = messages.identify(mail(sender="가람시 <backup@example.org>", parent=REFERENCE), spec)
    assert unknown["target"] is None and unknown["reason"]
    assert messages.identify(mail(sender="가람시 <backup@example.org>"), spec) is None


@pytest.mark.parametrize("change, filename", [
    ({"sender": "누리군 <garam@example.org>"}, "교육.hwpx"),
    ({"subject": "누리군 교육 실적 회신"}, "교육.hwpx"),
    ({}, "누리군 교육 실적.hwpx"),
])
def test_reply_with_conflicting_organization_needs_review(spec, change, filename):
    result = messages.identify(wire(mail(parent=REFERENCE, **change)), spec)
    assert result["threaded"]
    assert messages.evidence(result, spec, filename, table(2, "교육 20명"), 1)["reason"]


@pytest.mark.parametrize("change", [
    {"subject": "2026년 12월 교육 실적 제출"},
    {"subject": "2027년 2월 교육 실적 제출", "parent": REFERENCE},
    {"subject": "2027년 1월 예산 집행 내역"},
    {"parent": "<different-request@example.org>"},
    {"sender": "garam@example.org, nuri@example.org"},
    {"when": SENT - timedelta(seconds=1), "parent": REFERENCE},
])
def test_skip_unrelated_messages_before_body_fetch(spec, change):
    assert messages.identify(wire(mail(**change)), spec) is None


@pytest.mark.parametrize("expected, actual", [
    ("2027년 1분기 교육 실적", "2027년 2분기 교육 실적"),
    ("2027년 상반기 행사 계획", "2027년 하반기 행사 계획"),
    ("2027년 2회차 교육 실적", "2027년 1회차 교육 실적"),
    ("2027년 1월 교육 실적", "2027-02 교육 실적"),
])
def test_another_period_does_not_inherit_same_sender_and_subject(spec, expected, actual):
    assert messages.identify(mail(actual), dict(spec, title=expected)) is None


def test_missing_time_or_weak_subject_match_needs_review(spec):
    for item in (mail(when=None, parent=REFERENCE), mail("교육 실적 제출"), mail("2027년 1월 교육 관련")):
        found = messages.identify(wire(item), spec)
        assert found["target"] == "target-a" and found["reason"]


def test_non_thread_reply_requires_title_period_and_table_shape(spec):
    matched = messages.identify(wire(mail("가람시 2027년 1월 교육 실적 제출")), spec)
    assert not matched["threaded"] and not matched["reason"]
    filled = table(2, "교육 20명")
    assert not messages.evidence(matched, spec, "가람시 실적.hwpx", filled, 1)["reason"]
    assert messages.evidence(matched, spec, "다른 표.hwpx", table(3), 1)["reason"]
    assert messages.evidence(matched, spec, "2026년 12월.hwpx", filled, 1)["reason"]
    assert messages.evidence(matched, spec, "같은 서식.hwpx", filled, 2)["reason"]
    assert messages.evidence(matched, dict(spec, shape=""), "회신.hwpx", FORM, 1)["reason"]
    assert not matched["reason"]


@pytest.mark.parametrize("title", [
    "2027년 행정정보화 사업 현황 취합", "2027년 1월 급수정책 개선안", "[수정] 2027년 1월 교육 실적 취합",
])
def test_repeated_request_title_is_not_itself_a_correction(spec, title):
    scope = dict(spec, title=title)
    fresh = messages.identify(mail("Re: " + title, parent=REFERENCE), scope)
    revised = messages.identify(mail("[정정] Re: " + title, parent=REFERENCE), scope)
    assert not fresh["correction"] and revised["correction"]


def test_mime_attachments_preserve_the_original_bytes_and_ignore_other_formats():
    item = mail()
    item.set_content("회신합니다.")
    item.add_attachment(b"skip", maintype="application", subtype="pdf", filename="안내.pdf")
    item.add_attachment(FORM, maintype="application", subtype="octet-stream", filename="가람시/자료.HWPX")
    item.add_attachment(FORM, maintype="application", subtype="hwp+zip")
    item.add_attachment(b"invalid", maintype="application", subtype="octet-stream", filename="손상.hwpx")
    selected = list(messages.parts(wire(item)))
    assert len(selected) == 3 and "/" not in selected[0][0]
    assert selected[1][0].lower().endswith(".hwpx")
    assert messages.original(selected[0][1]) == messages.original(selected[1][1]) == FORM
    with pytest.raises(ValueError, match="attachment"):
        messages.original(selected[2][1])


def test_attached_email_cannot_contribute_documents_to_another_round():
    old = mail("2026년 12월 교육 실적")
    old.set_content("지난 회차 자료입니다.")
    old.add_attachment(FORM, maintype="application", subtype="hwp+zip", filename="이전회차.hwpx")
    reply = mail(parent=REFERENCE)
    reply.set_content("지난 메일은 참고용입니다.")
    reply.add_attachment(old, filename="참고.eml")
    assert not list(messages.parts(wire(reply)))
    reply.add_attachment(FORM, maintype="application", subtype="hwp+zip", filename="이번회차.hwpx")
    assert [name for name, _ in messages.parts(wire(reply))] == ["이번회차.hwpx"]
