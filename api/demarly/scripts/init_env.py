"""Create or complete `.env` for the Docker stack: random keys, then an owner password.

Values already set are kept, so running it again is safe. Nothing secret is printed.
"""

import re
import secrets
from getpass import getpass
from pathlib import Path

from cryptography.fernet import Fernet

from demarly.config import REPO_ROOT
from demarly.password_hash import MIN_PASSWORD_LENGTH, hash_password


def _line(key: str) -> re.Pattern[str]:
    return re.compile(rf"^{key}=(.*)$", re.MULTILINE)


def is_set(text: str, key: str) -> bool:
    return any(value.strip().strip("'\"") for value in _line(key).findall(text))


def put(text: str, key: str, value: str) -> str:
    if _line(key).search(text):
        return _line(key).sub(lambda _: f"{key}={value}", text)
    return f"{text.rstrip()}\n{key}={value}\n"


def ask_password() -> str:
    password = getpass(f"Choose an owner password (at least {MIN_PASSWORD_LENGTH} characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("The passwords did not match. Nothing was changed.")
    try:
        return hash_password(password)
    except ValueError as exc:
        raise SystemExit(f"{exc} Nothing was changed.") from None


def init_env(root: Path = REPO_ROOT) -> list[str]:
    """Fill in what is missing and return the names of the values that were added."""
    path = root / ".env"
    source = path if path.exists() else root / ".env.example"
    text = source.read_text(encoding="utf-8")
    makers = {
        # Single quotes: the hash contains `$`, which Compose would otherwise expand.
        "OWNER_PASSWORD_HASH": lambda: f"'{ask_password()}'",
        "SECRETS_KEY": lambda: Fernet.generate_key().decode(),
        "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(32),
    }
    added = [key for key in makers if not is_set(text, key)]
    for key in added:
        text = put(text, key, makers[key]())
    if added:
        path.touch(mode=0o600)
        path.write_text(text, encoding="utf-8", newline="\n")
    return added


def main() -> None:
    added = init_env()
    print(f"Added to .env: {', '.join(added)}." if added else ".env already has every required value.")


if __name__ == "__main__":
    main()
