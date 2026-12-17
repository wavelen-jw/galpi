import type { Chat } from "./chatTypes";

// A full response is also the protocol for older servers and diverged branches.
export async function readChat(
  fetchChat: (path: string) => Promise<Chat & { after?: string }>,
  id: string, previous?: Chat, expected?: string,
): Promise<Chat> {
  const url = "/chats/" + id;
  const parent = previous?.turns.at(-1);
  if (!expected || previous?.id !== id || !parent || parent.status !== "completed" ||
      previous.head !== parent.id) return fetchChat(url);

  const { after, ...chat } = await fetchChat(url + "?after=" + encodeURIComponent(parent.id));
  if (after === undefined) return chat;
  const [child] = chat.turns;
  if (chat.id !== id || after !== parent.id || chat.turns.length !== 1 ||
      chat.head !== expected || child.id !== expected || child.parent !== parent.id ||
      child.workspace !== parent.workspace) return fetchChat(url);
  return { ...chat, turns: [...previous.turns, child] };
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
