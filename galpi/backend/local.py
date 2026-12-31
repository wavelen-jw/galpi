"""Loopback-only optional Responses-compatible provider. Never use OpenAI credentials."""

import os
from urllib.parse import urlparse
from .compaction import Capabilities, SUMMARY_GUIDE
from openai import AsyncOpenAI
from .runtime import GUIDE
from .provider import original


class Local:
    verify_model = False

    def __init__(self, url, model):
        parsed = urlparse(url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "::1"}
            or parsed.username
            or parsed.query
        ):
            raise ValueError("local_endpoint_must_be_loopback")
        if not model or "/history=" in model:
            raise ValueError("invalid_local_model")
        self.protocol = os.getenv("CHATNEXT_LOCAL_PROTOCOL", "responses")
        if self.protocol not in {"responses", "chat"}:
            raise ValueError("invalid_local_protocol")
        self.capabilities = Capabilities(
            int(os.getenv("CHATNEXT_LOCAL_CONTEXT", "32768")),
            int(os.getenv("CHATNEXT_LOCAL_MAX_OUTPUT", "8192")),
        )
        self.compact_at = int(os.getenv("CHATNEXT_LOCAL_COMPACT_AT", "0")) or None
        self.summary_settings = {"protocol": self.protocol}
        self.url, self.model = url, model
        from urllib.parse import quote

        self.key = f"local/{url}/{quote(model, safe='')}"

    def client(self):
        import httpx2

        return AsyncOpenAI(
            base_url=self.url,
            api_key="local-unused",
            timeout=60,
            max_retries=0,
            http_client=httpx2.AsyncClient(trust_env=False, follow_redirects=False),
        )

    async def summarize(self, packet, cap):
        async with self.client() as api:
            if self.protocol == "chat":
                r = await api.chat.completions.create(
                    model=self.model,
                    max_tokens=cap,
                    messages=[
                        {"role": "system", "content": SUMMARY_GUIDE},
                        {"role": "user", "content": packet},
                    ],
                )
                c = r.choices[0]
                if self.verify_model and r.model != self.model:
                    raise ValueError("local_model_mismatch")
                return dict(
                    status="completed" if c.finish_reason == "stop" else "incomplete",
                    reason=c.finish_reason,
                    text=c.message.content,
                    usage=usage(r.usage),
                    request_id=r._request_id,
                )
            r = await api.responses.create(
                model=self.model,
                store=False,
                instructions=SUMMARY_GUIDE,
                input=packet,
                max_output_tokens=cap,
            )
            if self.verify_model and r.model != self.model:
                raise ValueError("local_model_mismatch")
            return dict(
                status=r.status,
                text=r.output_text,
                usage=original(r.usage) if r.usage else {},
                reason=getattr(r.incomplete_details, "reason", None),
                request_id=r._request_id,
            )

    async def stream(self, inputs, tools, final, cap):
        async with self.client() as api:
            if self.protocol == "chat":
                async for event in self.chat_stream(api, inputs, tools, final, cap):
                    yield event
                return
            wire = [
                i for i in inputs if i.get("type") not in {"reasoning", "compaction"}
            ]
            s = await api.responses.create(
                model=self.model,
                store=False,
                input=wire,
                instructions=getattr(self, "instructions", GUIDE),
                stream=True,
                tools=tools,
                tool_choice="none" if final else "auto",
                max_output_tokens=cap,
            )
            async with s:
                async for e in s:
                    if (self.verify_model and e.type in ("response.created", "response.completed", "response.incomplete")
                            and getattr(getattr(e, "response", None), "model", None) != self.model):
                        raise ValueError("local_model_mismatch")
                    if e.type == "response.output_text.delta":
                        yield "delta", e.delta
                    elif e.type == "response.completed" or e.type == "response.incomplete":
                        yield "response", original(e.response)
                    elif e.type in {"error", "response.failed"}:
                        raise ValueError("local_provider_error")

    async def chat_stream(self, api, inputs, tools, final, cap):
        functions = [
            {
                "type": "function",
                "function": {k: v for k, v in spec.items() if k != "type"},
            }
            for spec in tools
        ]
        stream = await api.chat.completions.create(
            model=self.model,
            messages=chat_messages(inputs, getattr(self, "instructions", GUIDE)),
            tools=functions,
            tool_choice="none" if final else "auto",
            max_tokens=cap,
            stream=True,
            stream_options={"include_usage": True},
        )
        calls = {}
        text = ""
        finish = None
        tokens = {}
        async with stream:
            async for chunk in stream:
                if self.verify_model and chunk.model != self.model:
                    raise ValueError("local_model_mismatch")
                if chunk.usage:
                    tokens = usage(chunk.usage)
                for c in chunk.choices:
                    finish = c.finish_reason or finish
                    if c.delta.content:
                        text += c.delta.content
                        yield "delta", c.delta.content
                    for part in c.delta.tool_calls or []:
                        call = calls.setdefault(
                            part.index,
                            {
                                "type": "function_call",
                                "call_id": "",
                                "name": "",
                                "arguments": "",
                            },
                        )
                        if part.id:
                            call["call_id"] = part.id
                        if part.function:
                            call["name"] += part.function.name or ""
                            call["arguments"] += part.function.arguments or ""
        if not finish:
            raise ValueError("local_stream_interrupted")
        output = (
            [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                }
            ]
            if text
            else []
        )
        output.extend(calls[i] for i in sorted(calls))
        yield (
            "response",
            dict(
                status="completed"
                if finish in {"stop", "tool_calls"}
                else "incomplete",
                incomplete_details={
                    "reason": "max_output_tokens" if finish == "length" else finish
                },
                model=self.model,
                output=output,
                usage=tokens,
            ),
        )


def usage(value):
    return (
        dict(
            input_tokens=value.prompt_tokens,
            output_tokens=value.completion_tokens,
            total_tokens=value.total_tokens,
        )
        if value
        else {}
    )


def chat_messages(items, instructions=GUIDE):
    messages: list[dict] = [{"role": "system", "content": instructions}]
    for i in items:
        kind = i.get("type")
        if kind == "function_call":
            if not messages[-1].get("tool_calls"):
                messages.append(
                    {"role": "assistant", "content": None, "tool_calls": []}
                )
            messages[-1]["tool_calls"].append(
                {
                    "id": i["call_id"],
                    "type": "function",
                    "function": {"name": i["name"], "arguments": i["arguments"]},
                }
            )
        elif kind == "function_call_output":
            messages.append(
                {"role": "tool", "tool_call_id": i["call_id"], "content": i["output"]}
            )
        elif i.get("role"):
            body = i["content"]
            if isinstance(body, list):
                if any(
                    p.get("type") not in {"input_text", "output_text", "refusal"}
                    for p in body
                ):
                    raise ValueError("local_media_not_supported")
                body = "\n".join(p.get("text", p.get("refusal", "")) for p in body)
            messages.append(
                {
                    "role": "system" if i["role"] == "developer" else i["role"],
                    "content": body,
                }
            )
    return messages
