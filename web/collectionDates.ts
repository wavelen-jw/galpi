// Calendar dates, not browser-local instants. No external calendar service.
const day=86400000;
export const koreanToday=(now=Date.now())=>new Date(now+9*3600000).toISOString().slice(0,10);
const move=(date:string,n:number)=>new Date(Date.parse(date)+n*day).toISOString().slice(0,10);
const weekday=(date:string)=>new Date(date).getUTCDay();
const weekend=(date:string)=>[0,6].includes(weekday(date));
const calendars=new Map<string,Map<string,string>>();
const lunar=new Intl.DateTimeFormat("en-u-ca-dangi",{timeZone:"Asia/Seoul",month:"numeric",day:"numeric"});

// 관공서의 공휴일에 관한 규정 제2·3조. Keep one-off dates separate from recurring rules.
function holidays(year:string){
  const days=new Map<string,string>();
  const substitutes=new Set<string>();
  function add(date:string,name:string,rule:"none"|"sunday"|"weekend"="weekend"){
    const overlap=days.has(date);
    days.set(date,name);
    if(rule!=="none" && (weekday(date)===0 || (rule==="weekend" && weekday(date)===6) || (overlap&&!weekend(date))))
      substitutes.add(date);
  }
  add(year+"-01-01","새해 첫날","none");
  add(year+"-03-01","삼일절");
  if(year>="2026")add(year+"-05-01","노동절");
  add(year+"-05-05","어린이날");
  add(year+"-06-06","현충일","none");
  if(year>="2026")add(year+"-07-17","제헌절");
  add(year+"-08-15","광복절");
  add(year+"-10-03","개천절");
  add(year+"-10-09","한글날");
  add(year+"-12-25","성탄절");
  if(year==="2026")add("2026-06-03","지방선거일","none");
  // Dangi month/day distinguishes Korean lunar dates and leap months.
  // https://www.kasa.go.kr/prog/plcyBrf/brief/kor/sub01_01_04/view.do?plcyBrfNo=431
  const published:Record<string,string[]>={
    "2026":["02-17","05-24","09-25"],
    "2027":["02-07","05-13","09-15"],
  };
  const dates=published[year]?.map(md=>year+"-"+md);
  for(const [index,[start,match,name]] of [
    ["01-20","1/1","설날"],["04-20","4/8","부처님오신날"],["09-01","8/15","추석"],
  ].entries()){
    let date=dates?.[index];
    if(!date && lunar.resolvedOptions().calendar==="dangi"){
      for(let i=0;i<42;i++){
        const candidate=move(year+"-"+start,i);
        if(lunar.format(new Date(candidate))===match){date=candidate;break;}
      }
    }
    if(!date)continue;
    if(index===1)add(date,name);
    else for(const offset of [-1,0,1])add(move(date,offset),name+" 연휴","sunday");
  }
  for(const date of [...substitutes].sort()){
    let next=move(date,1);
    while(weekend(next)||days.has(next))next=move(next,1);
    days.set(next,"대체공휴일");
  }
  calendars.set(year,days);
  return days;
}

export function dayOff(date:string){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(date))return "";
  const year=date.slice(0,4);
  return (calendars.get(year)??holidays(year)).get(date)??(weekend(date)?"주말":"");
}

export function nextBusinessDay(date:string){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!Number.isFinite(Date.parse(date)))return "";
  let next=move(date,1);
  while(dayOff(next))next=move(next,1);
  return next.startsWith("+")?"":next;
}
