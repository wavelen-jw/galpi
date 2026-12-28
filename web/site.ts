/// <reference types="vite/client" />
// The site bundle is served at /; /work/ remains the asset and API namespace.
// Standalone Galpi keeps its own token client and does not inherit site sessions.
export const hosted = import.meta.env.BASE_URL === "/work/";
export type Model = string;
export type ModelInfo = { id: Model; name: string; service: string; web: boolean; webFirst: boolean };

// Only describe a model already present in this account’s server catalog.
export function modelUse(model:ModelInfo) {
  const task = model.id==="luna" ? "자료 분석·보고서 작성" :
    model.id==="solar" ? "자료 요약·초안 작성" :
    model.id==="inkling" ? "문서 비교·검토" : "";
  return [task,model.web?"웹 검색 지원":""].filter(Boolean).join(" · ");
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
  return catalog.find(m => m.id === saved)?.id ?? catalog[0].id;
}

export const apiFor = (storage: Model) => hosted ? "/work/" + storage + "/api" : "/api";
