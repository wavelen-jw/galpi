/// <reference types="vite/client" />
// The site bundle is served at /; /work/ remains the asset and API namespace.
// Standalone Galpi keeps its own token client and does not inherit site sessions.
export const hosted = import.meta.env.BASE_URL === "/work/";
export type Model = string;
export type ModelInfo = { id: Model; name: string; service: string; web: boolean; webFirst: boolean };

// Presentation only. Model identifiers and available choices come from the account catalog.
export function chatModelHint(id:string) {
  switch(id){
    case "solar": return "요약과 짧은 초안 작성";
    case "inkling": return "긴 자료 검토와 세부 비교";
    case "luna": return "여러 조건을 반영한 문서 작성";
    default: return "대화 모델 선택";
  }
}
export function chatModelLabel(model?:ModelInfo) {
  switch(model?.id){
    case "solar": return "간결하게 - 솔라 4.5 미니";
    case "inkling": return "상세하게 - 잉클링2 스몰";
    case "luna": return "GPT-6 루나";
    default: return model?.name??"";
  }
}

export function preferredModel(catalog?: ModelInfo[]): Model {
  if (!Array.isArray(catalog) || !catalog.length || catalog.some(m =>
    !m || typeof m.id !== "string" || !/^[a-z][a-z0-9_]*$/.test(m.id) ||
    typeof m.name !== "string" || !m.name || typeof m.service !== "string" || !m.service ||
    typeof m.web !== "boolean") || new Set(catalog.map(m => m.id)).size !== catalog.length)
    throw Error("사용 가능한 모델 목록을 확인할 수 없습니다. 새로고침해 주세요.");
  const model = new URL(location.href).searchParams.get("model");
  if (model && catalog.some(m => m.id === model)) {
    sessionStorage.setItem("galpi-model", model);
    window.history.replaceState(null, "", "/" + location.hash);
  }
  const saved = sessionStorage.getItem("galpi-model");
  return catalog.find(m => m.id === saved)?.id ?? catalog.find(m=>m.id==="solar")?.id ?? catalog[0].id;
}

export const apiFor = (storage: Model) => hosted ? "/work/" + storage + "/api" : "/api";
