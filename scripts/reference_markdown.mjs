import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import { fencedMarkdown, referenceMarkdown, reportParagraphs } from "../web/referenceMarkdown.ts";

function widget(fallbackMarkdown, content, kind = "writing") {
  return "\uE212" + JSON.stringify({
    fallbackMarkdown,
    reference: { type: "client_defined_widget" },
    sharedWritingBlock: { kind, content },
  }) + "\uE213";
}

const heading = "# 문서 제목\n\n> 요약\n\n## 1. 본문\n\n- 항목";
const table = "| 열 | 값 |\n| --- | --- |\n| A | B |";
assert.equal(referenceMarkdown("설명\n\n" + widget(heading, "대체 본문") + "\n\n후기"), "설명\n\n" + heading + "\n\n후기");
assert.equal(referenceMarkdown(widget("", table)), table);
assert.equal(referenceMarkdown("설명" + widget(" ", table) + "후기"), "설명\n\n" + table + "\n\n후기");
assert.equal(referenceMarkdown(widget(heading, "") + "\n\n" + widget("", table)), heading + "\n\n" + table);
for (const value of ["\uE212{broken}\uE213", widget("", ""), widget(heading, table, "chart"), '# JSON 예시\n{"fallbackMarkdown":"제목"}']) {
  assert.equal(referenceMarkdown(value), value);
}
assert.equal(fencedMarkdown("```markdown\n" + heading + "\n```"), heading);
assert.equal(fencedMarkdown("~~~gfm\n" + table + "\n~~~"), table);
assert.equal(fencedMarkdown("설명\n\n```markdown\n" + heading + "\n```"), null);
assert.equal(fencedMarkdown("```js\nfunction example() {}\n```"), null);
assert.equal(fencedMarkdown("```markdown\n# 첫 문서\n```\n\n다른 설명\n\n```js\nexample()\n```"), null);

const raw = "□ **시설**\n○ **(일정)** 토요일\n  - 오전 개방\n○ **(장소)** 광장\n\n" + table;
const separated = raw.replaceAll("\n○", "\n\n○").replace("\n  -", "\n\n  -");
assert.equal(reportParagraphs(raw), separated);
assert.equal(reportParagraphs(separated), separated);
assert.equal(reportParagraphs("~~~\n"+raw+"\n~~~"), "~~~\n"+raw+"\n~~~");
assert.equal(referenceMarkdown(raw), raw);

import {literalMarkdown} from "../web/literalMarkdown.ts";
assert.equal(literalMarkdown("주민센터 **3곳**에서 **예약**을 실시"), "주민센터 **3곳**에서 **예약**을 실시");
assert.equal(literalMarkdown("김**수 및 박**희"),"김\\*\\*수 및 박\\*\\*희");
assert.equal(literalMarkdown("`김**수`"), "`김**수`");

// Use the chat renderer's parser: paired delimiters alone do not guarantee emphasis.
function render(text) {
  return renderToStaticMarkup(createElement(Markdown, { remarkPlugins:[gfm], children:literalMarkdown(text) }));
}
assert.equal(render("목표 **90%**를 달성하고 **105%**를 넘겼습니다."),
  "<p>목표 <strong>90%</strong>를 달성하고 <strong>105%</strong>를 넘겼습니다.</p>");
assert.equal(render("**개선안(초안)**에는 김**수의 **12.5%**만 반영"),
  "<p><strong>개선안(초안)</strong>에는 김**수의 <strong>12.5%</strong>만 반영</p>");
assert.equal(render("`**90%**를` **90%**를"), "<p><code>**90%**를</code> <strong>90%</strong>를</p>");
for (const text of ["~~~\n**90%**를\n~~~", "[예](https://example.org/**90%**를)", "https://example.org/**90%**를",
                    "\\*\\*90%\\*\\*를", "90%**를", "**90%**abc"]) {
  assert.equal(literalMarkdown(text), text);
}
for (const sample of ["\x60**25%**만\x60", "~~~md\n**20%**이\n~~~", "[자료](https://example.org/**50%**값)", "김**수", "한 **상한**은"]){
  const rendered=literalMarkdown(sample);
  assert.equal(rendered,sample==="김**수"?"김\\*\\*수":sample);
}
assert.equal(reportParagraphs("ㅇ 설명\n  - 세부\nㅇ 다음"),"ㅇ 설명\n\n  - 세부\n\nㅇ 다음");
