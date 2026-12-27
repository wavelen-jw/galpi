"""Read-only JSON-RPC over Streamable HTTP. The public docs route is fixed."""

import json
import re
import httpx

URL = "https://developers.openai.com/mcp"


async def docs(query, transport=None):
    if not isinstance(query, str) or not 0 < len(query) <= 700:
        raise ValueError("query_length")
    return await read_tool(URL, "search_openai_docs", {"query": query}, transport=transport)


async def _reply(response, request_id):
    """Bound the decoded response and stop as soon as an SSE result arrives."""
    is_sse = "text/event-stream" in response.headers.get("content-type", "").lower()
    size = 0
    pending = bytearray()
    parts = []

    def decode(data):
        value = json.loads(data)
        if isinstance(value, dict) and value.get("id") == request_id:
            if "result" not in value:
                raise ValueError("mcp_remote_error")
            return value
        return None

    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > 1_500_000:
            raise ValueError("mcp_size_limit")
        pending.extend(chunk)
        if is_sse and b"\n" in chunk:
            *lines, tail = pending.split(b"\n")
            pending = tail
            for line in lines:
                line = line.rstrip(b"\r")
                if line.startswith(b"data:"):
                    parts.append(line[5:].lstrip())
                elif not line and parts:
                    value = decode(b"\n".join(parts))
                    if value:
                        return value["result"]
                    parts.clear()
    if is_sse:
        if pending.startswith(b"data:"):
            parts.append(pending[5:].lstrip())
        pending = b"\n".join(parts)
    if pending and (value := decode(pending)):
        return value["result"]
    raise ValueError("mcp_remote_error")


async def read_tool(endpoint, name, arguments, *, transport=None, auth_headers=None):
    """The host supplies the endpoint and read-only method, never the model."""
    headers = {"Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient(
        transport=transport, timeout=12, follow_redirects=False, trust_env=False,
        headers=auth_headers
    ) as http:

        async def rpc(payload):
            async with http.stream(
                "POST", endpoint, json={"jsonrpc": "2.0", **payload}, headers=headers
            ) as r:
                r.raise_for_status()
                session = r.headers.get("mcp-session-id")
                if session:
                    if not re.fullmatch(r"[!-~]{1,1024}", session):
                        raise ValueError("mcp_remote_error")
                    headers["Mcp-Session-Id"] = session
                if "id" in payload:
                    return await _reply(r, payload["id"])

        try:
            hello = await rpc(
                dict(
                    id=1,
                    method="initialize",
                    params=dict(
                        protocolVersion="2025-03-26",
                        capabilities={},
                        clientInfo=dict(name="chat-next", version="0.1"),
                    ),
                )
            )
            if (not isinstance(hello, dict) or not isinstance(hello.get("protocolVersion"), str)
                    or not re.fullmatch(r"[!-~]{1,64}", hello["protocolVersion"])):
                raise ValueError("mcp_remote_error")
            headers["Mcp-Protocol-Version"] = hello["protocolVersion"]
            await rpc(dict(method="notifications/initialized"))
            return await rpc(
                dict(
                    id=2,
                    method="tools/call",
                    params={
                        "name": name,
                        "arguments": arguments,
                    },
                )
            )
        finally:
            if "Mcp-Session-Id" in headers:
                async with http.stream("DELETE", endpoint, headers=headers):
                    pass
