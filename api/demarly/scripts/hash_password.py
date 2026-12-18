"""Generate OWNER_PASSWORD_HASH without putting the password on the command line."""

from getpass import getpass

from demarly.password_hash import MIN_PASSWORD_LENGTH, hash_password


def main() -> None:
    password = getpass(f"Owner password (at least {MIN_PASSWORD_LENGTH} characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("The passwords did not match.")
    try:
        print(hash_password(password))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
