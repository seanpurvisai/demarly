from pathlib import Path

import httpx

from demarly.scripts.dev import enrollment_file, environment, healthy


def test_custom_environment():
    values = {"DATABASE_URL": "postgres://user@localhost/old?sslmode=disable", "NEXT_DIST_DIR": ".next-other"}
    env = environment(values, "isolated", 8180, 3180)
    assert env["DATABASE_URL"] == "postgres://user@localhost/isolated?sslmode=disable"
    assert env["NEXT_PUBLIC_API_URL"] == "http://localhost:8180/api"
    assert env["NEXT_DIST_DIR"] == ".next-other"
    assert env["PORT"] == "3180"


def test_defaults_and_override():
    assert environment({}, None, 8100, 3100)["NEXT_PUBLIC_API_URL"] == "http://localhost:8100/api"
    assert environment({"NEXT_PUBLIC_API_URL": "/api"}, None, 8100, 3100)["NEXT_PUBLIC_API_URL"] == "/api"


def test_enrollment_location():
    home = Path("user")
    assert enrollment_file("win32", home, {"LOCALAPPDATA": "local"}) == Path("local/Demarly/Bridge/enrollment.json")
    assert enrollment_file("linux", home, {}) == home / ".config/demarly-bridge/enrollment.json"


def test_service_identity():
    assert healthy("api", httpx.Response(200, json={"status": "ok", "migrations": {}}))
    assert not healthy("api", httpx.Response(200, json={"status": "ok"}))
    assert not healthy("web", httpx.Response(200, text="Welcome"))
    assert not healthy("hermes", httpx.Response(503, json={"status": "ok"}))
