import type { Chat } from "./chatTypes";

const PAGE_SIZE=12;
export function recentChatPath(id:string) {return "/chats/"+encodeURIComponent(id)+"?limit="+PAGE_SIZE;}

// Only use parent and text if the stream broke before the server sent a turn ID.
export function recoveredTurnStatus(
  restored: Chat, id: string, started: string | undefined, direct: boolean, parent: string | null, text: string,
): "completed" | "running" | undefined {
  const last = restored.turns.at(-1);
  if (restored.id !== id || !restored.head || !last || last.id !== restored.head) return;
  if (started !== undefined) {
    if (started !== last.id) return;
  } else if (!direct || last.parent !== parent || last.question !== text) return;
  if (last.status === "completed" || last.status === "running") return last.status;
}

// A full response is also the protocol for older servers and diverged branches.
export async function readChat(
  fetchChat: (path: string) => Promise<Chat & { after?: string }>,
  id: string, previous?: Chat, expected?: string,
): Promise<Chat> {
  const url = "/chats/" + id;
  const parent = previous?.turns.at(-1);
  if (!expected || previous?.id !== id || !parent || parent.status !== "completed" ||
      previous.head !== parent.id) return fetchChat(recentChatPath(id));

  const { after, ...chat } = await fetchChat(url + "?after=" + encodeURIComponent(parent.id)+"&limit="+PAGE_SIZE);
  if (after === undefined) return chat;
  const [child] = chat.turns;
  if (chat.id !== id || after !== parent.id || chat.turns.length !== 1 ||
      chat.head !== expected || child.id !== expected || child.parent !== parent.id ||
      child.workspace !== parent.workspace) return fetchChat(recentChatPath(id));
  return { ...chat, has_older:previous.has_older, turns: [...previous.turns, child] };
}

export async function readOlder(fetchChat:(path:string)=>Promise<Chat & {before?:string}>, chat:Chat) {
  const first=chat.turns[0];
  if(!chat.has_older||!first||!chat.head)return null;
  const page=await fetchChat(recentChatPath(chat.id)+"&before="+encodeURIComponent(first.id)+"&snapshot="+encodeURIComponent(chat.head));
  if(page.id!==chat.id||page.head!==chat.head||page.before!==first.id||page.turns.at(-1)?.id!==first.parent)
    throw Error("대화가 변경되었습니다. 다시 열어 주세요.");
  return page;
}

// Ignore overlapping online/visibility notifications and late results after cleanup.
export function onAccountResume(update: (valid:()=>boolean)=>Promise<void>) {
  let valid=true, pending=false;
  async function resume() {
    if (!valid || pending || document.visibilityState!=="visible") return;
    pending=true;
    try { await update(()=>valid); }
    finally { pending=false; }
  }
  document.addEventListener("visibilitychange", resume);
  window.addEventListener("online", resume);
  return ()=>{
    valid=false;
    document.removeEventListener("visibilitychange",resume);
    window.removeEventListener("online",resume);
  };
}
