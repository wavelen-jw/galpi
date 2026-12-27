"""Read-only JSON-RPC over Streamable HTTP. The public docs route is fixed."""

from contextlib import asynccontextmanager
import json
import re
import httpx

URL = "https://developers.openai.com/mcp"


async def docs(query, transport=None):
    if not isinstance(query, str) or not 0 < len(query) <= 700:
        raise ValueError("query_length")
    return await read_tool(URL, "search_openai_docs", {"query": query}, transport=transport)


async def _reply(response, request_id, parse_float=None):
    """Bound the decoded response and stop as soon as an SSE result arrives."""
    is_sse = "text/event-stream" in response.headers.get("content-type", "").lower()
    size = 0
    pending = bytearray()
    parts = []

    def decode(data):
        value = json.loads(data, parse_float=parse_float)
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


@asynccontextmanager
async def _session(endpoint, *, transport, auth_headers):
    """Initialize one server-bound session for either discovery or execution."""
    headers = {"Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient(
        transport=transport, timeout=12, follow_redirects=False, trust_env=False,
        headers=auth_headers
    ) as http:

        async def rpc(payload, *, parse_float=None):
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
                    return await _reply(r, payload["id"], parse_float)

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
            yield rpc
        finally:
            if "Mcp-Session-Id" in headers:
                async with http.stream("DELETE", endpoint, headers=headers):
                    pass


async def read_tool(endpoint, name, arguments, *, transport=None, auth_headers=None, parse_float=None):
    """The host supplies the endpoint and read-only method, never the model."""
    async with _session(endpoint, transport=transport, auth_headers=auth_headers) as rpc:
        return await rpc(dict(id=2, method="tools/call", params={"name": name, "arguments": arguments}),
                         parse_float=parse_float)


async def list_tools(endpoint, *, transport=None, auth_headers=None):
    """Bound pagination in a single session. Discovery never invokes a tool."""
    tools = []
    seen = set()
    size = 0
    params = {}
    async with _session(endpoint, transport=transport, auth_headers=auth_headers) as rpc:
        for page in range(16):
            result = await rpc(dict(id=page+2, method="tools/list", params=params))
            if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
                raise ValueError("mcp_remote_error")
            size += len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode())
            if size > 1_500_000 or len(tools) + len(result["tools"]) > 256:
                raise ValueError("mcp_size_limit")
            tools.extend(result["tools"])
            cursor = result.get("nextCursor")
            if cursor is None:
                return tools
            if not isinstance(cursor, str) or not 0 < len(cursor) <= 2048 or cursor in seen:
                raise ValueError("mcp_remote_error")
            seen.add(cursor)
            params = {"cursor": cursor}
        raise ValueError("mcp_size_limit")
