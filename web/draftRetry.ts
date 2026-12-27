/**
 * Only for checkpoint-start and checkpoint. The server accepts a repeated
 * registration for the same binding and deduplicates writes by writeId.
 * Keep the serialized session, binding, ifMatch, writeId and export together.
 */
export async function fetchDraft(
  url: string,
  init: RequestInit & { body: string | ArrayBuffer },
  active: () => boolean = () => true,
): Promise<Response> {
  const request = { ...init, headers: new Headers(init.headers) };
  const checkActive = () => {
    request.signal?.throwIfAborted();
    if (!active()) throw new DOMException("Draft writer closed", "AbortError");
  };
  checkActive();
  try {
    const response = await fetch(url, request);
    if (response.ok) {
      // An acknowledgement can be cut off after the response headers arrive.
      // Keep the original body for the caller's receipt validation.
      await response.clone().json();
      return response;
    }
    if (![500, 502, 503, 504].includes(response.status)) return response;
    void response.body?.cancel().catch(() => {});
  } catch (error) {
    if (!(error instanceof TypeError || error instanceof SyntaxError)) throw error;
    checkActive();
  }
  await new Promise(resolve => setTimeout(resolve, 250));
  checkActive();
  return fetch(url, request);
}
