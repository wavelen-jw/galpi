// Installed only in a configured service frame. No credentials or Galpi ticket
// cross this interface. The parent and server enforce the operation independently.
(function installService(entry) {
  "use strict";
  const nativeFetch = window.fetch.bind(window);
  const base = new URL(entry);
  const frame = new URL(".", location.href);
  const failure = () => new TypeError("허용된 내부 서비스 요청을 확인하세요.");

  function address(input) {
    let target = new URL(input instanceof Request ? input.url : String(input), base);
    if (target.username || target.password || target.hash) throw failure();
    // Some libraries resolve relative URLs against document.location first.
    if (target.origin === frame.origin) {
      if (target.pathname.startsWith(frame.pathname)) {
        const path = target.pathname.slice(frame.pathname.length);
        if (path.startsWith("assets/")) return target;
        target = new URL(path + target.search, base);
      } else {
        target = new URL(target.pathname + target.search, base);
      }
    }
    if (target.origin !== base.origin) throw failure();
    return target;
  }

  window.fetch = async function fetch(input, options) {
    const url = address(input);
    if (url.origin === frame.origin) {
      if (!url.href.startsWith(frame.href + "assets/")) throw failure();
      return nativeFetch(url, {credentials:"omit", signal:options?.signal});
    }
    const request = new Request(input instanceof Request ? input : url, options);
    const {method, signal} = request;
    if (!["GET","POST"].includes(method)) throw failure();
    if (signal.aborted) throw signal.reason;
    const body = method === "POST" ? await request.text() : null;
    if (signal.aborted) throw signal.reason;
    return new Promise((resolve, reject) => {
      const {port1, port2} = new MessageChannel();
      function close() {
        signal.removeEventListener("abort", abort);
        port1.close();
      }
      function abort() { port1.postMessage({type:"abort"}); close(); reject(signal.reason); }
      signal.addEventListener("abort", abort, {once:true});
      port1.onmessage = ({data}) => {
        close();
        if (!data?.ok) return reject(new TypeError(data?.error || failure().message));
        const {status,body,contentType} = data.value;
        try {
          const response = new Response([204,205,304].includes(status) ? null : body,
            {status, headers:{"Content-Type":contentType}});
          Object.defineProperty(response, "url", {value:url.href});
          resolve(response);
        } catch { reject(failure()); }
      };
      parent.postMessage({type:"galpi.service.v1", method, url:url.href, body},
        frame.origin, [port2]);
    });
  };

  // Async text/JSON compatibility for existing XMLHttpRequest clients.
  class ServiceRequest extends EventTarget {
    readyState = 0;
    status = 0;
    statusText = "";
    responseURL = "";
    responseType = "";
    response = null;
    responseText = "";
    timeout = 0;
    upload = new EventTarget();
    #request;
    #headers;
    #controller;
    #timer;
    #emit(name) {
      const event = new ProgressEvent(name);
      this.dispatchEvent(event);
      this["on" + name]?.(event);
    }
    #state(n) {
      this.readyState = n;
      this.#emit("readystatechange");
    }
    open(method, url, async=true, user=null, password=null) {
      if (!async || user !== null || password !== null) throw failure();
      this.abort();
      this.#request = {method, url, headers:new Headers()};
      this.#headers = new Headers();
      this.response = null;
      this.responseURL = this.responseText = this.statusText = "";
      this.status = 0;
      this.#state(1);
    }
    setRequestHeader(key, value) { this.#request.headers.append(key,value); }
    getResponseHeader(key) { return this.#headers.get(key); }
    getAllResponseHeaders() {
      return Array.from(this.#headers, ([k,v]) => k + ": " + v + "\r\n").join("");
    }
    #finish(kind) {
      clearTimeout(this.#timer);
      this.#controller = null;
      this.#state(4);
      this.#emit(kind);
      this.#emit("loadend");
    }
    abort() {
      if (!this.#controller) return;
      this.#controller.abort();
      this.#finish("abort");
    }
    send(body=null) {
      if (this.readyState !== 1 || this.#controller || !["","text","json"].includes(this.responseType)) throw failure();
      const {url,method,headers} = this.#request;
      const controller = this.#controller = new AbortController();
      if (this.timeout > 0) this.#timer = setTimeout(() => {
        controller.abort();
        this.#finish("timeout");
      }, this.timeout);
      window.fetch(url, {method,headers,body,signal:controller.signal}).then(async response => {
        const text = await response.text();
        if (this.#controller !== controller) return;
        this.status = response.status;
        this.responseURL = response.url;
        this.#headers = response.headers;
        this.#state(2);
        if (this.#controller !== controller) return;
        this.#state(3);
        if (this.#controller !== controller) return;
        this.responseText = text;
        this.response = text;
        if (this.responseType === "json") {
          try { this.response = JSON.parse(text); } catch { this.response = null; }
        }
        this.#finish("load");
      }).catch(() => {
        if (this.#controller === controller) this.#finish("error");
      });
    }
  }
  const states = {UNSENT:0,OPENED:1,HEADERS_RECEIVED:2,LOADING:3,DONE:4};
  Object.assign(ServiceRequest,states);
  Object.assign(ServiceRequest.prototype,states);
  window.XMLHttpRequest = ServiceRequest;
})
