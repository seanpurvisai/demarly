"""Local-only fake agent chat used by Demarly's browser doorbell tests."""

import argparse
import secrets
import socket
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOGIN = '<form action="/login" method="post"><button id="sign-in">Sign in</button></form>'
CHAT = """
<main id="signed-in">
  <h1>Fake agent chat</h1>
  <form id="chat-form">
    <textarea id="chat-input" aria-label="Message"></textarea>
    <button id="send" type="submit">Send</button>
  </form>
</main>
<script>
  document.querySelector("#chat-form").addEventListener("submit", async event => {
    event.preventDefault();
    const input = document.querySelector("#chat-input");
    const response = await fetch("/send", { method: "POST", body: input.value });
    if (response.ok) input.value = "";
  });
</script>
"""


class ChatServer(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, port: int = 8242) -> None:
        super().__init__(("127.0.0.1", port), ChatHandler)
        self.session = secrets.token_hex(16)
        self.mode = "normal"
        self.messages: list[str] = []
        self.chat_visits = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/chat"


class ChatHandler(BaseHTTPRequestHandler):
    server: ChatServer

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _signed_in(self) -> bool:
        cookies = SimpleCookie(self.headers.get("Cookie"))
        value = cookies.get("fake_session")
        return bool(value and value.value == self.server.session)

    def _reply(self, status: int, body: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(
            f'<!DOCTYPE html><meta charset="utf-8"><title>Fake chat</title>{body}'.encode()
        )

    def do_GET(self) -> None:
        if self.path != "/chat":
            self.send_error(404)
            return
        self.server.chat_visits += 1
        if self.server.mode == "blocked":
            self._reply(429, "<h1>Too many requests</h1>")
        elif self.server.mode == "challenge":
            self._reply(200, '<h1 id="challenge">Verify that you are human</h1>')
        elif self.server.mode == "two_factor":
            self._reply(200, '<input id="two-factor" autocomplete="one-time-code">')
        elif not self._signed_in():
            self._reply(200, LOGIN)
        elif self.server.mode == "ui_changed":
            self._reply(200, '<main id="signed-in"><textarea id="chat-input"></textarea></main>')
        else:
            self._reply(200, CHAT)

    def do_POST(self) -> None:
        if self.path == "/login":
            self.send_response(303)
            self.send_header(
                "Set-Cookie",
                f"fake_session={self.server.session}; HttpOnly; SameSite=Strict; Path=/",
            )
            self.send_header("Location", "/chat")
            self.end_headers()
        elif self.path == "/send" and self._signed_in() and self.server.mode == "normal":
            self.server.messages.append(
                self.rfile.read(int(self.headers["Content-Length"])).decode()
            )
            self._reply(201, "Submitted")
        else:
            self.send_error(403)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8242)
    with ChatServer(parser.parse_args().port) as server:
        print(server.url, flush=True)
        server.serve_forever()
