export async function checkResponse(r: Response) {
  if (!r.ok) {
    if (r.status===401) throw Error("login_required");
    const data = await r.json().catch(() => ({}));
    throw Error(typeof data.detail === "string" ? data.detail : "온편집 연결을 확인하세요.");
  }
  return r;
}
// The editor session stays bound to the document's storage route even when
// another model answers a question about the same working copy.
export type HostAccess = { request?:typeof fetch; memoAuthor?:string; apiRoot: string; headers: Record<string, string> };
export async function hostApi<T>(auth:HostAccess, method: string, p: unknown, signal?: AbortSignal): Promise<T> {
  return (await hostResponse(auth,method,p,signal)).json();
}
export async function hostResponse({ apiRoot, headers, request=fetch }: HostAccess, method:string, p:unknown, signal?:AbortSignal) {
  const body=JSON.stringify(p);
  return checkResponse(
    await request(apiRoot + "/onedit/" + method, {
      method: "POST",
      signal,
      headers: { ...headers, "Content-Type": "application/json" },
      body,
      keepalive: method==="studio-checkpoint" && new TextEncoder().encode(body).length<=60_000,
      cache: "no-store",
      redirect: "error",
    }),
  );
}

// Fetch header values are byte strings. Preserve non-ASCII file names and locations.
export function exportHeader(metadata:object) {
  return JSON.stringify(metadata).replace(/[^\x20-\x7e]/g,
    c=>"\\u"+c.charCodeAt(0).toString(16).padStart(4,"0"));
}
