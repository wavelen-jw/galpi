import type {Board} from "./Collections";
import type {Report} from "./CollectionReport";

type Input={target:string;name:string;applied:string;source:string};
export type ReportFile={
  source:string;time:number;created:number;pages:number;confirmed:number|null;
  inputs:Input[];
};

// A newer message or working copy does not displace the currently applied edition.
export function isCurrentReport(board:Board){
  const {report,targets,applied}=board;
  if(!report?.current||report.status!=="ready"||report.waiting||report.current.pages!==1||!applied)return false;
  const inputs=report.current.inputs;
  const byTarget=new Map(inputs.map(i=>[i.target,i]));
  if(inputs.length!==applied||byTarget.size!==applied)return false;
  for(const target of targets){
    if(!target.applied)continue;
    const entry=byTarget.get(target.id);
    if(!entry||entry.applied!==target.applied||
      !target.history.some(s=>s.id===entry.applied&&s.source===entry.source))return false;
    byTarget.delete(target.id);
  }
  return !byTarget.size;
}

// History is newest first. Compare only the two published manifests, even
// when submissions have changed since a reader opened the current report.
export function compareConfirmed(report:Report){
  const {current,confirmed}=report;
  const previous=confirmed.find(file=>file.source!==current?.source);
  if(!current||!previous)return;
  const before=new Map(previous.inputs.map(i=>[i.target,i]));
  // An unreadable archive is not an empty baseline. The file can still open.
  if(!before.size||before.size!==previous.inputs.length)return {previous,unavailable:true} as const;
  const added:string[]=[],changed:string[]=[];
  for(const entry of current.inputs){
    const old=before.get(entry.target);
    if(!old)added.push(entry.name);
    else if(old.applied!==entry.applied||old.source!==entry.source)changed.push(entry.name);
    before.delete(entry.target);
  }
  return {previous,added,changed,removed:Array.from(before.values(),i=>i.name)};
}

export type ReportNotice="unavailable"|"delayed"|null;
export function reportDelay(notice?:ReportNotice){
  return notice==="unavailable"?"보고서 처리 서버 응답 없음":notice==="delayed"?"보고서 작성 지연":"";
}
