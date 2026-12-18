"""Start and supervise the local Demarly stack."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import httpx
from dotenv import dotenv_values

from demarly.config import API_DIR, DEFAULT_DATABASE_URL, REPO_ROOT
from demarly.scripts.migrate import with_database

WINDOWS = os.name == "nt"
NPM = "npm.cmd" if WINDOWS else "npm"
COLORS = {"db": 34, "migrate": 36, "api": 32, "web": 35, "bridge": 33, "tunnel": 34, "hermes": 36}


def environment(values, database, api_port, web_port):
    env = dict(values)
    api = f"http://localhost:{api_port}"
    env.setdefault("PUBLIC_API_URL", api)
    env.setdefault("PUBLIC_WEB_URL", f"http://localhost:{web_port}")
    env.setdefault("NEXT_PUBLIC_API_URL", api + "/api")
    env.setdefault("NEXT_DIST_DIR", f".next-devlauncher-{web_port}")
    env["PORT"] = str(web_port)
    if database:
        env["DATABASE_URL"] = with_database(env.get("DATABASE_URL") or DEFAULT_DATABASE_URL, database)
    return env


def enrollment_file(platform, home, env):
    if platform == "win32":
        base = Path(env.get("LOCALAPPDATA", home / "AppData/Local")) / "Demarly/Bridge"
    elif platform == "darwin":
        base = home / "Library/Application Support/Demarly/Bridge"
    else:
        base = Path(env.get("XDG_CONFIG_HOME", home / ".config")) / "demarly-bridge"
    return base / "enrollment.json"


def healthy(name, response):
    if response.status_code != 200:
        return False
    if name == "web":
        return b"demarly" in response.content.lower() and b"/_next/" in response.content
    try:
        body = response.json()
        return isinstance(body, dict) and body.get("status") == "ok" and (name == "hermes" or "migrations" in body)
    except ValueError:
        return False


class Stack:
    def __init__(self, env):
        self.env = env
        self.token = env.pop("CLOUDFLARE_TUNNEL_TOKEN", "")
        env.pop("TUNNEL_TOKEN", None)
        self.children = {}
        self.stop = threading.Event()
        self.job = None
        if WINDOWS:
            import win32job

            self.job = win32job.CreateJobObject(None, "")
            kind = win32job.JobObjectExtendedLimitInformation
            info = win32job.QueryInformationJobObject(self.job, kind)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, kind, info)

    def start(self, name, cmd, cwd):
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env={**self.env, "TUNNEL_TOKEN": self.token} if name == "tunnel" else self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=not WINDOWS,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
        )
        self.children[name] = proc
        if WINDOWS:
            import win32job

            win32job.AssignProcessToJobObject(self.job, int(proc._handle))

        def relay():
            with proc.stdout as stream:
                for line in stream:
                    if self.token:
                        line = line.replace(self.token, "[redacted]")
                    print(f"\033[{COLORS[name]}m[{name}]\033[0m {line.rstrip()}", flush=True)

        threading.Thread(target=relay, daemon=True).start()
        return proc

    def check(self):
        if self.stop.is_set():
            raise KeyboardInterrupt
        for name, proc in self.children.items():
            if proc.poll() is not None:
                raise RuntimeError(f"{name} exited with status {proc.returncode}")

    def run(self, name, cmd, cwd):
        proc = self.start(name, cmd, cwd)
        while proc.poll() is None:
            if self.stop.wait(0.2):
                raise KeyboardInterrupt
        if proc.returncode:
            raise RuntimeError(f"{name} failed (exit {proc.returncode})")
        del self.children[name]

    def service(self, name, cmd, cwd, port, path, headers=None, *, reuse=True):
        url = f"http://127.0.0.1:{port}{path}"
        with httpx.Client(trust_env=False, timeout=5, headers=headers) as client:

            def ready():
                return healthy(name, client.get(url))

            try:
                if ready():
                    if not reuse:
                        raise RuntimeError("Stop the existing API before starting a tunnel to ensure password mode.")
                    print(f"Reusing healthy {name} on port {port}", flush=True)
                    return
            except httpx.ConnectError:
                pass
            else:
                raise RuntimeError(f"Port {port} is occupied and failed the {name} health check")
            self.start(name, cmd, cwd)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                self.check()
                with suppress(httpx.TransportError):
                    if ready():
                        return
                self.stop.wait(0.4)
            raise RuntimeError(f"{name} did not become healthy at {url}")

    def close(self):
        for proc in reversed(self.children.values()):
            with suppress(OSError):
                if WINDOWS and proc.poll() is None:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                elif not WINDOWS:
                    os.killpg(proc.pid, signal.SIGTERM)
        deadline = time.monotonic() + 6
        for proc in self.children.values():
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=max(0, deadline - time.monotonic()))
        if self.job:
            self.job.Close()
        for proc in self.children.values():
            if not WINDOWS:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=8100)
    parser.add_argument("--web-port", type=int, default=3100)
    parser.add_argument("--database")
    for flag in ("tunnel", "bridge", "fake-hermes"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    values = {}
    if os.getenv("DEMARLY_NO_ENV_FILE", "").lower() not in ("1", "true", "yes"):
        for path in (REPO_ROOT / ".env", API_DIR / ".env"):
            values.update({k: v for k, v in dotenv_values(path).items() if v})
    env = environment(values | dict(os.environ), args.database, args.api_port, args.web_port)
    stack = Stack(env)
    for sig in (signal.SIGINT, signal.SIGTERM, *((signal.SIGBREAK,) if WINDOWS else ())):
        signal.signal(sig, lambda *_: stack.stop.set())
    api = f"http://localhost:{args.api_port}"
    try:
        if args.tunnel:
            if env.get("AUTH_MODE") != "password":
                raise RuntimeError("--tunnel requires AUTH_MODE=password. Never expose local owner access.")
            binary = shutil.which("cloudflared")
            fallback = Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe")
            if not binary and WINDOWS and fallback.is_file():
                binary = str(fallback)
            if not binary:
                raise RuntimeError("Install cloudflared to use --tunnel")
            if not stack.token:
                raise RuntimeError("Set CLOUDFLARE_TUNNEL_TOKEN in the environment or repo-root .env")
        stack.run("db", ["docker", "compose", "up", "-d", "--wait", "--wait-timeout", "120", "db"], REPO_ROOT)
        python = [sys.executable, "-m"]
        stack.run("migrate", [*python, "demarly.scripts.migrate", "--create"], API_DIR)
        stack.service(
            "api",
            [*python, "demarly.scripts.serve", "--port", str(args.api_port)],
            API_DIR,
            args.api_port,
            "/api/health",
            reuse=not args.tunnel,
        )
        stack.service("web", [NPM, "run", "dev"], REPO_ROOT / "web", args.web_port, "/desk")
        if args.bridge:
            if enrollment_file(sys.platform, Path.home(), env).is_file():
                stack.start("bridge", [NPM, "start", "--", "start"], REPO_ROOT / "bridge")
            else:
                print(f"Bridge skipped. From bridge/, run {NPM} start -- enroll --api {api} --code YOUR_ONE_TIME_CODE")
        if args.fake_hermes:
            key = env.setdefault("FAKE_HERMES_KEY", "devkey")
            stack.service(
                "hermes",
                ["uv", "run", "python", "-m", "fake_agents.hermes_server"],
                REPO_ROOT / "tools/fake_agents",
                8642,
                "/health",
                {"Authorization": f"Bearer {key}"},
            )
        if args.tunnel:
            stack.start("tunnel", [binary, "tunnel", "run"], REPO_ROOT)
        print(f"Web http://localhost:{args.web_port}\nAPI {api}/api/health", flush=True)
        if args.fake_hermes:
            print("Hermes http://localhost:8642", flush=True)
        while True:
            stack.check()
            stack.stop.wait(0.3)
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, httpx.HTTPError) as exc:
        print(f"Startup/runtime error: {exc}", file=sys.stderr)
        return 1
    finally:
        stack.close()


if __name__ == "__main__":
    sys.exit(main())
