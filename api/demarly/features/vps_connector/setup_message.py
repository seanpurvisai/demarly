from urllib.parse import urlsplit

from demarly.config import REPO_ROOT, get_settings
from demarly.errors import BadRequest

from .schemas import Release

_TEMPLATE = REPO_ROOT / "skills" / "demarly" / "VPS-SETUP-MESSAGE.md"


def prepare(release: Release | None) -> str | None:
    if release is None:
        return None
    origin = get_settings().public_api_url.rstrip("/")
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.path or url.query or url.fragment:
        raise BadRequest("A public HTTPS origin is required to generate the VPS setup message.")
    message = "\n".join(
        line.removeprefix(">").lstrip()
        for line in _TEMPLATE.read_text(encoding="utf-8").splitlines()
        if line.startswith(">")
    )
    return (
        message.replace("<ORIGIN>", origin)
        .replace("<VERSION>", release.version)
        .replace("<DIGEST>", f"amd64 {release.amd64_sha256.lower()} or arm64 {release.arm64_sha256.lower()}")
    )


def include(ticket: dict, template: str | None) -> dict:
    if template is None:
        return ticket
    return {**ticket, "setup_message": template.replace("<CODE>", ticket["code"])}


def attempt_message(ticket: dict, harness: str, template: str | None) -> str:
    if template:
        return include(ticket, template)["setup_message"].replace("--harness auto", f"--harness {harness}")
    origin = get_settings().public_api_url.rstrip("/")
    parsed = urlsplit(origin)
    dev_flag = (
        " --dev-http"
        if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1", "host.docker.internal")
        else ""
    )
    return (
        f"Connect this VPS agent to Demarly at {origin}. Use an installed, verified Demarly VPS connector. "
        f"Run demarly-vps setup --origin {origin} --harness {harness} --code-stdin --reload{dev_flag}. "
        f"Pass the one-time code {ticket['code']} privately through stdin. "
        "Keep the code out of logs, shell history, arguments and your reply. "
        "For the mailbox harness, pass its authorized loopback receiver with --wake-url and apply the documented "
        "MCP configuration to the active harness. Ask before a reload that interrupts work."
    )
