import type {
  Approval,
  Binding,
  Capabilities,
  Destination,
  Export,
  OneditHostClient,
  OpenMetadata,
  Prepared,
  Proposal,
  ReadSelection,
  Scope,
  Snapshot,
  State,
  TargetEntry,
  TargetWindow,
} from "onedit-ai-host-sdk";
import { DraftError, errorCode, watchWorkingCopy, type DraftWrite } from "./checkpoint";
import { documentFallback, verifyFallback } from "./documentMarkdown";
import { PRESS_STYLE, pressSpec, verifyPress, type Press } from "./pressRelease";
import { formProposal, retained, scanForm, type BlockedForm, type FormCheck, type FormContext, type FormScope, type FormValue } from "./forms";

import { REPORT_STYLE, onePageReview, reportFit, reportProblem, reportSource, reportTitle, type Report } from "./publicReport";
declare const __ONEDIT_RELEASE__: string;
declare const __ONEDIT_FIT__: boolean;
const loadSDK = () => import("onedit-ai-host-sdk");
type Session = {
  checkpoints?: boolean;
  release: string;
  sessionId: string;
  sessionProof: string;
  permissions: Scope[];
  editorOrigin: string;
  ticket: string;
};
type Plan = { destination: Destination; operationId: string; name: string };
export type DeskItem = {slot:string; version:string|null; name:string; touched:number; edition:number|null; turn:string|null; source:string|null; base:string|null};
type OpenPlan = Plan & { recovered?:Pick<DeskItem,"version"|"slot"|"source"|"turn">; file: OpenMetadata; expiresAt: number; template?:string };
type Grant = { operationId: string; reviewId: string; digest: string; expiresAt: number };
export type Link = { id: string; name: string; version: number; turn: string | null };
export type TemplateFile = { id:string; name:string; version:number; method:string; workspace:string; handle:string; layout?:Press["layout"] };
export type Source = { resume?:DeskItem; id: string; name: string; template?:TemplateFile; from?:{id:string;answer:string} };
export type Choice = { answer: string; id: string; report?: Report; press?:Press } | Source;
export type Pin = { snapshot: Snapshot; read: ReadSelection; mode: "ask" | "edit" };
type Position = {kind: TargetWindow["kind"]; ordinal: number; ref: string};
export type WorkingEdit = {turn:string; target:Position};
type Paragraphs = {start:number; more:boolean; entries:{
  page:number|null; cell:TargetEntry["cell"]; text:string|null; bold:boolean;
}[]};
type WorkingCopy = {mode:"working"; binding:Binding; sessionId:string; transfer:true;
  body:Paragraphs; cell:Paragraphs};
export type WritingSpec = {key:string; sha256:string} | {template:string; example:string} | {reference:string};
export type ModelSelection =
  | { mode: "compose"; style?: typeof REPORT_STYLE; writing?: WritingSpec }
  | WorkingCopy
  | FormContext
  | { mode: "file"; binding: Binding; sessionId: string }
  | {
      mode: "ask" | "edit";
      binding: Binding;
      sessionId: string;
      snapshot: Snapshot;
      text: string;
      transfer: true;
      adjacent?: { before: string; after: string };
    };
type Check = { grant: Grant; binding: Binding } & (
  | { kind: "create"; plan: Plan; prepared: Prepared; turn: string; hasTitle: boolean; literalRules:number; quoteParagraphs:number; report?:Report; press?:Press }
  | { kind: "open"; plan: OpenPlan; bytes: ArrayBuffer; turn?:string }
  | { kind: "edit"; proposal: Proposal; place?:string }
  | FormCheck
);
type Review = Check | (BlockedForm & {binding:Binding; grant?:never})
  | {kind:"pressDraft"; press:Press; turn:string; answer:string; binding:Binding; grant?:never; mergeRejected?:boolean}
  | {kind:"reportDraft"; report:Report; binding:Binding; grant?:never; focus?:string;
     previous?:Pick<Prepared,"candidateId"|"expiresAt">};
export type Port = {
  kind: "body" | "cell";
  start: number;
  binding: Binding;
  more: boolean;
  entries: TargetEntry[];
};
export type Saved = { hostVersion: string; sha256: string; proof: string; name: string; version: number };
type UnknownOperation = { id: string; check: Check };
type ExportRef = Pick<Export, "exportId" | "binding" | "sha256" | "exportRevision">;
const friendly: Record<string, string> = {
  editor_draft_conflict: "다른 창에서 문서를 변경했습니다. 이 창의 변경을 다운로드한 후 최신 작업본을 다시 여세요.",
  editor_empty_required: "현재 문서를 닫은 후 임시본을 여세요.",
  DRAFT_CONFLICT: "다른 기기의 작업과 달라 임시 저장을 멈췄습니다. 변경 내용을 다운로드해 보관하세요.",
  editor_writing_changed: "작성 스킬이 바뀌었습니다. 최신 내용을 확인하고 다시 선택하세요.",
  editor_writing_selection: "지정한 자료를 확인하세요. 서식과 제출본은 서로 다른 파일이어야 합니다.",
  editor_writing_library: "기본 작성 스킬을 확인하지 못했습니다. 다른 문서 작업은 계속할 수 있습니다.",
  editor_writing_empty: "저장할 작성법의 내용을 확인하세요.",
  editor_template: "내용을 비운 편집 가능한 HWPX 파일을 선택하세요.",
  editor_template_gone: "서식 연결이나 원본 판본이 바뀌었습니다. 내 자료에서 판본을 확인하세요.",
  editor_template_save: "서식 사본을 먼저 저장한 뒤 새 문서에서 작업하세요.",
  editor_weekly_cover: "요약과 제출본의 순서 또는 판본이 다릅니다. 취합 목록과 요약을 다시 확인하세요.",
  editor_weekly_partial: "제출본에 일부만 추출된 파일이 있어 전체 요약을 만들 수 없습니다. 원본 취합은 가능합니다.",
  editor_weekly_file: "열 수 있는 HWPX 제출본을 두 개 이상 선택하세요.",
  editor_weekly_duplicate: "같은 원본을 두 번 선택했습니다. 파일과 판본을 확인해 주세요.",
  editor_weekly_changed: "제출본이나 판본이 바뀌었습니다. 목록에서 다시 선택하세요.",
  editor_weekly_runtime: "온편집의 취합 기능을 불러올 수 없습니다. 편집기 버전을 확인해 주세요.",
  editor_weekly_worker: "제출본을 함께 처리할 수 없습니다. 문서 구조와 크기를 확인하세요.",
  editor_weekly_size: "취합할 자료의 전체 용량이 문서 처리 범위를 넘었습니다.",
  editor_weekly_busy: "다른 문서를 취합하고 있습니다. 잠시 후 다시 시도하세요.",
  editor_weekly_integrity: "취합본과 원본의 본문 또는 표가 일치하지 않아 전달을 중단했습니다.",
  different_work_scope: "현재 업무와 자료의 범위가 다릅니다. 자료의 연결을 확인하세요.",
  press_missing: "제목과 본문을 확인해 주세요. 채팅의 원문은 보존됩니다.",
  press_time: "이전 배치에 입력한 시각이 남아 있습니다. 보도시점을 확인해 주세요.",
  press_merge: "온편집이 병합표가 있는 문서를 준비하지 못했습니다(INVALID_SPEC). 문안과 원본은 그대로입니다. 일반 표로 다시 미리 볼 수 있습니다.",
  press_markup: "본문에 복합 목록, 그림 또는 지원되지 않는 표시가 있습니다. 일반 문단이나 표로 정리해 주세요.",
  press_changed: "온편집에서 원문 또는 표의 배치를 확인하지 못했습니다. 적용하지 않았습니다.",
  press_layout: "온편집이 미리보기를 준비하지 못했습니다(prepareDocument · INVALID_SPEC). 문안은 그대로입니다. 표와 본문을 확인한 뒤 다시 시도하세요.",
  report_version: "이 온편집 버전은 보고서의 줄 수를 확인할 수 없습니다. 일반 한글 문서로 열어 직접 확인하세요.",
  report_one_page: "한 쪽 맞춤을 확인할 수 없습니다. 본문과 줄 간격을 다시 미리 보세요.",
  report_fit: "두 줄을 넘거나 조판을 확인하지 못한 항목을 검토하고 다시 미리 보세요.",
  report_layout: "보고서 형식이나 표·문단의 페이지 배치를 확인하지 못했습니다. 본문을 유지했으니 고친 뒤 다시 미리 보세요.",
  edit_preview: "선택한 범위의 서식이나 문서의 페이지 배치를 확인할 수 없어 적용하지 않았습니다. 선택을 확인하거나 편집기에서 직접 수정하세요.",
  editor_empty_range: "읽을 수 있는 문단이 없습니다. 시작 위치를 바꾸거나 문서에서 글을 선택하세요.",
  editor_unknown_target: "원문이나 수정할 위치를 확인하지 못했습니다. 변경하지 않았습니다. 문서에서 해당 글을 선택하세요.",
  form_scan_invalid: "표나 문단의 전체 구조를 확인하지 못했습니다. 원본과 작성 범위를 확인하세요.",
  form_too_large: "한 번에 확인할 수 있는 범위를 넘었습니다. ‘작성 구역’에서 표가 포함된 블록을 나눠 다시 요청하세요. 예를 들어 1:1-2는 1구역의 처음 두 블록입니다.",
  form_stale: "서식이나 대화가 변경되었거나 시간이 지났습니다. 최신 서식을 다시 읽어 주세요.",
  form_no_targets: "이 범위에 작성 가능한 단일 문단이나 셀이 없습니다. 중첩표·복수 문단·혼합 서식은 직접 편집하거나 다른 위치를 선택하세요.",
  form_invalid_answer: "안전하게 연결할 수 있는 서식 작성안을 받지 못했습니다. 문서는 변경되지 않았습니다.",
  form_value: "빈 값, 원문과 같은 값, 줄바꿈 또는 편집할 수 없는 항목이 있습니다.",
  form_batch_limit: "한 제안에 최대 16건, 각 4,000자, 전체 16,000자까지 작성할 수 있습니다.",
  TRANSACTION_ROLLED_BACK: "편집기가 변경을 모두 되돌렸습니다. 서식을 다시 읽어 주세요.",
  RECOVERY_REQUIRED: "문서 복구 상태를 확인할 수 없어 편집을 중단했습니다. 저장본을 확인한 뒤 문서를 다시 여세요.",
  editor_release_changed: "온편집 버전이 바뀌었습니다. 작업을 저장하고 갈피를 새로고침한 뒤 다시 여세요.",
  STALE_DOCUMENT: "문서가 변경되었습니다. 최신 문서에서 다시 선택하세요.",
  SOURCE_MISMATCH: "선택한 원문이 달라졌습니다. 수정할 부분을 다시 선택하세요.",
  UNSAVED_CHANGES: "먼저 작업 중인 문서를 저장하세요. 저장하지 않은 내용은 덮어쓰지 않습니다.",
  PREVIEW_EXPIRED: "미리보기 기한이 지났습니다. 최신 원문으로 다시 검토하세요.",
  NO_SELECTION: "온편집에서 수정할 글자를 먼저 선택하세요.",
  UNSUPPORTED_SELECTION:
    "본문 한 영역 또는 최상위 표 한 셀에서 문단별로 글자 서식이 같은 부분을 선택하세요. 중첩 표나 여러 셀은 함께 수정할 수 없습니다.",
  MIXED_FORMAT_UNSUPPORTED: "한 문단에 글자 서식이 섞여 있습니다. 같은 서식끼리 나누어 선택하세요.",
  COMPOSITION_IN_PROGRESS: "한글 입력을 마친 뒤 다시 선택하세요.",
  INVALID_APPROVAL: "검토한 판본과 일치하지 않습니다. 새 미리보기로 확인하세요.",
  FORMAT_MISMATCH: "파일 내용과 확장자가 다릅니다. 원본 HWP 또는 HWPX 파일을 확인하세요.",
  UNSUPPORTED_CAPABILITY: "현재 편집기에서 지원하지 않는 기능입니다.",
  TIMEOUT: "편집기 응답이 지연되고 있습니다. 문서 상태를 확인하세요.",
  OPERATION_NOT_FOUND: "적용 기록을 찾지 못했습니다. 문서 상태와 저장본을 확인하세요.",
  editor_quote_structure: "인용문을 일반 문단으로 옮길 수 없습니다. 원문의 인용 표시(>)를 풀고 표·목록·코드와 구분해 주세요.",
  INVALID_SPEC:
    "지원하는 문서 형식을 확인하세요. 제목·문단·목록·일반 표를 사용할 수 있습니다. HTML과 코드 블록은 지원하지 않습니다.",
  editor_access_changed: "접근 권한이 바뀌었습니다. 자료 권한을 확인하고 문서를 다시 여세요.",
  editor_changed: "문서가 바뀌었습니다. 최신 위치를 다시 선택하세요.",
  editor_selection: "선택 원문이나 문단 경계가 맞지 않습니다. 범위와 줄 수를 확인하세요.",
  editor_preview_expired: "검토 시간이 지났습니다. 문서를 다시 확인하세요.",
  editor_file_permission: "이 자료의 모델 전송이 허용되지 않았습니다. 내 대화 메뉴의 내 자료에서 확인하세요.",
  editor_save_conflict: "다른 곳에서 먼저 저장했습니다. 현재 작업을 HWPX로 내려받고 최신 판본을 다시 여세요.",
  editor_save_pending: "이전 저장 결과를 확인해야 합니다. 자료에서 저장본을 확인하세요.",
  editor_size: "온편집에서 한 번에 주고받을 수 있는 문서 크기는 30MiB입니다.",
  editor_too_long: "온편집 문서 생성 한도인 512KiB를 넘습니다. 내용을 나누어 주세요.",
  editor_session: "편집 연결이 만료됐습니다. 이 화면에서 원문을 보존한 뒤 최신 저장본을 다시 여세요.",
  editor_export: "저장 파일의 길이, 해시 또는 HWPX 내용을 확인하지 못했습니다.",
  editor_index_failed: "자료 색인을 완료하지 못했습니다. 편집 내용을 보존한 채로 다시 시도하세요.",
  UNSUPPORTED_UNSAFE_FILE:
    "온편집이 이 파일을 안전하게 열 수 없습니다. 지원 형식, 암호 및 문서 손상을 확인하세요.",
  CONTENT_LIMIT_EXCEEDED:
    "문서 또는 선택 범위가 지원 한도를 초과했습니다. 선택은 4,000자·64문단까지 가능합니다.",
  PERMISSION_DENIED: "온편집 연결 권한을 확인할 수 없습니다. 로그인과 문서 권한을 확인하세요.",
};
export function explain(e: unknown) {
  const x = e as { code?: string; message?: string };
  const key = x.code || x.message || "";
  return (
    friendly[key] ||
    (x.message && !key.startsWith("editor_")
      ? x.message
      : "온편집 요청을 확인하지 못했습니다. 문서 상태를 확인하세요.")
  );
}
async function checkResponse(r: Response) {
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    throw Error(typeof data.detail === "string" ? data.detail : "온편집 연결을 확인하세요.");
  }
  return r;
}
// The editor session stays bound to the document's storage route even when
// another model answers a question about the same working copy.
export type HostAccess = { apiRoot: string; headers: Record<string, string> };
export async function hostApi<T>({ apiRoot, headers }: HostAccess, method: string, p: unknown): Promise<T> {
  return (
    await checkResponse(
      await fetch(apiRoot + "/onedit/" + method, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(p),
        cache: "no-store",
        redirect: "error",
      }),
    )
  ).json();
}
async function hash(data: ArrayBuffer) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}
export function same(a: Binding, b: Binding) {
  return (
    a.documentInstanceId === b.documentInstanceId &&
    a.documentId === b.documentId &&
    a.workingCopyId === b.workingCopyId &&
    a.hostVersion === b.hostVersion &&
    a.mutationRevision === b.mutationRevision
  );
}
function requireSame(a: Binding, b: Binding) {
  if (!same(a, b)) throw Error("STALE_DOCUMENT");
}
function checkPin(snap: Snapshot) {
  if (snap.expiresAt <= Date.now()) throw Error("PREVIEW_EXPIRED");
}
export class Editor {
  client!: OneditHostClient;
  state?: State;
  caps?: Capabilities;
  review?: Review;
  pin?: Pin;
  window?: Port;
  operation?: UnknownOperation;
  pendingSave?: ExportRef;
  recoveryRequired = false;
  private unusedExport?: ExportRef;
  private writer?: Awaited<ReturnType<typeof watchWorkingCopy>>;
  private written?: Binding;
  private paused = false;
  needsSave = false;
  edited = false;
  draftIssue = "";
  get unsaved() { return this.needsSave || !!this.state?.dirty; }
  get draftLabel() {
    if (this.draftIssue) return this.draftIssue;
    if (this.state && this.written && same(this.state.binding,this.written) && this.unsaved)
      return this.needsSave && !this.edited ? "복원한 임시본" : "임시 저장됨";
    return this.writer && this.unsaved ? "임시 저장 대기 중" : "";
  }
  get canBackUp() { return !!this.writer && !this.writer.stopped; }
  private async putDraft(draft:DraftWrite,signal:AbortSignal) {
    const {bytes, ...claims}=draft;
    const response=await fetch(this.auth.apiRoot+"/onedit/checkpoint",{
      method:"POST", body:bytes, cache:"no-store", redirect:"error", signal,
      headers:{ ...this.auth.headers, "Content-Type":"application/octet-stream",
        "X-Onedit-Export":JSON.stringify({sessionId:this.session.sessionId,...claims}) },
    });
    if (response.status===409) throw new DraftError("DRAFT_CONFLICT");
    return (await checkResponse(response)).json();
  }
  private async pause() {
    const old=this.writer;
    this.writer=undefined;
    this.paused=true;
    await old?.stop();
  }
  private async watch() {
    if (!this.session.checkpoints || this.closed || this.templateCopy || !this.state || this.pendingSave) return;
    try {
      this.paused=false;
      const binding=(await this.sync()).binding;
      const head=await this.call<{slot:string;version:string|null}>("checkpoint-start",{binding});
      if (this.closed) return;
      const writer=await watchWorkingCopy(this.client,{...head,binding,
        put:(data,signal)=>this.putDraft(data,signal),
        notify:notice=>{
          if (this.closed || this.paused) return;
          if (notice.kind==="stored") { this.written=notice.result.binding; this.draftIssue=""; }
          else if (notice.kind==="stopped" && !["STOPPED","WORKING_COPY_CHANGED","BASE_VERSION_CHANGED"].includes(notice.code))
            this.draftIssue=notice.code==="DRAFT_CONFLICT" ? friendly.DRAFT_CONFLICT : "임시 저장이 중지되었습니다. 문서를 저장하거나 다운로드하세요.";
          this.changed();
        },
      });
      if (this.closed) { await writer.stop(); return; }
      this.writer=writer;
      this.draftIssue="";
    } catch (error) {
      this.draftIssue=(error as Error).message==="editor_draft_conflict"
        ? friendly.editor_draft_conflict : "임시본 연결 실패 · 문서를 저장하거나 다운로드하세요.";
    } finally { this.changed(); }
  }
  async flushDraft() {
    if (!this.writer || this.writer.stopped) throw Error(this.draftIssue || "임시 저장을 확인하지 못했습니다.");
    try {
      const check=await this.writer.flush();
      const current=await this.sync();
      requireSame(check.binding,current.binding);
    } catch (error) {
      throw Error(this.draftIssue || friendly[errorCode(error)] || "편집이 끝나면 다시 시도하세요. 임시 저장을 확인하지 못했습니다.", {cause: error});
    }
  }
  source?: string;
  sourceTurn?: string;
  templateCopy = false;
  name = "";
  message = "";
  invalid = "";
  working = false;
  connected = false;
  closed = false;
  private unlisten?: () => void;
  private clock = 0;
  private finish?: (e?: Error) => void;
  constructor(
    private auth: HostAccess,
    readonly chat: string,
    readonly session: Session,
    private changed: () => void,
  ) {}
  static async start(auth: HostAccess, chat: string, changed: () => void) {
    const sdk = await loadSDK();
    const info = await hostApi<Session>(auth, "session", {
      chat, release: __ONEDIT_RELEASE__, ...("previewFormEdits" in sdk.methods ? {forms:true} : {}),
    });
    if (info.release !== __ONEDIT_RELEASE__) throw Error("editor_release_changed");
    const u = new URL(info.editorOrigin);
    if (u.origin !== info.editorOrigin || u.protocol !== "https:" || u.origin === location.origin)
      throw Error("편집기 주소를 확인하세요.");
    return new Editor(auth, chat, info, changed);
  }
  get canFitPage() {
    const notes=(this.caps as {notes?:string[]}|undefined)?.notes;
    return typeof __ONEDIT_FIT__!=="undefined" && __ONEDIT_FIT__ &&
      !!notes?.includes(REPORT_STYLE) && notes.includes("fit-one-page-v1");
  }
  get canFillForm() {
    return (this.session.permissions as string[]).includes("form-fill-v1")
      && ["listTargets","previewFormEdits","applyProposal","discardProposal"].every(
        m => (this.caps?.methods as string[]|undefined)?.includes(m));
  }
  get canLink() {
    return !this.templateCopy && ["listTargets","pinTarget","readSelection","previewEdits","applyProposal"].every(
      m => (this.caps?.methods as string[]|undefined)?.includes(m));
  }
  private call<T>(method: string, body: object = {}) {
    return hostApi<T>(this.auth, method, { sessionId: this.session.sessionId, ...body });
  }
  connect(frame: HTMLIFrameElement) {
    const { editorOrigin, permissions, sessionId } = this.session;
    return new Promise<void>((resolve, reject) => {
      let waiting = true;
      const timer = window.setTimeout(
        () => finish(Error("편집기가 준비되지 않았습니다. 연결과 쿠키 설정을 확인하세요.")),
        45000,
      );
      const finish = (e?: Error) => {
        window.clearTimeout(timer);
        window.removeEventListener("message", receive);
        this.finish = undefined;
        if (e) reject(e);
        else resolve();
      };
      this.finish = finish;
      const receive = async (e: MessageEvent) => {
        if (!waiting || this.closed || e.origin !== editorOrigin || e.source !== frame.contentWindow) return;
        if (e.data?.type === "galpi-pending") {
          frame.contentWindow!.postMessage({ type: "galpi-admit", ticket: this.session.ticket }, editorOrigin);
          this.session.ticket = "";
          return;
        }
        if (e.data?.type === "galpi-denied") return finish(Error("편집기 연결 승인이 거절되었습니다."));
        if (e.data?.type !== "galpi-ready") return;
        waiting = false;
        try {
          const { OneditHostClient } = await loadSDK();
          const { client, connected } = await OneditHostClient.connect(frame, editorOrigin, {
            permissions,
            sessionId,
            sessionProof: this.session.sessionProof,
            checkedOpen: true,
          });
          this.session.sessionProof = "";
          if (this.closed) {
            client.close();
            return;
          }
          this.client = client;
          if (!permissions.every((p) => connected.permissions.includes(p)))
            throw Error("편집 권한이 부족합니다.");
          this.unlisten = client.subscribe((evt) => {
            if (evt.event === "session-closed") {
              this.connected = false;
              this.invalid = "편집 연결이 종료되었습니다.";
              this.changed();
              return;
            }
            if (evt.event === "resync-required") {
              this.clearSelection("상태를 다시 확인했습니다. 수정할 곳을 다시 선택하세요.");
              void this.sync().catch((e) => {
                this.invalid = explain(e);
                this.changed();
              });
            } else if (evt.state) this.observe(evt.state);
          });
          this.caps = await client.request("getCapabilities", {});
          if (!this.caps.methods.includes("releaseExport"))
            throw Error("편집기와 SDK의 버전이 다릅니다. 연결을 확인하세요.");
          await this.sync();
          this.connected = true;
          this.clock = window.setInterval(() => {
            if (!this.closed && this.connected && document.visibilityState === "visible")
              void this.call("renew").catch((e) => {
                this.invalid = explain(e);
                this.changed();
              });
          }, 240000);
          this.changed();
          finish();
        } catch (err) {
          finish(err as Error);
        }
      };
      window.addEventListener("message", receive);
      frame.src = editorOrigin + "/galpi-connect";
    });
  }
  close() {
    if (this.closed) return;
    this.closed = true;
    void this.pause().catch(()=>{});
    this.finish?.(Error("편집 연결이 취소됐습니다."));
    this.unlisten?.();
    this.client?.close();
    window.clearInterval(this.clock);
    void fetch(this.auth.apiRoot + "/onedit/close", {
      method: "POST",
      headers: { ...this.auth.headers, "Content-Type": "application/json" },
      body: JSON.stringify({ sessionId: this.session.sessionId }),
      keepalive: true,
      redirect: "error",
    }).catch(() => {});
  }
  private observe(state: State) {
    if (this.closed) return;
    if (this.state && (!same(state.binding, this.state.binding) ||
      (state.hasSelection && this.state.selectionRevision !== state.selectionRevision))) this.message = "";
    if (this.name && state.dirty && this.state?.binding.documentInstanceId===state.binding.documentInstanceId &&
        state.binding.mutationRevision>this.state.binding.mutationRevision) this.edited=true;
    this.state = state;
    if (
      (this.pin && !same(this.pin.snapshot.binding, state.binding)) ||
      (this.window && !same(this.window.binding, state.binding)) ||
      (this.review && !same(this.review.binding, state.binding))
    ) {
      this.clearSelection(this.working ? "" : "문서가 바뀌었습니다. 필요한 부분을 다시 선택하세요.");
    }
    this.changed();
  }
  clearSelection(message = "") {
    this.pin = undefined;
    this.window = undefined;
    this.review = undefined;
    this.invalid = message;
    this.changed();
  }
  async sync() {
    const s = await this.client.request("getState", {});
    this.observe(s);
    return s;
  }
  async run<T>(action: () => Promise<T>): Promise<T> {
    if (this.working) throw Error("다른 문서 작업이 진행 중입니다.");
    if (this.recoveryRequired) throw Error("RECOVERY_REQUIRED");
    this.working = true;
    this.invalid = "";
    this.message = "";
    this.changed();
    try {
      return await action();
    } catch (e) {
      if ((e as {code?:string}).code === "RECOVERY_REQUIRED" ||
          (e as Error).message === "RECOVERY_REQUIRED") this.recoveryRequired=true;
      this.invalid = explain(e);
      throw e;
    } finally {
      this.working = false;
      this.changed();
    }
  }
  async editReport(report: Report, focus?:string) {
    const current=this.review;
    if (current?.kind!=="create" || current.report!==report) throw Error("PREVIEW_EXPIRED");
    await this.cancel();
    requireSame(current.binding,(await this.sync()).binding);
    const {candidateId,expiresAt}=current.prepared;
    this.review={kind:"reportDraft",report,binding:current.binding,focus,previous:{candidateId,expiresAt}};
  }
  async togglePageFit(report: Report) {
    if (!this.canFitPage || report.onePage==="summary") throw Error("report_one_page");
    await this.editReport(report);
    await this.prepare({id:report.id,answer:report.answer,
      report:{...report,onePage:report.onePage ? undefined : "requested"}});
  }
  async prepare(choice: Choice) {
    if (this.operation) throw Error("먼저 이전 적용 결과를 확인하세요.");
    if (this.pendingSave) throw Error("editor_save_pending");
    const draft=this.review?.kind==="reportDraft" ? this.review : undefined;
    const pressDraft=this.review?.kind==="pressDraft" ? this.review : undefined;
    const state = await this.sync(),
      binding = state.binding;
    if (state.dirty || this.needsSave) throw Error("UNSAVED_CHANGES");
    if (draft) requireSame(draft.binding,binding);
    if (pressDraft) {
      requireSame(pressDraft.binding,binding);
      if (!("answer" in choice) || choice.id!==pressDraft.turn || choice.answer!==pressDraft.answer)
        throw Error("STALE_DOCUMENT");
    }
    await this.cancel();
    if ("answer" in choice) {
      const report=choice.report;
      const press=choice.press;
      if (press && report) throw Error("INVALID_SPEC");
      if (press) {
        this.review={kind:"pressDraft",press,turn:choice.id,answer:choice.answer,binding};
        if (!pressDraft) return;
      }
      const spec=press && pressSpec(press);
      const markdown=report ? reportSource(report.markdown) : choice.answer;
      let supersedesPreparedId:string|undefined;
      if (report) {
        // Only a local re-preview of this answer can retire its own pending
        // handle. Never carry the old approval, a document ID or a model value.
        const previous=draft?.report.id===choice.id ? draft.previous : undefined;
        this.review={kind:"reportDraft",report,binding,previous};
        if (reportProblem(report.markdown)) return;
        const caps=this.caps as {notes?:string[]}|undefined;
        if (!caps?.notes?.includes(REPORT_STYLE)) throw Error("report_version");
        if (report.onePage==="requested" && !this.canFitPage) throw Error("report_one_page");
        if (caps.notes.includes("supersede-public-report-v1") && previous && previous.expiresAt>Date.now())
          supersedesPreparedId=previous.candidateId;
      }
      const bytes = new TextEncoder().encode(choice.answer);
      if (bytes.byteLength > 524288) throw Error("editor_too_long");
      const plan = await this.call<Plan>("plan", {
        binding,
        kind: "create",
        turn: choice.id,
        hash: await hash(bytes.buffer),
        ...(report ? {presentation:{style:REPORT_STYLE,title:reportTitle(report.markdown)}} : {}),
        ...(press ? {presentation:{style:PRESS_STYLE,title:[...press.title.trim()].slice(0,120).join("")}} : {}),
      });
      const prepare = (markdown:string) => this.client.request(
        "prepareDocument",
        { destination: plan.destination, replaceDirty: false,
          ...(spec ? {spec} : report ? {markdown, reportMode:REPORT_STYLE,
            ...(report.onePage && this.canFitPage ? {fitPage:"uniform-line-spacing" as const} : {}),
            ...(supersedesPreparedId ? {supersedesPreparedId} : {})} : {markdown}) },
        { binding },
      );
      let literalRules = 0, quoteParagraphs = 0;
      const prepared = await prepare(markdown).catch(async (err:unknown) => {
        if ((err as {code?:string}).code!=="INVALID_SPEC") throw err;
        if (spec) {
          const grid=spec.blocks.some(b=>"grid" in b);
          if (grid && this.review?.kind==="pressDraft") this.review.mergeRejected=true;
          throw Error(grid ? "press_merge" : "press_layout");
        }
        const copy=documentFallback(markdown);
        if (!copy) throw err;
        requireSame(binding,(await this.sync()).binding);
        const draft=await prepare(copy.markdown);
        verifyFallback(copy,draft.blocks);
        literalRules=copy.markers.length;
        quoteParagraphs=copy.paragraphs.length;
        return draft;
      }).catch((err:unknown) => {
        if (report) {
          // An unsafe input leaves the previous handle intact. An ambiguous
          // response or an expired handle is never reused.
          if ((err as {code?:string}).code==="INVALID_SPEC") throw Error("report_layout");
          if (this.review?.kind==="reportDraft") this.review.previous=undefined;
        }
        throw err;
      });
      requireSame(binding, (await this.sync()).binding);
      if (report && this.review?.kind==="reportDraft")
        this.review.previous={candidateId:prepared.candidateId,expiresAt:prepared.expiresAt};
      if (spec) verifyPress(spec,prepared.blocks);
      else if (!prepared.blocks.length || prepared.blocks.some((b) => b.kind === "table" && !("rows" in b)))
        throw Error("INVALID_SPEC");
      const grant = await this.call<Grant>("review", {
        kind: "create",
        operationId: plan.operationId,
        binding,
        preview: {
          candidateId: prepared.candidateId,
          bytesHash: prepared.bytesHash,
          previewDigest: prepared.previewDigest,
          replaceDirty: prepared.replaceDirty,
          destination: prepared.destination,
          expiresAt: prepared.expiresAt,
          layout: prepared.layout,
          warnings: prepared.warnings,
          // Host 1.0 appends the complete preview to its digest only for a grid.
          ...(spec && prepared.blocks.some(b=>"grid" in b) ? {blocks:prepared.blocks} : {}),
        },
      });
      this.review = {
        kind: "create",
        plan,
        prepared,
        literalRules,
        quoteParagraphs,
        grant,
        binding,
        turn: choice.id,
        report,
        press,
        hasTitle: /^#{1,6}\s/.test(markdown.trimStart()),
      };
    } else {
      const template=choice.template, from=template && choice.from;
      const resume=choice.resume;
      const plan = await this.call<OpenPlan>("plan", { binding, kind: "open",
        ...(resume?.version ? {resume:{slot:resume.slot, version:resume.version}} : {source:choice.id}),
        ...(template ? {template:template.handle, workspace:template.workspace} : {}),
        ...(from ? {turn:from.id, hash:await hash(new TextEncoder().encode(from.answer).buffer)} : {}),
      });
      if (plan.template!==template?.handle) throw Error("editor_template_gone");
      if ((resume?.version || undefined)!==plan.recovered?.version ||
        (plan.recovered && plan.recovered.slot!==resume?.slot)) throw Error("editor_draft_conflict");
      const caps = this.caps!,
        format = plan.file.format;
      if (
        !caps.methods.includes("openDocument") ||
        !caps.formats.open.includes(format) ||
        !caps.openPolicy?.scopes.includes("edit") ||
        caps.openPolicy.availability !== "guarded"
      )
        throw Error("검증된 파일 열기가 지원되지 않습니다. 기존 문서는 유지됩니다.");
      const url = this.auth.apiRoot + "/files/" + encodeURIComponent(choice.id) + "/download";
      const bytes = await (
        await checkResponse(plan.recovered ?
          await fetch(this.auth.apiRoot+"/onedit/checkpoint-open",{method:"POST",redirect:"error",cache:"no-store",
            headers:{...this.auth.headers,"Content-Type":"application/json"},
            body:JSON.stringify({sessionId:this.session.sessionId,operationId:plan.operationId})}) :
          await fetch(url, { headers: this.auth.headers, cache: "no-store", redirect: "error" }))
      ).arrayBuffer();
      if (bytes.byteLength !== plan.file.byteLength || (await hash(bytes)) !== plan.file.sha256)
        throw Error("원본 크기나 해시가 일치하지 않습니다.");
      const { openApprovalDigest } = await loadSDK();
      const previewDigest = await openApprovalDigest(
        this.session.sessionId,
        plan.operationId,
        binding,
        plan.file,
        plan.expiresAt,
      );
      requireSame(binding, (await this.sync()).binding);
      const grant = await this.call<Grant>("review", {
        kind: "open",
        binding,
        operationId: plan.operationId,
        preview: { previewDigest, expiresAt: plan.expiresAt },
      });
      this.review = { kind: "open", plan, bytes, grant, binding, turn:from?.id ?? plan.recovered?.turn ?? undefined };
    }
    this.changed();
  }
  async cancel() {
    const item = this.review;
    this.review = undefined;
    if (item) {
      if(item.kind==="form") {
        await this.invalidateForm(item);
        await this.call("form-cancel",{binding:item.binding,scanId:item.scanId}).catch(()=>{});
      } else if (item.grant) {
        await this.call("discard", { reviewId: item.grant.reviewId }).catch(() => {});
        if (item.kind === "edit")
          await this.client
            .request("discardProposal", { proposalId: item.proposal.proposalId }, { binding: item.binding })
            .catch(() => {});
      }
    }
    await this.release();
  }
  async release() {
    const snap = this.pin?.snapshot;
    this.pin = undefined;
    this.changed();
    if (snap)
      await this.client
        .request("releaseSnapshot", { snapshotId: snap.snapshotId }, { binding: snap.binding })
        .catch(() => {});
  }
  private async read(snapshot: Snapshot) {
    checkPin(snapshot);
    const read = await this.client.request(
      "readSelection",
      {
        snapshotId: snapshot.snapshotId,
        context: { before: 120, after: 120 },
      },
      { binding: snapshot.binding },
    );
    if ((read.context && read.context.readOnly !== true) ||
        (await hash(new TextEncoder().encode(read.text).buffer)) !== snapshot.sourceSha256)
      throw Error("SOURCE_MISMATCH");
    return read;
  }
  async capture(target?: string) {
    const old = this.pin;
    const binding = (await this.sync()).binding;
    if (target) {
      if (!this.window?.entries.some((v) => v.supported && v.id === target)) throw Error("STALE_DOCUMENT");
      requireSame(binding, this.window.binding);
      await this.call("targets", { method: "pinTarget", query: { id: target }, binding });
    }
    const snap = target
      ? await this.client.request("pinTarget", { id: target }, { binding })
      : await this.client.request("captureSelection", {}, { binding });
    try {
      const read = await this.read(snap);
      requireSame(binding, (await this.sync()).binding);
      this.pin = { read, snapshot: snap, mode: "edit" };
      this.window = undefined;
    } catch (err) {
      await this.client
        .request("releaseSnapshot", { snapshotId: snap.snapshotId }, { binding: snap.binding })
        .catch(() => {});
      throw err;
    }
    if (old)
      await this.client
        .request("releaseSnapshot", { snapshotId: old.snapshot.snapshotId }, { binding: old.snapshot.binding })
        .catch(() => {});
    this.changed();
    return this.pin;
  }
  async find(kind: TargetWindow["kind"], start: number) {
    const binding = (await this.sync()).binding,
      query = { kind, start, count: 8 };
    this.window = await this.targets(binding,query);
    this.changed();
  }
  private async targets(binding:Binding,query:TargetWindow) {
    if (!this.caps?.methods.includes("listTargets") || !this.caps.methods.includes("pinTarget"))
      throw Error("문단 조회가 지원되지 않습니다. 편집기에서 선택하세요.");
    await this.call("targets", { method: "listTargets", query, binding });
    const list = await this.client.request("listTargets", query, { binding });
    requireSame(binding, list.binding);
    if (list.entries.some((entry,i)=>entry.ordinal!==query.start+i)) throw Error("STALE_DOCUMENT");
    return { ...list, kind:query.kind, start:query.start };
  }
  async workingContext(range:string,instance:string):Promise<WorkingCopy> {
    const state=await this.sync(), binding=state.binding;
    if (!this.canLink || state.readonly || state.composition || this.pendingSave || this.review ||
        instance!==binding.documentInstanceId) throw Error("STALE_DOCUMENT");
    if (!/^[1-9]\d{0,4}(?:,[1-9]\d{0,4})?$/.test(range))
      throw Error("본문과 표의 시작 문단 번호를 입력하세요. 예시 1,65");
    const [body,cell=body]=range.split(",").map(Number);
    // Native windows are at most 8 entries. Never send handles to the model or retain them in chat.
    const lane=async (kind:TargetWindow["kind"],start:number):Promise<Paragraphs>=>{
      const entries:Paragraphs["entries"]=[];
      let more=true;
      while (more && entries.length<64 && start+entries.length<=100000) {
        const w=await this.targets(binding,{kind,start:start+entries.length,count:Math.min(8,100001-start-entries.length)});
        if (!w.entries.length && w.more) throw Error("STALE_DOCUMENT");
        entries.push(...w.entries.map(t=>({page:t.page,cell:t.cell,text:t.supported?t.text:null,
                                            bold:t.supported&&t.format.bold})));
        more=w.more;
      }
      return {start,entries,more};
    };
    const result={body:await lane("body",body),cell:await lane("cell",cell)};
    requireSame(binding,(await this.sync()).binding);
    return {mode:"working",sessionId:this.session.sessionId,binding,transfer:true,...result};
  }
  async proposeWorking(doc:WorkingCopy,edit:WorkingEdit) {
    const {target,turn}=edit;
    const {kind,ordinal}=target;
    requireSame(doc.binding,(await this.sync()).binding);
    const source=doc[kind].entries[ordinal-doc[kind].start];
    const w=await this.targets(doc.binding,{kind,start:ordinal,count:1});
    const t=w.entries[0];
    if (!source || !t?.supported || t.text!==source.text || JSON.stringify(t.cell)!==JSON.stringify(source.cell))
      throw Error("SOURCE_MISMATCH");
    // Only the last native window is valid. Re-pin before using the ordinary, approved edit path.
    this.window=w;
    try {
      const pin=await this.capture(t.id);
      requireSame(doc.binding,pin.snapshot.binding);
      if (pin.read.text!==source.text) throw Error("SOURCE_MISMATCH");
      const {replacement}=await this.call<{replacement:string}>("working-pin",
        {turn,target,binding:doc.binding,snapshot:pin.snapshot});
      const where=t.cell
        ? "표 안 문단 "+ordinal+" · "+t.cell.row+"행 "+t.cell.column+"열" : "본문 문단 "+ordinal;
      await this.propose(pin,replacement,(t.page ? t.page+"쪽 · " : "")+where);
    } catch(err) {
      await this.release();
      if ((err as {code?:string}).code==="UNSUPPORTED_SELECTION")
        throw Error("온편집에서 이 범위의 서식이나 조판 보존을 확인하지 못했습니다. 적용하지 않았습니다. 원문과 대화의 수정안을 확인하세요.", {cause: err});
      throw err;
    } finally {
      this.window=undefined;
    }
  }
  async context(pin: Pin): Promise<ModelSelection> {
    const binding = (await this.sync()).binding;
    if (pin !== this.pin) throw Error("STALE_DOCUMENT");
    requireSame(pin.snapshot.binding, binding);
    const read = await this.read(pin.snapshot);
    const adjacent = read.context;
    if (
      read.text !== pin.read.text ||
      adjacent?.before !== pin.read.context?.before ||
      adjacent?.after !== pin.read.context?.after
    )
      throw Error("SOURCE_MISMATCH");
    return {
      sessionId: this.session.sessionId,
      binding,
      mode: pin.mode,
      text: read.text,
      snapshot: pin.snapshot,
      transfer: true,
      ...(adjacent && (adjacent.before || adjacent.after)
        ? { adjacent: { before: adjacent.before, after: adjacent.after } }
        : {}),
    };
  }
  async propose(pin: Pin, replacement: string,place?:string) {
    const binding = (await this.sync()).binding;
    requireSame(pin.snapshot.binding, binding);
    if (this.pin !== pin) throw Error("STALE_DOCUMENT");
    const { snapshot, read } = pin;
    if (
      !replacement.trim() ||
      [...replacement].length > 4000 ||
      replacement.split("\n").length !== read.text.split("\n").length
    )
      throw Error("수정안의 문단 수 또는 길이가 맞지 않습니다. 줄 수를 유지해 다시 요청하세요.");
    if (read.text === replacement) throw Error("수정안이 원문과 같습니다. 문서는 그대로입니다.");
    const proposal = await this.client.request(
      "previewEdits",
      {
        snapshotId: snapshot.snapshotId,
        targetId: snapshot.targetId,
        replacement,
      },
      { binding },
    ).catch((err:unknown)=>{
      if ((err as {code?:string}).code==="UNSUPPORTED_SELECTION") throw Error("edit_preview");
      throw err;
    });
    try {
      requireSame(binding, (await this.sync()).binding);
      if (
        proposal.before !== read.text ||
        proposal.after !== replacement ||
        proposal.sourceSha256 !== snapshot.sourceSha256 ||
        proposal.targetId !== snapshot.targetId ||
        proposal.formatDigest !== snapshot.formatDigest
      )
        throw Error("SOURCE_MISMATCH");
      const grant = await this.call<Grant>("review", { kind: "edit", binding, preview: proposal });
      this.review = { kind: "edit", binding, proposal, grant, place };
      this.changed();
    } catch (err) {
      await this.client
        .request("discardProposal", { proposalId: proposal.proposalId }, { binding })
        .catch(() => {});
      throw err;
    }
  }
  async formContext(sections:FormScope, instance:string):Promise<FormContext> {
    const state=await this.sync(), binding=state.binding;
    if (!this.canFillForm || state.readonly || this.pendingSave || this.operation || this.review ||
        state.composition || instance!==binding.documentInstanceId) throw Error("form_stale");
    let scanId:string;
    try {
      const caps=this.caps as {notes?:string[]}|undefined;
      scanId=await scanForm(this.client,this.call.bind(this),binding,sections,
                           caps?.notes?.includes("form-cell-ranges-v1")===true);
    } catch(err) {
      if ((err as {code?:string}).code==="CONTENT_LIMIT_EXCEEDED") throw Error("form_too_large", {cause: err});
      throw err;
    }
    requireSame(binding,(await this.sync()).binding);
    return {mode:"form",sessionId:this.session.sessionId,binding,scanId,transfer:true};
  }
  invalidateForm(item:Extract<Review,{kind:"form"}>) {
    // An edited review is never eligible again, even if the user restores the old value.
    if (!item.grant) return item.invalidating ??= Promise.resolve();
    return item.invalidating ??= Promise.all([
      this.call("discard",{reviewId:item.grant.reviewId}),
      this.client.request("discardProposal",{proposalId:item.proposal.proposalId},{binding:item.binding}),
    ]).then(()=>{}).catch(()=>{ /* New previews supersede old grants on the server. */ });
  }
  async previewForm(binding:Binding, turn:string, values:FormValue[]|null=null) {
    if (!this.canFillForm || this.operation || this.pendingSave) throw Error("form_stale");
    requireSame(binding,(await this.sync()).binding);
    if (this.review?.kind==="form") await this.invalidateForm(this.review);
    const notes=(this.caps as {notes?:string[]}|undefined)?.notes;
    const item=await formProposal(this.client,this.call.bind(this),binding,turn,values,
      notes?.includes("form-layout-review-v1")===true,notes?.includes("form-review-lifecycle-v1")===true);
    if(!item.proposal) {
      requireSame(binding,(await this.sync()).binding);
      this.review={...item,binding};
      this.changed();
      return;
    }
    const {proposal}=item;
    try {
      requireSame(binding,(await this.sync()).binding);
      const grant=await this.call<Grant>("review",{kind:"form",binding,preview:proposal});
      requireSame(binding,(await this.sync()).binding);
      this.review={...item,binding,grant};
      this.changed();
    } catch(err) {
      await this.client.request("discardProposal",{proposalId:proposal.proposalId},{binding}).catch(()=>{});
      throw err;
    }
  }
  async approve() {
    const item = this.review;
    if (!item?.grant || this.operation) throw Error("PREVIEW_EXPIRED");
    if (item.kind==="create" && item.press && item.prepared.layout.overflow !== false) throw Error("press_layout");
    if (item.kind==="create" && item.report) {
      if (onePageReview(item.report,item.prepared.layout,this.canFitPage)?.ok===false) throw Error("report_one_page");
      const fit=reportFit(item.prepared,item.report.markdown);
      if (!fit.valid || fit.issues.length || item.prepared.layout.overflow !== false) throw Error("report_fit");
    }
    const { binding, grant } = item;
    const current = await this.sync();
    requireSame(binding, current.binding);
    if (item.kind !== "edit" && item.kind !== "form" && current.dirty) throw Error("UNSAVED_CHANGES");
    if (item.kind==="form" && item.invalidating) throw Error("form_stale");
    const op = grant.operationId;
    if (grant.expiresAt <= Date.now()) throw Error("PREVIEW_EXPIRED");
    const approval = await this.call<Approval>("approve", { ...grant, binding, confirmed: true });
    this.review = undefined;
    this.operation = { id: op, check: item };
    const options = { binding, operationId: op };
    try {
      switch (item.kind) {
        case "create":
          await this.client.request(
            "commitPreparedDocument",
            { candidateId: item.prepared.candidateId, approval },
            options,
          );
          break;
        case "open":
          await this.client.request(
            "openDocument",
            { ...item.plan.file, bytes: item.bytes, approval },
            options,
          );
          break;
        case "form":
        case "edit": {
          const result = await this.client.request(
            "applyProposal",
            { proposalId: item.proposal.proposalId, approval },
            options,
          );
          if (!result.applied) throw Error("수정 사항이 반영되지 않았습니다. 문서를 확인하세요.");
          break;
        }
      }
    } catch (e) {
      if ((e as { code: string }).code === "OUTCOME_UNKNOWN") return this.recover();
      this.operation = undefined;
      if (item.kind==="form" && (e as {code?:string}).code==="TRANSACTION_ROLLED_BACK")
        return this.rolledBack(item);
      await this.release();
      if (item.kind==="open" && item.plan.template && (e as {code?:string}).code==="UNSUPPORTED_UNSAFE_FILE")
        throw Error("온편집 원본 검사에서 열기가 중단됐습니다(UNSUPPORTED_UNSAFE_FILE). 내 자료에서 원본을 받거나 보도시점 배치만 사용하세요.", {cause: e});
      throw e;
    }
    await this.confirm(item);
  }
  private async rolledBack(item: Extract<Check,{kind:"form"}>) {
    // Only a confirmed rollback to the *same* working revision may retain a draft.
    // Never carry a grant, proposal or operation into the next review.
    const {binding,draft,turn,values,scanId}=item;
    requireSame(binding,(await this.sync()).binding);
    await this.client.request("discardProposal",{proposalId:item.proposal.proposalId},{binding});
    requireSame(binding,(await this.sync()).binding);
    this.review={kind:"form",binding,draft,turn,values,scanId,failure:{
      code:"TRANSACTION_ROLLED_BACK",targets:[],
      message:"일괄 적용에 실패해 편집기가 적용 전 상태로 되돌렸습니다.",
      hint:"작성값과 근거를 유지했습니다. 원본 배치와 적용 범위를 확인하세요.",
    }};
    this.changed();
  }
  private async confirm(item: Check) {
    const newest = await this.sync();
    if (item.kind === "edit" || item.kind === "form") {
      const a = newest.binding,
        b = item.binding;
      if (
        a.documentInstanceId !== b.documentInstanceId ||
        a.workingCopyId !== b.workingCopyId ||
        a.documentId !== b.documentId ||
        a.mutationRevision <= b.mutationRevision
      )
        throw Error("STALE_DOCUMENT");
    } else {
      const dest = item.plan.destination;
      if (newest.binding.documentId !== dest.documentId || newest.binding.workingCopyId !== dest.workingCopyId)
        throw Error("STALE_DOCUMENT");
      await this.pause();
      this.written=undefined;
      this.edited=false;
      this.needsSave=item.kind==="open" && !!item.plan.recovered;
      if(this.needsSave) this.written=newest.binding;
      this.name = item.plan.name;
      this.sourceTurn = item.turn;
      this.templateCopy = item.kind==="open" && !!item.plan.template;
      this.source = item.kind === "open" && !this.templateCopy ?
        (item.plan.recovered ? item.plan.recovered.source ?? undefined : dest.hostVersion) : undefined;
      await this.watch();
    }
    this.operation = undefined;
    this.clearSelection();
    this.message =
      item.kind === "form" ? "서식 " + item.values.length + "건을 한 번에 적용했습니다. " +
        (item.values.length<item.draft.items.length ? "선택 제외 "+(item.draft.items.length-item.values.length)+"건은 그대로입니다. " : "") +
        (item.draft.holds.length ? retained(item.draft.holds).summary+". " : "") +
        "저장하면 새 판본이 남습니다."
      : item.kind === "edit"
        ? "선택한 부분을 수정했습니다."
        : item.kind === "open"
          ? this.needsSave ? "저장하면 내 자료에 새 판본이 생깁니다." : this.templateCopy ? "서식 사본을 열었습니다. 저장하면 새 HWPX로 등록됩니다." : "저장한 원본을 열었습니다."
          : "새 문서를 만들었습니다.";
  }
  async recover() {
    const unknown = this.operation;
    if (!unknown) return;
    const op = await this.client.request("getOperation", { operationId: unknown.id });
    if ("status" in op && op.status === "pending") {
      this.message = "아직 처리 중입니다. 잠시 후 결과를 확인하세요.";
      return;
    }
    if (op.receipt?.ok && (!["edit","form"].includes(unknown.check.kind) || op.receipt.result.applied))
      return this.confirm(unknown.check);
    this.operation = undefined;
    if (unknown.check.kind==="form" && op.receipt && !op.receipt.ok && op.receipt.error.code==="TRANSACTION_ROLLED_BACK")
      return this.rolledBack(unknown.check);
    await this.release();
    throw Error(op.receipt && !op.receipt.ok ? op.receipt.error.code : "문서 적용이 취소되었습니다.");
  }
  async history(method: "undo" | "redo") {
    const { binding } = await this.sync();
    const result = await this.client.request(method, {}, { binding });
    await this.sync();
    this.clearSelection();
    this.message = result.changed
      ? method === "undo"
        ? "실행을 취소했습니다."
        : "다시 실행했습니다."
      : "변경 사항이 없습니다.";
  }
  async export(): Promise<Export> {
    if (this.unusedExport) await this.releaseExport(this.unusedExport);
    const { binding } = await this.sync();
    const result = await this.client.request("exportDocument", { format: "hwpx" }, { binding });
    requireSame(binding, result.binding);
    if (
      result.exportRevision !== binding.mutationRevision ||
      (await hash(result.bytes)) !== result.sha256 ||
      result.bytes.byteLength !== result.byteLength
    ) {
      await this.releaseExport(result);
      throw Error("editor_export");
    }
    return result;
  }
  async releaseExport({ exportId, binding: old, sha256, exportRevision }: ExportRef) {
    // Preserve the ticket only, never the file bytes. Retry BUSY on the next export.
    this.unusedExport = { exportId, binding: old, sha256, exportRevision };
    const { binding } = await this.sync();
    if (
      binding.documentInstanceId !== old.documentInstanceId ||
      binding.documentId !== old.documentId ||
      binding.workingCopyId !== old.workingCopyId
    ) {
      this.unusedExport = undefined;
      throw Error("STALE_DOCUMENT");
    }
    await this.client.request("releaseExport", { exportId }, { binding });
    this.unusedExport = undefined;
  }
  async save(): Promise<Saved> {
    // Do not let a background export consume the receipt for the manual save.
    await this.pause();
    try {
      return await this.saveEdition();
    } finally {
      if (!this.pendingSave) await this.watch();
    }
  }
  private async saveEdition(): Promise<Saved> {
    if (this.pendingSave) return this.checkSave(this.pendingSave);
    const x = await this.export();
    const { bytes, exportId, binding, sha256, exportRevision, byteLength } = x;
    if (byteLength > 30 * 1024 * 1024) {
      await this.releaseExport(x);
      throw Error("editor_size");
    }
    const meta = { sessionId: this.session.sessionId, exportId, binding, sha256, exportRevision, byteLength };
    this.pendingSave = { exportId, binding, sha256, exportRevision };
    let response: Response;
    try {
      response = await fetch(this.auth.apiRoot + "/onedit/save", {
        method: "POST",
        body: bytes,
        cache: "no-store",
        redirect: "error",
        headers: {
          ...this.auth.headers,
          "Content-Type": "application/octet-stream",
          "X-Onedit-Export": JSON.stringify(meta),
        },
      });
    } catch {
      return this.checkSave(this.pendingSave);
    }
    if (!response.ok) {
      // Only these app errors confirm rejection before commit. A gateway can
      // return even a 4xx after persistence, so keep the ticket and look it up.
      const detail = (await response.json().catch(() => null))?.detail;
      const rejected =
        (response.status === 409 && (detail === "editor_save_conflict" || detail === "editor_draft_conflict" || detail === "editor_changed")) ||
        (response.status === 413 && detail === "editor_size") ||
        (response.status === 422 && detail === "editor_export") ||
        (response.status === 503 && detail === "editor_index_failed");
      if (!rejected) return this.checkSave(this.pendingSave);
      this.pendingSave = undefined;
      await this.releaseExport(x);
      throw Error(detail);
    }
    const saved: Saved | undefined = await response.json().catch(() => undefined);
    if (response.status !== 200 || saved?.sha256 !== sha256 || !saved.hostVersion || !saved.proof)
      return this.checkSave(this.pendingSave);
    return this.ack(meta, saved);
  }
  private async checkSave(ref: ExportRef) {
    const { exportId, binding, sha256 } = ref;
    return this.ack(ref, await this.call<Saved>("save-state", { exportId, binding, sha256 }));
  }
  private async ack({ exportId, binding, sha256, exportRevision }: ExportRef, saved: Saved) {
    if (saved.sha256 !== sha256) throw Error("editor_export");
    try {
      const live = await this.sync();
      if (live.binding.documentInstanceId !== binding.documentInstanceId) throw Error("STALE_DOCUMENT");
      try {
        const ack = await this.client.request(
          "acknowledgeSave",
          { exportId, sha256, hostVersion: saved.hostVersion, proof: saved.proof },
          { binding: live.binding },
        );
        if (ack.savedRevision !== exportRevision) throw Error("STALE_DOCUMENT");
      } catch (err) {
        if ((err as { code?: string }).code !== "TIMEOUT") throw err;
        // The iframe may have confirmed the save before its response was lost.
      }
      const after = await this.sync();
      if (
        after.binding.hostVersion !== saved.hostVersion ||
        after.binding.documentInstanceId !== binding.documentInstanceId ||
        after.binding.mutationRevision < exportRevision
      )
        throw Error("STALE_DOCUMENT");
      this.pendingSave = undefined;
      this.source = saved.hostVersion;
      this.needsSave=false;
      this.written=undefined;
      this.templateCopy = false;
      this.name = saved.name;
      this.clearSelection();
      this.message = after.dirty
        ? "저장 중 추가한 변경은 아직 저장되지 않았습니다."
        : "내 자료에 v" + saved.version + "으로 저장했습니다.";
    } catch {
      throw Error(
        "내 자료에 저장됐으나 편집기 확인에 실패했습니다. 현재 변경 내용을 보관하고 저장본을 확인하세요.",
      );
    }
    return saved;
  }
  async currentFile(): Promise<ModelSelection> {
    if (this.needsSave) throw Error("UNSAVED_CHANGES");
    const { dirty, binding } = await this.sync();
    if (
      !this.source ||
      dirty ||
      binding.hostVersion !== this.source ||
      !this.name.toLowerCase().endsWith(".hwpx")
    )
      throw Error("문서의 현재 판본을 저장하고 다시 참조하세요.");
    return { mode: "file", binding, sessionId: this.session.sessionId };
  }
}
