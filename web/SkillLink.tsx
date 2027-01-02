import {workspaceTitle, type Space} from "./workspace";

export type EditionStatus={
  name:string;version:number;workspace?:string;approved?:boolean;blocked?:boolean;missing?:boolean;
  moved?:boolean;renamed?:boolean;newer?:string;latest?:number;latestName?:string;latestApproved?:boolean;
};
export type LayoutStatus={connected:boolean;scope?:string;edition?:EditionStatus};

export function SkillLink({edition:e,spaces,name,available=true,layout=false}:{
  edition?:EditionStatus;spaces?:Space[];name:string;available?:boolean;layout?:boolean;
}){
  if(!e)return <>{name}{!available&&" · 삭제 또는 접근 권한 철회"}</>;
  const state=e.missing?"삭제 또는 접근 권한 철회":e.blocked?"AI 전송 차단":
    !e.approved?"AI 전송 미허용":!available?"사용 불가":"";
  return <span className="skill-file-status">
    {e.name} · 연결본 v{e.version}{e.renamed&&" · 이름 변경"}{e.moved&&" · 이동됨"}
    {!e.missing&&<small>{workspaceTitle(spaces,e.workspace)} · {e.newer?
      "최신본 v"+e.latest+(e.latestName!==e.name?" ("+e.latestName+")":"")+(e.latestApproved?"":" · 최신본 AI 전송 미허용"):
      "최신본"}</small>}
    {state&&<small role="status">{state}{layout&&!e.missing&&" · AI 제안 없이 직접 위치 설정 가능"}</small>}
  </span>;
}
