type AccountAction = "institution" | "login" | "register" | "recover" | "recovery-code"
  | "send-code" | "verify-code" | "complete" | "manage";

export class LoginRequired extends Error {}

export function accountClient(errors: Record<string, string>, fallback: string, defaultWorkspace?: string) {
  return async (action: AccountAction, body: object, workspace = defaultWorkspace) => {
    const headers: Record<string, string> = {"Content-Type": "application/json"};
    if (workspace !== undefined) headers["X-Galpi-Workspace"] = workspace;
    const response = await fetch("/work/account/" + action, {
      method: "POST", headers, body: JSON.stringify(body), cache: "no-store", redirect: "error",
    });
    if (action === "manage" && (response.status === 401 || response.status === 403)) {
      throw new LoginRequired("로그인 상태나 권한이 변경되었습니다. 다시 로그인하세요.");
    }
    const data = await response.json();
    if (response.status === 403 && data.detail === "registration_paused")
      throw Error("기관에서 신규 가입을 잠시 중지했습니다. 기존 회원은 로그인할 수 있습니다.");
    if (!response.ok) throw Error(errors[data.detail] || fallback);
    return data;
  };
}

export async function recoveryWorkspace(email: string, mismatch: string): Promise<string> {
  const response = await fetch("/work/session", {cache: "no-store", redirect: "error"});
  const session = await response.json();
  if (!response.ok || !session.workspace || session.email !== email) throw Error(mismatch);
  return session.workspace;
}
