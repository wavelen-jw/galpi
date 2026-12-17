import json
from tests.backend.test_chat import chat, run
from tests.backend.test_chat import env as env
from galpi.backend.runtime import visible_answer_text


def test_explicit_revision_uses_selected_section_size_across_an_aside(env):
    c, provider, _ = env
    cid = chat(c)
    original = "## 첫 제목\n" + "일반 공지문. " * 24 + "\n\n## 마감\n금요일"
    provider.next = [original, "## 다른 표\n표의 본문"]
    run(c, cid, "공지문")
    chosen = c.get("/api/chats/" + cid).json()["head"]
    run(c, cid, "별도 표")
    run(c, cid, "첫 절 수정", target=chosen)
    items = provider.inputs[-1]
    context = json.loads(items[-1]["content"][0]["text"].split("\n", 1)[1])
    target = next(x for x in context if "selected_answer" in x)
    assert target["selected_answer"] == chosen
    assert target["body"] is None
    assert target["characters_including_markdown"] == len(original)
    assert target["heading_to_next_heading"][0] == [
        "## 첫 제목",
        len(original.split("\n\n")[0].rstrip()),
    ]
    assert not any("previous_visible_reply_size" in x for x in context)
    assert sum(visible_answer_text(item) == original for item in items) == 1


def test_selected_body_available_after_a_compacted_boundary(env):
    c, provider, store = env
    cid = chat(c)
    body = "## 원래 절\n첫 문안의 조건입니다."
    provider.next = [body, "새로 한 답변"]
    run(c, cid, "초안")
    chosen = c.get("/api/chats/" + cid).json()["head"]
    run(c, cid, "별도 요청")
    head = c.get("/api/chats/" + cid).json()["head"]
    with store.db() as db:
        store.add_items(db, head, "reset", [{}])
        store.add_items(
            db,
            head,
            "compacted",
            [{"type": "compaction", "encrypted_content": "fixture"}],
        )
    run(c, cid, "원래 절만 수정", target=chosen)
    items = provider.inputs[-1]
    assert items[0] == {"type": "compaction", "encrypted_content": "fixture"}
    context = json.loads(items[-1]["content"][0]["text"].split("\n", 1)[1])
    target = next(x for x in context if "selected_answer" in x)
    assert target["body"] == body
    assert target["heading_to_next_heading"] == [["## 원래 절", len(body)]]
