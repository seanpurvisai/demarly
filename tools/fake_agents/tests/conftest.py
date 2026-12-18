import asyncio
import socket
from contextlib import asynccontextmanager, nullcontext

import pytest
import uvicorn


class LocalServer(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


@pytest.fixture
def serve():
    @asynccontextmanager
    async def start(app):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            for port in range(8645, 8661):
                try:
                    listener.bind(("127.0.0.1", port))
                except OSError:
                    continue
                break
            else:
                raise RuntimeError("No free local test port in 8645–8660")

            server = LocalServer(
                uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=1)
            )
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("Local test server exited during startup")
                        await asyncio.sleep(0.01)
                yield f"http://127.0.0.1:{port}"
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=5)

    return start
