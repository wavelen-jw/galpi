import type {Binding} from "onedit-ai-host-sdk";
import {same} from "./selectionStatus";

export async function hash(data: ArrayBuffer) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}
export function requireSame(a: Binding, b: Binding) {
  if (!same(a, b)) throw Error("STALE_DOCUMENT");
}
