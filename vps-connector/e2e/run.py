"""Full VPS integration round trip against an isolated local database and an Ubuntu harness."""
import asyncio
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from demarly.password_hash import hash_password
from demarly.scripts.migrate import drop_database, ensure_database, migrate

CONNECTOR = Path(__file__).resolve().parents[1]
ROOT = CONNECTOR.parent
PG_PORT = int(os.environ.get("VPS_E2E_DATABASE_PORT", "5433"))
DB_NAME = os.environ.get("VPS_E2E_DATABASE_NAME", "demarly_vps")
DSN = f"postgresql://demarly:demarly@localhost:{PG_PORT}/{DB_NAME}"
API_PORT = int(os.environ.get("VPS_E2E_API_PORT", "8230"))
DOCKER_API = f"https://host.docker.internal:{API_PORT}"
RELEASE_DIR = Path(os.environ.get("VPS_E2E_RELEASE_DIR", CONNECTOR / "dist")).resolve()
STATE = "/home/demarly/.config/demarly-vps"
RUN = uuid4().hex[:10]
OWNER_PASSWORD = secrets.token_urlsafe(32)
OWNER_HASH = hash_password(OWNER_PASSWORD)
TEST_KEY = Fernet.generate_key().decode("ascii")
CONTAINER = f"demarly-vps-e2e-{RUN}"
IMAGE = f"demarly-vps-e2e:{RUN}"
WORK = CONNECTOR / ".e2e" / RUN


def docker(*args, body=None, check=True):
    result = subprocess.run(
        ["docker", *args], input=body.encode() if body is not None else None,
        capture_output=True, check=check, timeout=240,
    )
    result.stdout = result.stdout.decode(errors="replace")
    result.stderr = result.stderr.decode(errors="replace")
    return result


def inside(*args, body=None, check=True):
    return docker("exec", "-i", CONTAINER, *args, body=body, check=check)


def api_address():
    # Docker Desktop already forwards host.docker.internal to the host. Native Linux
    # needs the bridge gateway. Bind only to that interface, never to every interface.
    if sys.platform == "linux":
        network = json.loads(docker("network", "inspect", "bridge").stdout)[0]
        for config in network["IPAM"]["Config"] or []:
            address = config.get("Gateway")
            if address and ipaddress.ip_address(address).version == 4:
                # Docker Desktop on Linux can put the bridge in its own VM.
                with socket.socket() as probe:
                    try:
                        probe.bind((address, 0))
                    except OSError:
                        continue
                return address
    return "127.0.0.1"


def tls(address):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Demarly local VPS E2E")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectAlternativeName([
            x509.IPAddress(ipaddress.ip_address(address)), x509.DNSName("host.docker.internal"),
        ]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (WORK / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    # Only this public certificate is mounted into the unprivileged test container.
    (WORK / "cert.pem").chmod(0o644)
    (WORK / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    (WORK / "key.pem").chmod(0o600)


def wait_for(reason, fn, *, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = fn()
            if value:
                return value
        except (httpx.TransportError, subprocess.CalledProcessError):
            pass
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for {reason}")


@contextmanager
def api(http, index):
    # Keep the same generated credentials across restarts and leave operator settings out.
    env = {
        **{k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR") if k in os.environ},
        "DEMARLY_NO_ENV_FILE": "1", "DATABASE_URL": DSN,
        "DATA_DIR": str(WORK / "data"), "AUTH_MODE": "password", "AUTO_MIGRATE": "false",
        "OWNER_PASSWORD_HASH": OWNER_HASH, "SECRETS_KEY": TEST_KEY,
        "STORAGE_BACKEND": "disk", "PUBLIC_API_URL": DOCKER_API, "PUBLIC_WEB_URL": DOCKER_API,
        "JOBS_WORKER": "true", "JOBS_POLL_INTERVAL": "0.08",
    }
    path = WORK / f"api-{index}.log"
    with path.open("wb") as log:
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "demarly.main:create_app", "--factory", "--host", http.base_url.host,
                "--no-access-log", "--no-proxy-headers", "--timeout-graceful-shutdown", "5",
                "--port", str(API_PORT), "--ssl-keyfile", str(WORK / "key.pem"),
                "--ssl-certfile", str(WORK / "cert.pem"),
            ],
            cwd=ROOT / "api", env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            def healthy():
                if proc.poll() is not None:
                    raise RuntimeError(f"Test API exited during startup (exit {proc.returncode}).")
                return http.get("/api/health").is_success

            wait_for("the local API", healthy)
            request(http, "POST", "/api/auth/login", json={"password": OWNER_PASSWORD})
            yield
        except BaseException:
            print(path.read_text(errors="replace")[-7000:], file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise


def request(http, method, path, **kwargs):
    response = http.request(method, path, **kwargs)
    if not response.is_success:
        raise AssertionError(f"{method} {path}: HTTP {response.status_code} {response.text[:300]}")
    return response.json() if response.content else None


def delegate(http, marker):
    thread = request(http, "POST", "/api/desk/threads", json={"title": "VPS integration"})
    path = f"/api/desk/threads/{thread['id']}/messages"
    request(http, "POST", path, json={"text": f"@Hermes Review the brief {marker}"})

    def get_card():
        messages = request(http, "GET", path)
        return next((message["data"]["handoff"]["public_id"] for message in messages if message["kind"] == "handoff"),
                    None)

    return "/api/handoffs/" + wait_for("Desk handoff", get_card)


def in_state(http, handoff, state, *, question=None):
    def read():
        row = request(http, "GET", handoff)
        if row["state"] == state and (not question or question in row["question"]["text"]):
            return row
        if row["state"] in {"done", "failed", "cancelled", "expired"}:
            raise AssertionError(f"Expected {state}, got {row['state']}: {row.get('error')}")
        return None

    return wait_for(f"{handoff} to reach {state}", read)


async def row_for_handoff(handoff):
    connection = await asyncpg.connect(DSN)
    try:
        return await connection.fetchrow(
            """
            SELECT h.remote_id, d.connection_id, r.instance_id, r.last_seq
            FROM handoffs h JOIN vps_runs r ON r.tenant_id = h.tenant_id AND r.handoff_id = h.id
            JOIN vps_devices d ON d.tenant_id = r.tenant_id AND d.link_id = r.link_id WHERE h.public_id = $1
            """, handoff.rsplit("/", 1)[1],
        )
    finally:
        await connection.close()


def remote_status(remote):
    return json.loads(inside("python", "/opt/harness/fixture.py", f"/v1/runs/{remote}").stdout)["status"]


def local_pid(name):
    result = inside("cat", f"{STATE}/{name}.pid", check=False)
    return result.stdout.split()[0] if result.returncode == 0 else None


def connector_online(artifact):
    result = inside(artifact, "status", check=False)
    return result.returncode == 0 and "Service mode: detached. Daemon: running." in result.stdout


def exercise(http, artifact):
    before_cron = "# unrelated schedule\n11 2 * * * /usr/bin/true\n"
    inside("crontab", "-", body=before_cron)
    assert int(inside("id", "-u").stdout) != 0
    assert inside("systemctl", "--user", "show-environment", check=False).returncode != 0
    setup = (artifact, "setup", "--origin", DOCKER_API, "--harness", "auto", "--code-stdin", "--reload")
    with api(http, 1):
        checksums = {
            name: digest for digest, name in
            (line.split() for line in (RELEASE_DIR / "SHA256SUMS").read_text().splitlines())
        }
        release = {
            "version": "v0.1.0", "amd64_sha256": checksums["demarly-vps-linux-amd64"],
            "arm64_sha256": checksums["demarly-vps-linux-arm64"],
        }
        ticket = request(http, "POST", "/api/connect-attempts", json={"product": "hermes", "release": release})
        assert DOCKER_API in ticket["setup_message"]
        code = re.search(r"dvp_[A-Za-z0-9_-]+", ticket["setup_message"])[0]
        result = inside(*setup, body=code + "\n", check=False)
        assert result.returncode == 0, result.stderr
        assert "hermes agt_" in result.stdout and "connected" in result.stdout
        assert "send /reload-mcp in a Hermes chat" in result.stderr and "sudo" not in result.stderr
        assert connector_online(artifact)
        yaml = inside("cat", "/home/demarly/.hermes/config.yaml").stdout
        assert "mcp-stdio" in yaml and "dml_" not in yaml and "dvs_" not in yaml
        modes = inside("stat", "-c", "%a", f"{STATE}/pairing.json", f"{STATE}/daemon.log").stdout.split()
        assert modes == ["600", "600"]
        original_pid = local_pid("daemon")
        cron = inside("crontab", "-l").stdout
        assert cron.startswith(before_cron) and cron.count("service-start") == 2, (cron, result.stderr)
        assert "@reboot " in cron and "*/5 * * * * " in cron
        assert inside(*setup, body="\n").returncode == 0
        assert inside("crontab", "-l").stdout == cron
        assert local_pid("daemon") == original_pid
        assert inside("test", "!", "-f", "/tmp/hermes-restarts").returncode == 0
        attempt_path = f"/api/connect-attempts/{ticket['id']}"
        wake = wait_for("Hermes delivery proof", lambda: (
            (status := request(http, "GET", attempt_path))["phase"] == "connected" and status
        ))
        assert wake["delivery_mode"] == "wakes_on_handoff" and code not in wake["setup_message"]
        inside("kill", "-KILL", original_pid)
        wait_for("supervisor to replace the daemon", lambda: local_pid("daemon") not in (None, original_pid))
        wait_for("restarted daemon's socket", lambda: connector_online(artifact))
        original_supervisor = local_pid("supervisor")
        cron_command = next(line.removeprefix("@reboot ") for line in cron.splitlines() if line.startswith("@reboot "))
        inside("kill", "-KILL", original_supervisor)
        inside("sh", "-c", cron_command)
        wait_for("cron to replace the supervisor", lambda: local_pid("supervisor") not in (None, original_supervisor))
        active_supervisor = local_pid("supervisor")
        inside(f"{STATE}/demarly-vps", "supervise", "--state-dir", STATE)
        assert local_pid("supervisor") == active_supervisor
        wait_for("cron-started daemon's socket", lambda: connector_online(artifact))
        handoff = delegate(http, "[ask] [approve]")
        in_state(http, handoff, "needs_input", question="What detail")
        before = asyncio.run(row_for_handoff(handoff))
        assert before["remote_id"].startswith("run_")
        print("Rootless setup, reachable Runs API, worker restart, cron recovery and single supervisor", flush=True)

    with api(http, 2):
        def renewed():
            latest = asyncio.run(row_for_handoff(handoff))
            return latest if latest["connection_id"] and latest["connection_id"] != before["connection_id"] else None

        after = wait_for("reconnected socket", renewed)
        assert after["instance_id"] == before["instance_id"] and after["remote_id"] == before["remote_id"]
        active_daemon = local_pid("daemon")
        inside("kill", "-KILL", active_daemon)

        def adopted():
            latest = asyncio.run(row_for_handoff(handoff))
            return latest if latest["instance_id"] != before["instance_id"] else None

        recovered = wait_for("replacement daemon to take over the run", adopted)
        assert recovered["remote_id"] == before["remote_id"] and recovered["last_seq"] >= before["last_seq"]
        request(http, "POST", f"{handoff}/answer", json={"text": "Include blue"})
        in_state(http, handoff, "needs_input", question="Hermes approval")
        request(http, "POST", f"{handoff}/answer", json={"text": "yes"})
        done = in_state(http, handoff, "done")
        assert "Include blue" in done["result"]["summary"] and done["usage"]["input_tokens"] > 0
        events = request(http, "GET", f"{handoff}/events")
        kinds = [event["kind"] for event in events]
        assert {"tool_call", "tool_result", "assistant", "usage"} <= set(kinds)
        assert kinds.count("question") == 2 and kinds.count("tool_call") == 1
        assert inside("cat", "/tmp/admissions").stdout.splitlines() == ["202", "202"]
        print("API and daemon restarts, same admission, exact controls, streamed progress and result", flush=True)

        inside("touch", "/tmp/hold-admission")
        uncertain = delegate(http, "admission outcome test")
        wait_for("Hermes to accept the handoff without responding", lambda: (
            len(inside("cat", "/tmp/admissions").stdout.splitlines()) == 3
        ))
        inside("kill", "-KILL", local_pid("daemon"))
        inside("rm", "/tmp/hold-admission")
        failure = in_state(http, uncertain, "failed")
        assert "admission outcome is unknown" in failure["error"]
        assert inside("cat", "/tmp/admissions").stdout.splitlines() == ["202", "202", "202"]
        print("Lost admission response was reported to Demarly without resubmission", flush=True)

        repair = request(http, "POST", f"/api/vps/links/{ticket['link_id']}/repair", json=release)
        code = re.search(r"dvp_[A-Za-z0-9_-]+", repair["setup_message"])[0]
        inside("touch", "/tmp/runs-unavailable")
        result = inside(*setup, body=code + "\n", check=False)
        assert result.returncode == 0, result.stderr
        agent = wake["agent_public_id"]
        assert f"hermes {agent} paired." in result.stdout and "Runs API is unavailable" in result.stdout
        assert "Ask the VPS host operator to restart the system Hermes gateway service" in result.stderr
        assert "/reload-mcp" not in result.stderr and "sudo" not in result.stderr
        assert inside("cat", "/tmp/hermes-restarts").stdout.splitlines() == ["denied"]
        pending = inside(artifact, "status", check=False)
        assert pending.returncode != 0 and "Daemon: running" in pending.stdout and "connected" not in pending.stdout
        assert inside("crontab", "-l").stdout == cron
        inside("rm", "/tmp/runs-unavailable")
        wait_for("re-paired daemon to connect when Hermes Runs becomes available", lambda: connector_online(artifact))
        print("Re-pair retained the agent and service mode, and the daemon waited for the Runs API", flush=True)

        stopped = delegate(http, "[slow]")
        in_state(http, stopped, "working")
        remote = asyncio.run(row_for_handoff(stopped))["remote_id"]
        request(http, "POST", f"{stopped}/cancel")
        in_state(http, stopped, "cancelled")
        assert remote_status(remote) == "cancelled"

        revoked = delegate(http, "[slow]")
        in_state(http, revoked, "working")
        remote = asyncio.run(row_for_handoff(revoked))["remote_id"]
        request(http, "DELETE", f"/api/vps/links/{ticket['link_id']}")
        wait_for("revocation stop", lambda: remote_status(remote) == "cancelled")
        wait_for(
            "revoked daemon exit", lambda: inside("test", "-f", f"{STATE}/service.fenced", check=False).returncode == 0
        )
        inside("sh", "-c", cron_command)
        assert local_pid("daemon") is None
        in_state(http, revoked, "expired")
        assert inside(artifact, "status", check=False).returncode == 78
        inside(artifact, "uninstall")
        assert inside("test", "!", "-f", f"{STATE}/admissions.json").returncode == 0
        assert inside("crontab", "-l").stdout == before_cron
        yaml = inside("cat", "/home/demarly/.hermes/config.yaml").stdout
        assert "another" in yaml and "demarly:" not in yaml
        assert "UNRELATED=preserved" in inside("cat", "/home/demarly/.hermes/.env").stdout
        print("Exact-run stop, revoke fencing, forced local stop and owned-entry uninstall", flush=True)


def main():
    if WORK.resolve().parent != (CONNECTOR / ".e2e").resolve() or (CONNECTOR / ".e2e").resolve().parent != CONNECTOR:
        raise RuntimeError("The integration test requires its scratch directory inside vps-connector")
    address = api_address()
    host_args = [] if address == "127.0.0.1" else ["--add-host", f"host.docker.internal:{address}"]
    # Match the API's port reuse on immediate reruns while rejecting an active listener.
    with socket.create_server((address, API_PORT)):
        pass
    if not asyncio.run(ensure_database(DSN)):
        raise RuntimeError(f"{DB_NAME} already exists. Select a fresh test database name.")
    # A Docker cleanup timeout must not prevent removal of the test credentials or database.
    with ExitStack() as cleanup:
        cleanup.callback(lambda: asyncio.run(drop_database(DSN)))
        asyncio.run(migrate(DSN, directory=ROOT / "db" / "migrations"))
        WORK.mkdir(mode=0o700, parents=True)
        cleanup.callback(shutil.rmtree, WORK)
        tls(address)
        cleanup.callback(docker, "image", "rm", IMAGE, check=False)
        print(docker("build", "-t", IMAGE, str(CONNECTOR / "e2e")).stdout.strip(), flush=True)
        cleanup.callback(docker, "rm", "-f", CONTAINER, check=False)
        docker(
            "run", "-d", "--init", "--name", CONTAINER, "--network", "bridge",
            *host_args,
            "--mount", f"type=bind,source={ROOT / 'tools' / 'fake_agents'},target=/fake,readonly",
            "--mount", f"type=bind,source={RELEASE_DIR},target=/release,readonly",
            "--mount", f"type=bind,source={WORK / 'cert.pem'},target=/cert.pem,readonly",
            "-e", "SSL_CERT_FILE=/cert.pem", IMAGE,
        )
        ports = json.loads(docker("inspect", "--format", "{{json .HostConfig.PortBindings}}", CONTAINER).stdout)
        assert not ports
        docker("exec", "-d", CONTAINER, "python", "/opt/harness/fixture.py", "serve")
        wait_for("loopback Hermes", lambda: inside("python", "/opt/harness/fixture.py", "/health").stdout)
        machine = inside("uname", "-m").stdout.strip()
        architecture = {"x86_64": "amd64", "aarch64": "arm64"}[machine]
        with httpx.Client(
            base_url=f"https://{address}:{API_PORT}", verify=ssl.create_default_context(cafile=str(WORK / "cert.pem")),
            headers={"Origin": DOCKER_API}, trust_env=False, timeout=5,
            # An idle TLS connection in this client would delay the API's planned shutdown.
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as http:
            exercise(http, f"/release/demarly-vps-linux-{architecture}")
    print(f"Cleaned up the Ubuntu test container, its image and {DB_NAME}", flush=True)


if __name__ == "__main__":
    main()
