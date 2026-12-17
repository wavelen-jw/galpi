"""Read-only JSON-RPC over Streamable HTTP. The public docs route is fixed."""

import json
import httpx

URL = "https://developers.openai.com/mcp"


async def docs(query, transport=None):
    if not isinstance(query, str) or not 0 < len(query) <= 700:
        raise ValueError("query_length")
    return await read_tool(URL, "search_openai_docs", {"query": query}, transport=transport)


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
                if r.headers.get("mcp-session-id"):
                    headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
                if "id" not in payload:
                    return
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > 1500000:
                        raise ValueError("mcp_size_limit")
                text = buf.decode()
                values = (
                    [
                        json.loads(line[5:])
                        for line in text.splitlines()
                        if line.startswith("data:")
                    ]
                    if "text/event-stream" in r.headers.get("content-type", "")
                    else [json.loads(text)]
                )
                for v in values:
                    if isinstance(v, dict) and v.get("id") == payload["id"] and "result" in v:
                        return v["result"]
                raise ValueError("mcp_remote_error")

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
            if not isinstance(hello, dict) or not isinstance(hello.get("protocolVersion"), str):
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
                await http.delete(endpoint, headers=headers)
