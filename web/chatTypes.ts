import type { Model, ModelInfo } from "./site";
import type { Space } from "./workspace";

export type FileIndex={id:string; newest:string; editions:number; origin:string|null; model:string|null; ready:number; total:number};
export type Doc = {
  id: string;
  name: string;
  status: string;
  version: number;
  approved: number;
  pending?: boolean;
  workspace?: string|null;
  warnings: string;
};
export type Memory = {
  id: string;
  source: string;
  basis?: string[];
  dailyModel?: Model;
  matchingWork?: boolean;
  updated: number;
  scope: string;
  kind: "preference"|"method"|"fact"|"experience"|"role"|"background"|"progress"|"work_method";
  body: string;
  active: number;
  confirmed: number;
};
export type Ref = { source: string; title: string; location: string; version?: string|number; excerpt?: string };
type MethodReceipt = {
  kind:"builtin" | "draft" | "reference"; key?:string; title?:string; sha256?:string;
  template?:string; example?:string; reference?:string;
  selection?:"manual"|"auto"; style?:string; styleTitle?:string; version?:number;
  delivery?:"revision"; submissions?:{id:string;version:number}[]; initialExcerpts?:number[];
};
export type Turn = {
  parent?: string | null;
  id: string;
  receipts?: {documentStart?:{body:number;cell:number}; documentMode?: "ask"|"edit"|"working"|"compose"; presentation?: string;
    seconds?:number; generationSeconds?:number; first_delta_seconds?:number|null; retryAfter?:number; operation?:string; result?:string; error?:string; reportMethodSha256?:string;
    contextReferences?:number[];
    attachmentGaps?:{source:string; version:number; status:string; total:number; provided:number; missing:number[][]}[];
    memoryActions?: ("save"|"update"|"forget")[];
    memoryReason?: "repeated_preference";
    requestedWriting?: MethodReceipt; writingSkill?: MethodReceipt; writingSkills?: MethodReceipt[];
    writingMode?:"auto"|"off"; writingUnavailable?:boolean}[];
  provider?: string;
  model?: Model | null;
  workspace?: string;
  question: string;
  answer: string;
  status: string;
  refs: Ref[];
  attachments: string[];
  archive_files?: { id: string; name: string; provenance: string }[];
};
export type Chat = { id: string; title: string; head: string | null; head_status?:string|null; turns: Turn[]; has_older?:boolean; storage?: Model; updated?: number; pinned?: boolean; project?: string|null };
export type Example = Chat & {
  subtitle: string;
  documents: { name: string; text: string }[];
  kind?: "reference" | "chatnext" | "direct" | "gemma" | "inkling" | "solar";
};
export type Demo = { enabled: boolean; examples: Example[]; archive?: boolean; workspace?: string | null;
  accountLogin?: boolean; institutionLogin?:boolean; signupDevice?:boolean; name?: string; email?: string|null; previous?:boolean; delivery?:"email"|"screen"; archiveOpen?:boolean;
  modelCatalog?: ModelInfo[] };
export type Me = { org: string; personalize: number; provider: string; onedit?: boolean;
  commonModels?:Model[]; previousPrivate?:boolean; autoMemory?:boolean;
  dailyMemory?:{model:Model;slot:number;state:string;added:number;merged:number;skipped:number;calls:number}|null;
  workspaces?:Space[]; direct_chat?: boolean; upload_bytes?: number };
