import asyncio
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.request import Request, urlopen

import uvicorn
from fake_agents import hermes_server
from fastapi.responses import JSONResponse

env = Path(os.environ["HERMES_HOME"]) / ".env"
execute = hermes_server.execute


async def execute_with_delivery_check(run, task, step, slow_step):
    match = re.search(r"This is a connection test\. Return exactly ([0-9a-f-]{36}) as the result summary\.", task)
    if not match:
        return await execute(run, task, step, slow_step)
    run.status = "running"
    await run.pause(step)
    run.emit("message.delta", delta=match[1])
    run.finish("completed", output=match[1])


def record_admission(status):
    with Path("/tmp/admissions").open("a") as log:
        print(status, file=log)


if sys.argv[1:] == ["serve"]:
    key = secrets.token_hex(32)
    env.parent.mkdir(exist_ok=True)
    env.write_text(f"API_SERVER_KEY={key}\nUNRELATED=preserved\n")
    env.chmod(0o600)
    (env.parent / "config.yaml").write_text("mcp_servers:\n  another:\n    command: elsewhere\n")
    hermes_server.execute = execute_with_delivery_check
    app = hermes_server.create_app(key, step=0.3, slow_step=8.0)

    @app.middleware("http")
    async def count_admission(request, call_next):
        if request.url.path.startswith("/v1/") and await asyncio.to_thread(Path("/tmp/runs-unavailable").exists):
            return JSONResponse({"detail": "Runs API has not been enabled"}, status_code=404)
        response = await call_next(request)
        if request.method == "POST" and request.url.path == "/v1/runs":
            assert "idempotency-key" not in request.headers
            await asyncio.to_thread(record_admission, response.status_code)
            if await asyncio.to_thread(Path("/tmp/hold-admission").exists):
                # Hermes has accepted the run. Give the test time to kill the client before headers.
                await asyncio.sleep(15)
        return response

    uvicorn.run(app, host="127.0.0.1", port=8642, log_level="warning")
else:
    path, = sys.argv[1:]
    key = next(line.split("=", 1)[1] for line in env.read_text().splitlines() if line.startswith("API_SERVER_KEY="))
    request = Request("http://127.0.0.1:8642" + path, headers={"Authorization": f"Bearer {key}"})
    with urlopen(request, timeout=3) as response:
        print(response.read().decode())
