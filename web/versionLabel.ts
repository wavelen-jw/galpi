const koreanClock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"numeric",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
export const localTime=(ms:number)=>koreanClock.format(ms)+" (한국시간)";

export function versionLabel(v:{restored?:unknown;recovered?:unknown;sharedSave?:boolean;saved?:unknown}){
  if(v.restored)return "복원";
  if(v.recovered)return "만료 작업본 복구";
  if(v.sharedSave)return "공동편집 저장";
  return v.saved?"온편집 저장":"파일 업로드";
}
