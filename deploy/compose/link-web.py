"""Compose-only adapter between the existing loopback client and the Link socket."""
import asyncio
from contextlib import suppress

import uvicorn


async def pipe(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def relay(reader, writer):
    writers = [writer]
    tasks = []
    try:
        upstream, link = await asyncio.open_unix_connection("/bridge/link.sock")
        writers.append(link)
        tasks.append(asyncio.create_task(pipe(reader, link)))
        tasks.append(asyncio.create_task(pipe(upstream, writer)))
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except OSError:
        # A restarting Link must not make an ordinary Galpi request fail.
        return
    finally:
        for task in tasks:
            task.cancel()
        for stream in writers:
            stream.close()
        await asyncio.gather(*tasks, return_exceptions=True)
        for stream in writers:
            with suppress(OSError):
                await stream.wait_closed()


async def main():
    config = uvicorn.Config("galpi.standalone:create_site", factory=True, host="0.0.0.0", port=8000,
                            timeout_graceful_shutdown=30, access_log=False)
    server = uvicorn.Server(config)
    async with await asyncio.start_server(relay, "127.0.0.1", 23866):
        await server.serve()
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
