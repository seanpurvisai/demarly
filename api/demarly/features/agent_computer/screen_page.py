"""The live page of the local fake computer, served by the screen proxy.

It speaks a tiny protocol over one WebSocket at ``./ws`` (relative to the capability path):
server frames ``{"type": "frame", "svg": str, "interactive": bool}`` and ``{"type": "revoked"}``;
client input ``{"type": "key", "key": str}`` and ``{"type": "click", "x": int, "y": int}``. The
server ignores input on view-only sessions, whatever the page sends.

Like Rakazo's proxied noVNC pages, it posts its connection state to the embedding app as
``{"demarlyScreen": "loading" | "connecting" | "connected" | "failed" | "disconnected"}`` so the
app can show Retry instead of a blank frame.
"""

from __future__ import annotations

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Computer</title>
<style nonce="{nonce}">
  html, body {{ margin: 0; height: 100%; background: #1a1a17; overflow: hidden; }}
  #screen {{ width: 100%; height: 100%; object-fit: contain; display: block; outline: none; }}
  body.interactive #screen {{ cursor: crosshair; }}
  #note {{ position: fixed; left: 8px; top: 8px; font: 12px/1.4 monospace; color: #f2efe4; }}
</style>
</head>
<body>
<img id="screen" alt="Live screen of the agent's computer" tabindex="0">
<div id="note" role="status">Connecting</div>
<script nonce="{nonce}">
(function () {{
  var W = {width}, H = {height};
  var img = document.getElementById("screen");
  var note = document.getElementById("note");
  var interactive = false, socket = null;
  function report(state) {{ try {{ parent.postMessage({{ demarlyScreen: state }}, "*"); }} catch (e) {{}} }}
  report("loading");
  var url = new URL("ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  report("connecting");
  socket = new WebSocket(url.toString());
  socket.onopen = function () {{ report("connected"); }};
  socket.onerror = function () {{ report("failed"); }};
  socket.onclose = function () {{ note.textContent = "Disconnected"; report("disconnected"); }};
  socket.onmessage = function (event) {{
    var msg; try {{ msg = JSON.parse(event.data); }} catch (e) {{ return; }}
    if (msg.type === "frame") {{
      interactive = !!msg.interactive;
      document.body.classList.toggle("interactive", interactive);
      note.textContent = interactive ? "You are in control: click the screen, then type" : "View only";
      img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(msg.svg);
    }} else if (msg.type === "revoked") {{
      note.textContent = "This view ended"; report("disconnected");
    }}
  }};
  function send(msg) {{ if (interactive && socket && socket.readyState === 1) socket.send(JSON.stringify(msg)); }}
  img.addEventListener("click", function (event) {{
    img.focus();
    var r = img.getBoundingClientRect(), scale = Math.min(r.width / W, r.height / H);
    var ox = (r.width - W * scale) / 2, oy = (r.height - H * scale) / 2;
    var x = Math.round((event.clientX - r.left - ox) / scale), y = Math.round((event.clientY - r.top - oy) / scale);
    if (x >= 0 && y >= 0 && x <= W && y <= H) send({{ type: "click", x: x, y: y }});
  }});
  img.addEventListener("keydown", function (event) {{
    if (!interactive || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key.length === 1 || event.key === "Enter" || event.key === "Backspace") {{
      event.preventDefault(); send({{ type: "key", key: event.key }});
    }}
  }});
}})();
</script>
</body>
</html>
"""


def render_page(*, nonce: str, width: int, height: int) -> str:
    return PAGE.format(nonce=nonce, width=int(width), height=int(height))


# The page for an upstream noVNC screen (Boat). Demarly serves this page itself and loads only
# noVNC's RFB module from the VM through the proxy (``./core/rfb.js``), instead of the VM's
# ``vnc.html``: that UI needs localStorage, which the sandboxed (opaque-origin) frame lacks, and
# it would be a page the VM wrote. The page reports its state like the fake one does.
VNC_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Computer</title>
<style nonce="{nonce}">
  html, body {{ margin: 0; height: 100%; background: #1a1a17; overflow: hidden; }}
  #screen {{ width: 100%; height: 100%; }}
  #note {{ position: fixed; left: 8px; top: 8px; font: 12px/1.4 monospace; color: #f2efe4; pointer-events: none; }}
</style>
</head>
<body>
<div id="screen" aria-label="Live screen of the agent's computer"></div>
<div id="note" role="status">Connecting</div>
<script type="module" nonce="{nonce}">
const interactive = {interactive};
const note = document.getElementById("note");
function report(state) {{ try {{ parent.postMessage({{ demarlyScreen: state }}, "*"); }} catch (e) {{}} }}
report("loading");
try {{
  const {{ default: RFB }} = await import("./core/rfb.js");
  const url = new URL("websockify", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  report("connecting");
  const rfb = new RFB(document.getElementById("screen"), url.toString(), {{ shared: true, wsProtocols: ["binary"] }});
  rfb.viewOnly = !interactive;
  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.focusOnClick = interactive;
  rfb.addEventListener("connect", () => {{
    note.textContent = interactive ? "You are in control" : "View only";
    report("connected");
    if (interactive) rfb.focus();
  }});
  rfb.addEventListener("disconnect", (event) => {{
    note.textContent = "Disconnected";
    report(event.detail && event.detail.clean ? "disconnected" : "failed");
  }});
}} catch (e) {{
  note.textContent = "Disconnected";
  report("failed");
}}
</script>
</body>
</html>
"""


def render_vnc_page(*, nonce: str, interactive: bool) -> str:
    return VNC_PAGE.format(nonce=nonce, interactive="true" if interactive else "false")
