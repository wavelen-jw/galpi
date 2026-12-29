import type {Approval, Binding, Destination, OneditHostClient, OpenMetadata, Prepared, Proposal, State} from "onedit-ai-host-sdk";
import type {Pin} from "./editorTargets";
import type {BlockedForm, FormCheck} from "./forms";
import type {Press} from "./pressRelease";
import {onePageReview, reportFit, type Report} from "./publicReport";
import {hash, requireSame} from "./editorBinding";

export type Plan = { destination: Destination; operationId: string; name: string };
export type DeskItem = {originalName?:string;documentId?:string;slot:string; version:string|null; name:string; touched:number; edition:number|null; turn:string|null; source:string|null; base:string|null};
export type DraftLocation={place:string;scope:string};
type Recovery=Pick<DeskItem,"version"|"slot"|"source"|"turn"|"touched"|"originalName"> & {
  edition?:number|null;
  location:{place:string|null;scope:string|null};
};
export type OpenPlan = Plan & { reading?:boolean; versionBase?:boolean; sourceEdition?:number; recovered?:Recovery; file: OpenMetadata; expiresAt: number; template?:string; mapping?:{filled:string[];pending:string[];retained?:string[];mapped?:boolean;resized?:number} };
export type Grant = { plugin?:string; operationId: string; reviewId: string; digest: string; expiresAt: number };
export type Check = { grant: Grant; binding: Binding } & (
  | { kind: "create"; plan: Plan; prepared: Prepared; turn: string; hasTitle: boolean; literalRules:number; quoteParagraphs:number; basic?:"table"|"rows"; report?:Report; press?:Press; fitUnavailable?:boolean; defaultAlignment?:boolean }
  | { kind: "open"; plan: OpenPlan; bytes: ArrayBuffer; turn?:string; location?:DraftLocation }
  | { kind: "edit"; turn?:string; proposal: Proposal; place?:string }
  | FormCheck
);
export type Review = Check | (BlockedForm & {binding:Binding; grant?:never})
  | {kind:"pressDraft"; press:Press; turn:string; answer:string; binding:Binding; grant?:never; mergeRejected?:boolean}
  | {kind:"reportDraft"; report:Report; binding:Binding; grant?:never; focus?:string;
     previous?:Pick<Prepared,"candidateId"|"expiresAt">};

type Call = <T>(method:string, body:object) => Promise<T>;

// A proposal is bound to the exact snapshot, including source text and format.
// Keep it private until both the preview and the host review have succeeded.
export async function previewEdit(
  client:OneditHostClient, call:Call, sync:()=>Promise<State>,
  pin:Pin, replacement:string, plugin:string|undefined, current:()=>boolean,
) {
  const binding = pin.snapshot.binding;
  const { snapshot, read } = pin;
  if (
    !replacement.trim() ||
    [...replacement].length > 4000 ||
    replacement.split("\n").length !== read.text.split("\n").length
  )
    throw Error("수정안의 문단 수 또는 길이가 맞지 않습니다. 줄 수를 유지해 다시 요청하세요.");
  if (read.text === replacement) throw Error("수정안이 원문과 같습니다. 문서는 그대로입니다.");
  if(plugin)await call("plugin-pin",{
    binding,plugin,snapshot,hash:await hash(new TextEncoder().encode(replacement).buffer),
  });
  const proposal = await client.request(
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
    requireSame(binding, (await sync()).binding);
    if (
      proposal.before !== read.text ||
      proposal.after !== replacement ||
      proposal.sourceSha256 !== snapshot.sourceSha256 ||
      proposal.targetId !== snapshot.targetId ||
      proposal.formatDigest !== snapshot.formatDigest
    )
      throw Error("SOURCE_MISMATCH");
    const grant = await call<Grant>("review", { kind: "edit", binding, preview: proposal });
    if(plugin)grant.plugin=plugin;
    if (!current()) {
      await call("discard", {reviewId:grant.reviewId}).catch(()=>{});
      throw Error("STALE_DOCUMENT");
    }
    return {kind:"edit" as const, binding, proposal, grant};
  } catch (err) {
    await client
      .request("discardProposal", { proposalId: proposal.proposalId }, { binding })
      .catch(() => {});
    throw err;
  }
}

export function creationReview(plan:Plan, binding:Binding, prepared:Prepared & {fileName?:string}, canName:boolean) {
  if(canName && prepared.fileName!==plan.name)throw Error("editor_preview_mismatch");
  return {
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
      ...(canName ? {fileName:prepared.fileName} : {}),
      // Host 1.0 appends the complete preview to its digest only for a grid.
      ...(prepared.blocks.some(b=>"grid" in b) ? {blocks:prepared.blocks} : {}),
    },
  };
}

export function creationProblem(item: Extract<Check,{kind:"create"}>, canFitPage:boolean, direct=false) {
  if (item.press && item.prepared.layout.overflow !== false) return "press_layout";
  if (!item.report) return;
  const page=onePageReview(item.report,item.prepared.layout,canFitPage && !item.fitUnavailable);
  if (page && ((!page.ok && (direct || !page.allowOriginal)) || (direct && page.adjusted))) return "report_one_page";
  const fit=reportFit(item.prepared,item.report.markdown);
  if (!fit.valid || item.prepared.layout.overflow !== false) return "report_fit";
  // A single page can still contain overlong bullets. Pause only the
  // automatic opening, leaving explicit approval and weekly rules intact.
  if (direct && (fit.needsReview || (item.report.onePage!=="summary" && fit.overLimit.length)))
    return "report_review";
}

export function requireApplicable(item:Check, current:State, needsSave:boolean) {
  const {binding, grant} = item;
  requireSame(binding, current.binding);
  if (item.kind !== "edit" && item.kind !== "form" && (current.dirty || needsSave))
    throw Error("UNSAVED_CHANGES");
  if (item.kind==="form" && item.invalidating) throw Error("form_stale");
  if (grant.expiresAt <= Date.now()) throw Error("PREVIEW_EXPIRED");
}

export async function applyApproved(client:OneditHostClient, item:Check, approval:Approval) {
  const options = {binding:item.binding, operationId:item.grant.operationId};
  switch (item.kind) {
    case "create":
      await client.request(
        "commitPreparedDocument",
        { candidateId: item.prepared.candidateId, approval },
        options,
      );
      break;
    case "open":
      await client.request(
        "openDocument",
        { ...item.plan.file, bytes: item.bytes, approval },
        options,
      );
      break;
    case "form":
    case "edit": {
      const result = await client.request(
        "applyProposal",
        { proposalId: item.proposal.proposalId, approval },
        options,
      );
      if (!result.applied) throw Error("수정 사항이 반영되지 않았습니다. 문서를 확인하세요.");
      break;
    }
  }
}

export function requireCommitted(item:Check, newest:State) {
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
  }
}
