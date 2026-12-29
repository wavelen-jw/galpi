// Loaded only inside the Galpi live editor frame. Keep the pinned kit intact.
// Only switch before the first open. From then on recovery and unsent edits
// belong to Onedit, even if an acknowledgement is lost.
(() => {
  const Native = window.WebSocket ?? function unavailable() { throw new Error('No WebSocket'); };
  const live = 'wss://' + location.host + '/r/';
  // The live bridge uses onopen, onclose, onmessage and arraybuffer frames.
  class EditorSocket {
    readyState = 0;
    native;
    channel;
    pending = Promise.resolve();
    queued = 0;
    sent = 0;
    received = 0;
    abort = new AbortController();

    constructor(...args) {
      const [url] = args;
      if (args.length !== 1 || typeof url !== 'string' || !url.startsWith(live) ||
          !/^[0-9a-f]{36}\/live$/.test(url.slice(live.length))) {
        return new Native(...args);
      }
      this.path = new URL(url).pathname;
      try {
        const socket = this.native = new Native(url);
        socket.binaryType = 'arraybuffer';
        // A stalled upgrade must not consume the entire admission window.
        this.timer = setTimeout(() => this.fallback(), 2500);
        socket.onopen = () => {
          clearTimeout(this.timer);
          if (this.native === socket) this.open();
        };
        socket.onmessage = event => {
          if (this.native === socket && this.readyState === 1) this.onmessage?.(event);
        };
        socket.onclose = event => {
          if (this.native !== socket) return;
          if (this.readyState === 0 && event.code === 1006) this.fallback();
          else this.finish(event.code);
        };
      } catch {
        queueMicrotask(() => this.fallback());
      }
    }

    open() {
      if (this.readyState !== 0) return;
      this.readyState = 1;
      this.onopen?.(new Event('open'));
    }

    fallback() {
      if (this.readyState !== 0) return;
      const abandoned = this.native;
      this.native = null;
      clearTimeout(this.timer);
      abandoned?.close();
      this.open();
    }

    request(action, body, sequence) {
      const headers = {'X-Galpi-Live': action, 'Content-Type': 'application/octet-stream'};
      if (this.channel) headers['X-Galpi-Channel'] = this.channel;
      if (sequence) headers['X-Galpi-Seq'] = String(sequence);
      const end = action === 'close';
      return fetch(this.path, {
        method: 'POST', body, headers, credentials: 'same-origin', redirect: 'error',
        cache: 'no-store', keepalive: end,
        signal: end ? undefined : AbortSignal.any([this.abort.signal, AbortSignal.timeout(20000)])
      }).then(response => {
        if (!response.ok) throw response.status;
        return response;
      });
    }

    send(data) {
      if (this.readyState !== 1) throw new DOMException('Not open', 'InvalidStateError');
      if (this.native) return this.native.send(data);
      const text = typeof data === 'string';
      const size = text ? data.length * 2 : data.byteLength;
      this.queued += size;
      if (this.queued > 16 * 1024 * 1024) return this.finish(1011);
      const frame = text ? data : data instanceof ArrayBuffer ? data.slice(0) :
        new Uint8Array(data.buffer, data.byteOffset, data.byteLength).slice();
      this.pending = this.pending.then(async () => {
        if (this.readyState !== 1) return;
        if (!this.channel) {
          // Reuse the original enter message. Never request another ticket.
          const res = await this.request('enter', frame);
          this.channel = res.headers.get('X-Galpi-Channel');
          if (res.status !== 201 || !this.channel) throw 503;
          this.poll().catch(error => this.fail(error));
        } else {
          await this.request(text ? 'text' : 'binary', frame, ++this.sent);
        }
        this.queued -= size;
      }).catch(error => this.fail(error));
    }

    async poll() {
      while (this.readyState === 1) {
        const res = await this.request('poll', undefined, ++this.received);
        if (res.status === 204) continue;
        const kind = res.headers.get('X-Galpi-Live');
        if (kind !== 'text' && kind !== 'binary') throw 503;
        const data = await (kind === 'text' ? res.text() : res.arrayBuffer());
        if (this.readyState === 1) this.onmessage?.(new MessageEvent('message', {data}));
      }
    }

    fail(status) {
      if (status === 403 || status === 410) this.channel = undefined;
      this.finish(status === 403 ? 4003 : 1011);
    }

    close() {
      this.finish(1000);
    }

    finish(code) {
      if (this.readyState === 3) return;
      this.readyState = 3;
      clearTimeout(this.timer);
      this.native?.close();
      this.abort.abort();
      if (this.channel) this.request('close').catch(() => {});
      queueMicrotask(() => this.onclose?.(new CloseEvent('close', {code})));
    }
  }
  // Retain WebSocket's constants and a common send method for both paths.
  Object.setPrototypeOf(EditorSocket, Native);
  window.WebSocket = EditorSocket;
})();
