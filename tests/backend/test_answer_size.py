import json

from tests.backend.test_chat import chat, run, upload
from tests.backend.test_chat import env as env

from galpi.backend.runtime import prior_answer_size


def test_visible_unicode_heading_lengths_exclude_fenced_headings():
    before = "서문\n"
    first = "### 업무\n한글🙂\n```text\n# 데이터\n```"
    second = "## 정정\n마침"
    text = before + first + "\n\n" + second
    info = prior_answer_size(
        [
            dict(
                role="assistant",
                content=[
                    dict(type="output_text", text=text),
                    dict(type="refusal", refusal="private"),
                ],
            )
        ]
    )
    assert info == {
        "characters_including_markdown": len(text),
        "heading_to_next_heading": [("### 업무", len(first)), ("## 정정", len(second))],
    }
    assert (
        prior_answer_size([dict(type="reasoning", encrypted_content="opaque")]) is None
    )
    assert prior_answer_size([dict(role="user", content=text)]) is None


def test_replay_size_cannot_resurface_a_withdrawn_heading(env):
    c, p, s = env
    cid = chat(c)
    sid = upload(c)
    c.put(
        "/api/files/" + sid + "/permission", json={"enabled": True}
    ).raise_for_status()
    title = "### synthetic confidential heading"
    p.next = [title + "\ncontent", "followup"]
    run(c, cid, "source", files=[sid])
    run(c, cid, "edit")
    assert "previous_visible_reply_size" in str(p.inputs[-1][-1])
    assert title in str(p.inputs[-1][-1])
    c.put(
        "/api/files/" + sid + "/permission", json={"enabled": False}
    ).raise_for_status()
    run(c, cid, "continue")
    rebuilt = json.dumps(p.inputs[-1])
    assert title not in rebuilt and "previous_visible_reply_size" not in rebuilt
