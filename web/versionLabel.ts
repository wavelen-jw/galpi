const koreanClock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"numeric",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
export const localTime=(ms:number)=>koreanClock.format(ms)+" (한국시간)";

const fileClock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"2-digit",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
export function fileTime(ms:number){
  const parts=Object.fromEntries(fileClock.formatToParts(ms).map(({type,value})=>[type,value]));
  return `${parts.year}.${parts.month}.${parts.day} ${parts.hour}:${parts.minute}`;
}

const memoClock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"numeric",month:"long",day:"numeric",hour:"numeric",minute:"2-digit",hour12:true});
export function memoTime(value?:string|null){
  if(!value)return "";
  const ms=Date.parse(value);
  return Number.isFinite(ms)&&/(Z|[+-]\d\d:?\d\d)$/i.test(value) ? memoClock.format(ms) : value;
}

export function versionLabel(v:{restored?:unknown;recovered?:unknown;sharedSave?:boolean;saved?:unknown}){
  if(v.restored)return "복원";
  if(v.recovered)return "만료 작업본 복구";
  if(v.sharedSave)return "공동편집 저장";
  return v.saved?"온편집 저장":"파일 업로드";
}
