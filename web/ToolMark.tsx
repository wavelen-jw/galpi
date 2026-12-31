import type {Kind} from "./ToolMarket";
import "./toolMark.css";

// Local artwork only. No untrusted package assets or remote icon lookups.
const artwork = {
  speech: ["#7450ce", <><rect x="12" y="4" width="8" height="16" rx="4" fill="white"/><path d="M7 14a9 9 0 0 0 18 0M16 23v5m-5 0h10" strokeWidth="2.5"/><path d="M17 10h3m-3 4h3" stroke="currentColor"/></>],
  report: ["#2662d6", <><path fill="white" d="M7 4h13l6 6v18H7z"/><path d="M20 4v6h6" fill="currentColor" opacity=".45" stroke="none"/><path stroke="currentColor" d="M11 10h4M11 14h7m-7 10v-4m5 4v-7m5 7v-5" strokeWidth="2.5"/></>],
  press: ["#db592e", <><path d="M5 13h7l14-7v18l-14-7H5z" fill="white"/><path d="m9 18 2 8h4l-2-8" fill="#ffd099"/><path stroke="currentColor" d="M12 13v4"/></>],
  data: ["#007f83", <><ellipse cx="16" cy="8.5" rx="10" ry="4" fill="white"/><path d="M6 9v14c0 6 20 6 20 0V9M6 16c0 6 20 6 20 0"/><path d="M10 15.5h.2m-.2 7h.2" strokeWidth="2.6"/></>],
  law: ["#233e73", <><path d="M16 5v21M10 27h12M5 10l22-2m-19 2-4 9h8zm16-1-4 9h8z"/><path d="M4 19a4 3 0 0 0 8 0m8-1a4 3 0 0 0 8 0" fill="#ffe4a8"/><circle cx="16" cy="9" r="2" fill="#ffe4a8"/></>],
  stats: ["#15865b", <><path strokeWidth="5" d="M7 25v-5m9 5V15m9 10V10"/><path d="m5 13 7-6 5 2 7-5" stroke="#abffd1"/></>],
  form: ["#ab630c", <><rect x="5" y="5" width="19" height="22" rx="2" fill="white"/><path d="M9 10h10M9 15h5m-5 5h3" stroke="currentColor"/><path d="m15 21 11-11 3 3-11 11-4 1z" fill="#ffe29f" stroke="currentColor"/></>],
  collect: ["#047bac", <><path d="M16 4v13m-5-5 5 5 5-5M9 8H7L4 19v7h24v-7l-3-11h-2" strokeWidth="2.4"/><path d="M4 19h7l2 3h6l2-3h7v7H4z" fill="#c8f4ff"/></>],
  week: ["#ae427a", <><rect x="5" y="7" width="22" height="20" rx="3"/><path d="M10 4v6m12-6v6M6 13h20"/><path d="m11 19 3.5 3.5 6-6" strokeWidth="2.7"/></>],
  merge: ["#4954b9", <><path d="M5 5h7v7H5zm15 0h7v7h-7z" fill="#c2d4ff"/><path d="M8 12q0 5 8 6 8-1 8-6m-8 6v3"/><rect x="10" y="21" width="12" height="7" rx="1" fill="white"/></>],
  fund: ["#107551", <><rect x="4" y="8" width="24" height="16" rx="3"/><path d="m10 12 3 9 3-9 3 9 3-9M8 16h16"/></>],
  deadline: ["#c85528", <><circle cx="15" cy="17" r="11"/><path d="M15 11v6l5 3M6 5 3 8m22-3 3 3" strokeWidth="2.4"/></>],
  progress: ["#2361b9", <><circle cx="15" cy="17" r="11"/><circle cx="15" cy="17" r="6"/><path d="M15 17 27 5m-5 0v5h5" strokeWidth="2.5"/></>],
  minutes: ["#834aaf", <><path d="M5 6h22v16H15l-7 5v-5H5z"/><path d="m11 14 3 3 7-7" strokeWidth="2.6"/></>],
  clauses: ["#41587c", <><rect x="4" y="6" width="10" height="20" rx="1"/><rect x="18" y="6" width="10" height="20" rx="1"/><path d="M7 16h4m10 0h4m-2-2v4"/></>],
  series: ["#087b91", <><path d="M5 5v22h22M9 16l6-6 5 3 7-7"/><path d="m9 22 6-4 5 3 7-5" stroke="#a9f1da"/></>],
  skill: ["#5652bc", <><path d="m6 21 15-15 5 5-15 15-6 1zM17 10l5 5m-6 12h11"/></>],
  connector: ["#057b85", <path d="m12 12 5-5a6 6 0 0 1 8 9l-4 4m-1 0-5 5a6 6 0 0 1-8-9l4-4m1 8 8-8" strokeWidth="2.7"/>],
  plugin: ["#2b579c", <path d="M5 5h8a3 3 0 1 0 6 0h8v8a3 3 0 1 0 0 6v8h-8a3 3 0 1 0-6 0H5v-8a3 3 0 1 0 0-6z"/>],
  agent: ["#48659a", <><circle cx="16" cy="7" r="3"/><path d="M16 10v5M8 20v-5h16v5M5 20h6v6H5zm16 0h6v6h-6z"/></>],
  bundle: ["#676c7c", <path d="m4 11 12-6 12 6-12 6zM4 16l12 6 12-6M4 21l12 6 12-6"/>],
} as const;
type Design=keyof typeof artwork;
const topics:[RegExp,Design][]=[
  [/말씀자료|인사말|축사|연설|발언문|녹취/,"speech"],[/보도자료|언론|홍보/,"press"],
  [/신구조문|조문대조/,"clauses"],[/법령|판례|법률|법제|조례/,"law"],
  [/주간업무|일정|달력/,"week"],[/취합|수합/,"collect"],[/서식|양식|신청서|체크리스트/,"form"],
  [/합치기|병합/,"merge"],[/공공데이터|데이터포털/,"data"],[/통계지표비교|시계열/,"series"],
  [/통계|kosis|지표분석/,"stats"],[/예산|회계|경비|지출/,"fund"],[/민원|처리기한|마감/,"deadline"],
  [/회의|간담회/,"minutes"],[/추진실적|진척|성과/,"progress"],[/보고서|계획서|기획안/,"report"]
];
type Props={kind:Kind;name?:string;group?:string;className?:string};
export function ToolMark({kind,name="",group,className=""}:Props){
  const normalized=name.normalize("NFKC").toLowerCase().replace(/\s/g,"");
  const design=group==="kosis"?"stats":group==="law"?"law":group==="data"?"data":
    topics.find(([pattern])=>pattern.test(normalized))?.[1]??kind;
  const [color,mark]=artwork[design];
  return <span aria-hidden="true" className={"tool-mark "+className} data-mark={design}
    style={{backgroundColor:color,color}}>
    <svg width="100%" height="100%" viewBox="0 0 32 32" fill="none" stroke="white" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round">{mark}</svg>
  </span>;
}
