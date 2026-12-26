/**
 * Host example for onedit-ai-host-sdk 1.7.0. One writer belongs to ONE
 * authenticated host slot, document instance, working copy and saved version.
 * The host, not this module, owns the slot, authorization and atomic storage.
 */
import type { Binding, Export, OneditHostClient, State } from 'onedit-ai-host-sdk';

export type Head = string | null; // null means create only if absent
export type DraftWrite = {
  slot: string; ifMatch: Head; writeId: string; binding: Binding;
  bytes: ArrayBuffer; byteLength: number; sha256: string;
};
export type DraftAck = { version: Head; unchanged?:true; writeId: string; sha256: string };
export type Checkpoint = { binding: Binding; version: Head; status: 'stored' | 'clean' | 'current' };
export type Notice =
  | { kind: 'stored'; result: Checkpoint }
  | { kind: 'deferred' | 'stopped'; code: string };
export type WriterOptions = {
  binding: Binding; slot: string; version: Head; emptyAt?: Binding;
  put: (draft: DraftWrite, signal: AbortSignal) => Promise<DraftAck>;
  compare?: (out: Pick<Export,'binding'|'exportId'|'sha256'>) => Promise<void>;
  notify?: (event: Notice) => void;
  idleMs?: number; maxDelayMs?: number;
};

export class DraftError extends Error {
  readonly code: string;
  constructor(code: string, options?: ErrorOptions) { super(code, options); this.code=code; }
}
export function errorCode(e: unknown): string {
  const code = (e as {code?: unknown} | null)?.code;
  return typeof code === 'string' ? code : 'DRAFT_IO_ERROR';
}
// v1.7.0 synthesizes these IDs only while no Host document is bound.
// Only treat this state as a candidate for initial adoption, never as an exportable copy.
export function unboundPlaceholder(b: Binding): boolean {
  return b.documentId === b.documentInstanceId && b.workingCopyId === b.documentInstanceId &&
    b.hostVersion === 'local';
}
export function sameCopy(a: Binding, b: Binding): boolean {
  return a.documentInstanceId === b.documentInstanceId && a.documentId === b.documentId &&
    a.workingCopyId === b.workingCopyId;
}
export function sameBinding(a: Binding, b: Binding): boolean {
  return sameCopy(a, b) && a.mutationRevision === b.mutationRevision && a.hostVersion === b.hostVersion;
}
const temporary = (e: unknown) => ['BUSY','COMPOSITION_IN_PROGRESS','STALE_DOCUMENT','EDIT_MOVED'].includes(errorCode(e));
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

// getState authorizes the revision at the start of the request. Onedit can
// return a newer revision if the user typed while that request was in flight.
// Only use a changed revision once the authority has seen it too.
export async function exportState(previous: Binding, read: () => Promise<State>, purpose: 'export'|'release'='export'): Promise<State> {
  for (let attempt=0; attempt<3; attempt++) {
    const state=await read();
    const next=state.binding;
    if (sameBinding(previous,next)) return state;
    if (!sameCopy(previous,next)) throw new DraftError('WORKING_COPY_CHANGED');
    // A completed save may advance hostVersion with an older ticket pending.
    // Only cleanup of that exact ticket can follow it, never a new export.
    if ((purpose==='export' && previous.hostVersion!==next.hostVersion) ||
        next.mutationRevision<previous.mutationRevision)
      throw new DraftError('STALE_DOCUMENT');
    previous=next;
  }
  throw new DraftError('EDIT_MOVED');
}

/** Acknowledge neither a download nor a draft. Release only our own handle.
 * Manual typing, another save or an IME can intervene during authority checks. */
export async function releaseHandle(client: OneditHostClient, owner: Binding, exportId: string) {
  let rejected:Binding|undefined;
  for (const delay of [0, 40, 120]) {
    if (delay) await sleep(delay);
    let current:Binding|undefined;
    try {
      const {binding} = await exportState(owner, () => client.request('getState', {}), 'release');
      // An edit can move the authority's binding between getState and release.
      // Retry only this non-writing release, on a verified newer revision.
      if (rejected && (binding.hostVersion!==rejected.hostVersion ||
          binding.mutationRevision<=rejected.mutationRevision)) throw new DraftError('PERMISSION_DENIED');
      current=binding;
      await client.request('releaseExport', {exportId}, {binding});
      return; // released:false means no longer pending
    } catch (e) {
      if (errorCode(e)==='WORKING_COPY_CHANGED') return; // adoption revoked the previous handles
      if (current && errorCode(e)==='PERMISSION_DENIED' && !rejected && delay!==120) {
        rejected=current;
        continue;
      }
      if (!temporary(e) || errorCode(e)==='EDIT_MOVED' || delay === 120) throw e;
    }
  }
}

export async function watchWorkingCopy(client: OneditHostClient, options: WriterOptions) {
  const {slot, put, notify, idleMs = 1500, maxDelayMs = 8000} = options;
  const owner = structuredClone(options.binding);
  let version = options.version;
  if (!slot || (version !== null && !version) || !(idleMs >= 0 && maxDelayMs > 0))
    throw new DraftError('INVALID_DRAFT_OPTIONS');
  const caps = await client.request('getCapabilities', {});
  if (!caps.methods.includes('getState') || !caps.methods.includes('exportDocument') ||
      !caps.methods.includes('releaseExport') || !caps.formats.export.includes('hwpx'))
    throw new DraftError('DRAFT_UNAVAILABLE');
  // A newly connected, unbound placeholder cannot export. Use an approved
  // prepare/commit (including a blank paragraph) or checked open first.
  if (unboundPlaceholder(owner)) throw new DraftError('HOST_DOCUMENT_REQUIRED');

  let last: Binding | undefined, inFlight: Promise<Checkpoint> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined, pendingSince: number | undefined;
  let stopped: string | undefined, unannounced = false;
  // Retain only the ticket and its exact revision, never the exported bytes.
  // No new export may start until the previous ticket is settled.
  let pendingRelease: Pick<Export,'binding'|'exportId'> | undefined;
  async function drain() {
    if (!pendingRelease) return;
    try {
      await releaseHandle(client, pendingRelease.binding, pendingRelease.exportId);
      pendingRelease = undefined;
    } catch (e) {
      if (temporary(e)) throw e;
      throw new DraftError('EXPORT_RELEASE_FAILED', {cause:e});
    }
  }
  const controller = new AbortController();
  const inform = (event: Notice) => { try { notify?.(structuredClone(event)); } catch { /* presentation only */ } };
  function clear() {
    clearTimeout(timer);
    timer = pendingSince = undefined;
  }
  function stop(code: string) {
    if (stopped) return;
    stopped = code;
    clear();
    unsubscribe();
    controller.abort();
    if (code !== 'STOPPED') inform({kind:'stopped',code});
  }
  function alive() { if (stopped) throw new DraftError(stopped); }
  function fence(s: State) {
    alive();
    if (!sameCopy(owner, s.binding)) throw new DraftError('WORKING_COPY_CHANGED');
    if (owner.hostVersion !== s.binding.hostVersion) throw new DraftError('BASE_VERSION_CHANGED');
    if (s.readonly) throw new DraftError('READ_ONLY');
  }
  async function current() {
    alive();
    const state = await client.request('getState', {});
    fence(state);
    if (state.composition) throw new DraftError('COMPOSITION_IN_PROGRESS');
    return state;
  }
  function schedule(immediate = false, retry = false) {
    if (stopped) return;
    const now = performance.now();
    pendingSince ??= now;
    clearTimeout(timer);
    timer = setTimeout(() => { void flush().catch(() => {}); },
      immediate ? 0 : Math.max(retry ? 350 : 0, Math.min(idleMs, pendingSince + maxDelayMs - now)));
  }
  let observed = owner;
  const unsubscribe = client.subscribe(event => {
    if (event.event === 'session-closed') return stop('SESSION_CLOSED');
    if (!['document-changed','dirty-changed','saved','resync-required'].includes(event.event)) return;
    if (event.state) {
      try { fence(event.state); } catch (e) { stop(errorCode(e)); return; }
      observed=event.state.binding;
    }
    schedule(event.event === 'resync-required');
  });

  async function checkpoint(): Promise<Checkpoint> {
    await drain();
    const {binding, dirty} = await exportState(observed,current);
    observed=binding;
    if (!dirty || (options.emptyAt && sameBinding(options.emptyAt,binding))) return {status:'clean', version, binding};
    if (last && sameBinding(last, binding)) {
      // A previous write was accepted just as composition or a modal began.
      if (unannounced) return announce(binding);
      return {status:'current', version, binding};
    }
    alive();
    const out = await client.request('exportDocument', {format:'hwpx'}, {binding}).catch(async e => {
      // A checked export can also detect an edit during its own async verification.
      // Retry a generic refusal only when a freshly observed revision changed.
      if (errorCode(e) === 'INVALID_REQUEST' && !sameBinding((await current()).binding, binding))
        throw new DraftError('EDIT_MOVED', {cause:e});
      throw e;
    });
    try {
      // The SDK verifies transferred length and SHA-256 before resolving.
      if (!sameBinding(binding, out.binding) || out.exportRevision !== binding.mutationRevision ||
          out.bytes.byteLength !== out.byteLength || out.format !== 'hwpx')
        throw new DraftError('EXPORT_MISMATCH');
      // A display comparison needs this live handle. Do not export again or
      // release a manual save's ticket. Storage still verifies the full bytes.
      if (!stopped && options.compare) await options.compare(out);
    } finally {
      // Release before any network write. A transport failure cannot consume
      // one more slot on the next edit. Never use a different save's exportId.
      pendingRelease = {exportId:out.exportId,binding:out.binding};
      await drain();
    }
    const before = await current();
    if (!before.dirty || !sameBinding(before.binding, binding)) throw new DraftError('EDIT_MOVED');
    alive();
    const writeId = crypto.randomUUID();
    let ack: DraftAck;
    try {
      ack = await put({slot, ifMatch:version, writeId, binding:structuredClone(binding),
        bytes:out.bytes, byteLength:out.byteLength, sha256:out.sha256}, controller.signal);
    } catch (cause) {
      // Only a rejected, older export of this exact instance may be replaced
      // by a fresh export. Never adopt a remote version on this path.
      if (cause instanceof DraftError && cause.code === 'REVISION_REJECTED') {
        const latest = await current(); // fences document, working copy and base
        if (latest.binding.mutationRevision > binding.mutationRevision)
          throw new DraftError('EDIT_MOVED', {cause});
      }
      // A storage timeout may have committed. Never rebase onto a newer head.
      throw new DraftError(errorCode(cause) === 'DRAFT_CONFLICT' ? 'DRAFT_CONFLICT' : 'DRAFT_WRITE_UNKNOWN', {cause});
    }
    alive();
    const accepted=ack?.unchanged===true ? ack.version===null :
      !!ack?.version && typeof ack.version==='string' && ack.version!==version;
    if (!accepted || ack.writeId !== writeId || ack.sha256 !== out.sha256)
      throw new DraftError('DRAFT_ACK_MISMATCH');
    version = ack.version;
    last = structuredClone(binding);
    unannounced = true;
    const after = await current();
    if (!sameBinding(after.binding, binding) || !after.dirty) throw new DraftError('EDIT_MOVED');
    alive();
    return announce(binding);
  }

  function announce(binding: Binding): Checkpoint {
    unannounced = false;
    const result: Checkpoint = {status:'stored', version, binding};
    inform({kind:'stored', result});
    return result;
  }

  function run(): Promise<Checkpoint> {
    if (inFlight) return inFlight;
    clear();
    inFlight = checkpoint().catch(e => {
      if (!stopped && temporary(e)) {
        inform({kind:'deferred',code:errorCode(e)});
        if (!timer) schedule(false, true);
      } else stop(errorCode(e));
      throw e;
    }).finally(() => { inFlight = undefined; });
    return inFlight;
  }
  /** Flush before switching, and keep the editor on any error. A concurrent
   * edit makes this reject; the scheduled writer still follows that edit. */
  async function flush() {
    alive();
    if (inFlight) {
      try { await inFlight; } catch (e) { if (!temporary(e)) throw e; }
      alive();
    }
    return run();
  }
  try {
    const initial = await client.request('getState', {});
    fence(initial);
    if (initial.dirty) schedule(); // includes a newly committed revision 0
  } catch (e) { stop(errorCode(e)); throw e; }
  return {
    flush,
    get version() { return version; },
    get stopped() { return stopped; },
    async stop() {
      stop('STOPPED');
      // Keep the connection alive until any in-flight handle is released.
      if (inFlight) await inFlight.catch(() => {});
      if (pendingRelease && stopped !== 'SESSION_CLOSED') await drain();
    },
  };
}
