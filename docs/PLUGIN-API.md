# 갈피 업무 앱 연계 규격

독립형 앱은 HTML 또는 정적 웹앱 ZIP을 그대로 등록할 수 있습니다. 갈피의 자료나 기능이 필요한 앱에는 아래 JavaScript 호출을 추가하세요. 갈피 전용 빌드 도구와 API 키는 필요하지 않습니다. [등록과 공유 방법](PLUGINS.md)에서 파일 규격과 내부 서비스 주소 설정을 확인할 수 있습니다.

내부 HTTPS 앱이 자체 API를 호출하는 경우 [내부 웹앱 연결 안내](PLUGIN-SERVICES.md)를 참고하세요. 해당 API는 관리자 설정으로 연결하며 아래 갈피 기능 권한과 별개입니다.

## 외부 코딩 AI에 전달할 요청문

다음 요청문과 이 문서의 호출 표를 함께 전달하세요. 실제 대화나 내부 문서는 예제로 쓰지 마세요.

> 업무 인계 앱을 UTF-8 단일 HTML로 만들어 주세요. 사용자가 메모를 직접 입력하고 수정할 수 있어야 합니다. 필요한 경우에만 사용자가 고른 대화에서 메모를 가져오고, 검토한 결과를 대화 입력창으로 보내게 하세요. 대화 연계는 `window.galpi.call`만 이용하고 `chat.read`, `chat.write`만 요청하세요. 연계가 없을 때도 입력과 편집이 가능해야 합니다. 사용자가 버튼을 누르면 한 번에 한 작업을 실행하고, 사용자가 취소하면 편집 내용을 유지하세요. 통신 실패 시 원문을 자동으로 다시 보내지 마세요. 가져온 값은 `textContent` 또는 `value`로 표시하세요. 외부 주소, CDN, 브라우저 저장소, 상위 화면 접근, 자동 전송은 사용하지 마세요. 입력칸이 좁아지면 세로로 배치하고 필드마다 이름을 붙이세요. 직접 작성한 작업 결과는 아래 `window.galpiWork` 규격으로 같은 탭에서 복원할 수 있게 하세요. 가져온 대화와 문서 원문은 임시저장하지 마세요. 예시에는 가상 자료만 사용하세요. 완성 HTML과 등록 시 선택할 권한 목록을 함께 제공하세요.

## 입력과 작업 복원

격리된 앱은 폼 제출이 차단됩니다. `type="button"`의 클릭 이벤트로 작업을 처리하고 키보드에서도 같은 동작을 제공하세요. 폼 제출 이벤트에만 의존하면 실행되지 않을 수 있습니다.

일반 입력란에는 고유하고 일관된 `id` 또는 `name`을 지정하세요. 갈피는 사용자가 직접 수정한 일반 입력을 현재 탭에 임시저장합니다. 비공개 입력에는 `autocomplete="off"`를 지정하세요. 순서가 바뀌는 목록의 체크박스처럼 앱에서 직접 관리하는 입력은 상위 요소에 `data-galpi-private`를 붙여 자동 수집에서 제외하세요. 이 속성은 앱이 직접 보내는 작업 객체를 걸러 주지 않습니다.

목록·순서·처리 단계는 등록 후 실행 화면에서 제공되는 `window.galpiWork`로 보관합니다. 연계 권한이 필요하지 않습니다. 미리보기와 일반 브라우저에서도 실행되게 선택적 호출을 사용하세요. 다음 예에서는 `render()`가 목록을 다시 표시합니다.

```js
let rows = [];
window.galpiWork?.onRestore(state => {
  if (state?.v !== 1 || !Array.isArray(state.rows) ||
      !state.rows.every(row => typeof row === "string" && row.length <= 120)) return false;
  rows = state.rows.slice();
  render();
  return true;
});

// 추가, 삭제, 정렬 등 사용자가 작업한 뒤에만 호출합니다.
function changed() {
  render();
  window.galpiWork?.save({v: 1, rows});
}
```

- 시작할 때 복원 함수를 한 번 등록합니다. 사용자 변경 후 완료된 입력란을 비우고 `save`에 전체 작업을 보냅니다. 합계는 저장한 원본 값으로 다시 계산하세요. 초기 화면이나 복원 중에는 저장하지 마세요. 저장 성공 여부는 갈피 카드에서 확인합니다.
- 임시저장에는 `v`가 양의 정수인 JSON 객체를 사용하세요. 중첩 깊이는 최대 20이며 일반 입력 128개 이내, 메타데이터를 합쳐 64 KiB 이내입니다. 비밀번호·인증키·개인정보·파일·대화나 문서 원문·HTML·전송 대기 요청을 넣지 마세요. 일부 민감한 키와 비정상 값은 거절되며 이전 저장본을 유지합니다.
- 사용자가 **작업 복원**을 누르면 현재 실행 권한을 확인하고 복원 함수를 호출합니다. 버전·자료형·허용 범위를 검증하고 적용할 수 없으면 변경 없이 `false`를 반환하세요. 성공 시 동기적으로 화면을 그린 뒤 `true`를 반환합니다. 갈피는 이어서 일치하는 일반 입력란을 입력·변경·제출 이벤트 없이 채웁니다. 복원 중에 API 요청, AI 호출, 문서 생성, 저장이나 전송을 실행하지 마세요.
- 탭을 닫은 뒤에도 필요한 데이터는 사용자 동의를 받아 개인 저장소 권한으로 별도 저장·불러오기를 제공하세요. [회의 안건 예제](examples/agenda/agenda.js)와 [예산 집행 예제](examples/budget.html)에서 실제 동작을 확인할 수 있습니다.

## 실행과 권한

1. 등록자의 **갈피 연계 권한** 선택이 앱의 요청 범위입니다. 공유받은 동료가 권한을 검토하고 추가하면 그 동료의 계정으로 실행됩니다.
2. 대화에서 권한이 있는 앱을 실행하면 갈피가 앱 스크립트보다 먼저 `window.galpi`를 제공합니다. 일반 브라우저, 등록 미리보기, 연계 권한을 선택하지 않은 앱에서는 이 객체가 없습니다.
3. `await window.galpi.call(method, args)`로 한 건씩 요청하세요. 인수가 없으면 두 번째 인수를 생략할 수 있습니다. 객체가 있어도 각 기능의 권한과 현재 사용자의 접근 범위는 따로 확인합니다.
4. 개인 저장소 외의 호출은 매번 사용자 선택이나 확인을 거칩니다. 사용자가 취소하거나 권한이 없거나 실행이 만료되면 실패할 수 있습니다. 오류는 화면에 표시하고 사용자가 다시 조작할 때까지 기다리세요. 실패를 성공이나 빈 조회로 처리하지 마세요.

### 최소 연계 예제

다음 코드는 사용자가 실행할 때 선택한 대화를 편집기에 넣습니다. 결과를 대화에 전달할 때는 사용자가 편집한 내용만 보냅니다.

```html
<label>메모 <textarea id="memo"></textarea></label>
<button id="read">대화 가져오기</button>
<button id="write">대화에 전달</button>
<p id="status" role="status"></p>
<script>
  const memo = document.getElementById("memo");
  const info = document.getElementById("status");
  const read = document.getElementById("read");
  const write = document.getElementById("write");
  const connected = typeof window.galpi?.call === "function";
  read.disabled = write.disabled = !connected;
  if (!connected) info.textContent = "갈피 대화에서 실행하면 연계할 수 있습니다.";

  async function run(task) {
    read.disabled = write.disabled = true;
    try { info.textContent = await task(); }
    catch (e) { info.textContent = e.message || "요청을 마치지 못했습니다."; }
    finally { read.disabled = write.disabled = false; }
  }
  read.addEventListener("click", () => run(async () => {
    const {messages} = await window.galpi.call("chat.read");
    memo.value += messages.map(m => m.text).join("\n\n");
    return "선택한 내용을 추가했습니다.";
  }));
  write.addEventListener("click", () => run(async () => {
    await window.galpi.call("chat.write", {text:memo.value});
    return "대화 입력창에서 확인하세요.";
  }));
</script>
```

## 호출 표

`args`와 반환값은 JavaScript 값입니다. 표의 객체는 자료형 표기입니다. 직접 문자열로 변환하지 마세요.

| 등록 권한 | method | args | 성공 결과 |
|---|---|---|---|
| AI 호출 | `ai` | `{text:string}` | `{answer:string, model:string}` |
| 대화 읽기 | `chat.read` | `{}` | `{messages:Array<{role:"user"\|"assistant", text:string}>}` |
| 첨부 읽기 | `files.read` | `{}` | `{files:Array<{name:string, version:number, text:string}>}` |
| 대화에 전달 | `chat.write` | `{text:string}` | `true` |
| 자료원 조회 | `sources.read` | `{}` | `{source:string, title:string, body:string, version:string, url:string}` |
| 온편집 제안 | `document.propose` | `{action:"create"\|"edit", title:string, markdown:string}` | `true` |
| 개인 저장소 | `storage.get` | `{key:string}` | 저장된 JSON 값, 없으면 `null` |
| 개인 저장소 | `storage.set` | `{key:string, value:JSON값}` | `true` |
| 개인 저장소 | `storage.delete` | `{key:string}` | 삭제했으면 `true`, 항목이 없으면 `false` |

- **AI 호출**은 현재 모델에 최대 32,000자의 단일 요청을 전달합니다. 원대화나 첨부가 자동으로 포함되지 않습니다. 메모와 자료를 합치기 전 사용자에게 전송할 내용을 보여 주세요.
- **대화·첨부**는 현재 대화에서 보이는 메시지나 현재 첨부 중 사용자가 선택한 범위만 읽습니다. 첨부는 추출 텍스트를 합계 100,000자까지 받습니다. 입력 파일 원본이나 전체 보관함을 요청할 수 없습니다.
- **대화에 전달**은 최대 60,000자를 입력창에 넣습니다. 실제 질문 전송은 사용자가 결정합니다.
- **자료원 조회**는 갈피의 API·MCP 자료원 선택 화면을 열고 사용자가 고른 한 건을 받습니다. 검색 조건, 인증, 대상 자료원의 권한은 갈피에서 처리합니다. 결과를 재사용할 때 제목, 출처, 판본을 함께 보존하세요.
- **온편집 제안**은 `create`로 새 문서, `edit`으로 기존 문서 수정을 제안합니다. 새 문서에는 최대 60,000자의 Markdown을 넣을 수 있습니다. 기존 개인 문서는 온편집에서 바꿀 범위를 선택하세요. **선택한 글로 대화 → 수정**으로 범위를 고정할 수도 있습니다. 앱은 해당 범위를 대체할 일반 텍스트를 같은 문단 수로 최대 4,000자까지 제안할 수 있습니다. 앱에 원문이나 편집기 권한을 주지 않습니다. 제안한 내용은 사용자가 검토하고 승인해야 반영됩니다.
- **개인 저장소**는 계정과 플러그인별로 구분됩니다. 버전을 바꾸거나 이전 버전으로 돌아가도 저장값은 유지됩니다. 새 버전은 이전 버전의 값도 안전하게 처리하고, 형식 변경 전 사용자에게 확인하세요. 다른 사용자의 저장값을 가져올 수 없습니다. 키는 앞뒤 공백이 없는 표시 가능한 문자 1~128자입니다. 값은 UTF-8 JSON으로 항목당 최대 64 KiB, 키와 값을 합쳐 그 사용자의 해당 앱에서 최대 512 KiB입니다. 같은 키로 저장하면 덮어씁니다. 앱이 제거되거나 공유가 해제돼도 사용자의 저장값은 개인 계정에 남습니다. 재설치 직후에는 빈 저장소로 시작하며 사용자가 이전 자료를 직접 연결할 수 있습니다. 로그인 정보와 인증키는 저장하지 마세요.

## 실행해 보기

[업무 인계 예제 HTML](examples/handoff.html)은 위 7개 권한을 모두 사용하는 단일 파일입니다. 파일을 내려받아 별도 수정 없이 등록할 수 있습니다.

1. 미리보기에서 **메모로 작성**을 누르고 메모와 인계문이 편집되는지 확인합니다.
2. 모든 기능을 시험하려면 등록 시 일곱 권한을 선택하세요. 일부만 선택할 경우 허용하지 않은 연계 기능은 사용할 수 없습니다.
3. 대화에서 실행하고 필요한 대화·첨부·자료원을 직접 선택해 메모로 가져옵니다. 메모를 검토한 뒤 **AI로 작성**을 누릅니다. 작성하면 기존 인계문이 바뀝니다.
4. 인계문을 고치고 **대화에 전달**을 누르거나 **새 문서 제안** 또는 **수정 제안**을 선택합니다.
5. **저장**하면 업무명, 메모와 인계문을 내 계정에 저장합니다. **불러오기**는 현재 입력을 저장본으로 바꿉니다. **저장본 삭제** 후 **삭제 확인**을 눌러 지울 수 있습니다.
