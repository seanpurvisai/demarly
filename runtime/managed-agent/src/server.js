// Private local transport: one JSON request line per connection over a Unix socket (a named pipe
// on Windows for development). Nothing listens on TCP, so the VM publishes no agent port.

import { promises as fs } from "node:fs";
import net from "node:net";
import { MAX_REQUEST_BYTES, RuntimeError, fail, ok, validateRequest } from "./protocol.js";

export async function listen(service, socketPath, { mode = 0o660 } = {}) {
  const isPipe = socketPath.startsWith("\\\\.\\pipe\\");
  if (!isPipe) await fs.rm(socketPath, { force: true });

  const server = net.createServer((socket) => {
    socket.setTimeout(30_000, () => socket.destroy());
    let buffer = "";
    let handled = false;
    const reply = (body) => {
      if (handled) return;
      handled = true;
      socket.end(JSON.stringify(body) + "\n");
    };
    socket.setEncoding("utf8");
    socket.on("data", async (chunk) => {
      if (handled) return;
      buffer += chunk;
      if (Buffer.byteLength(buffer, "utf8") > MAX_REQUEST_BYTES) {
        reply(fail(new RuntimeError("request_too_large", "request is too large")));
        return;
      }
      const newline = buffer.indexOf("\n");
      if (newline < 0) return;
      const line = buffer.slice(0, newline);
      handled = true;
      let body;
      try {
        const { op, payload } = validateRequest(JSON.parse(line));
        body = ok(await service.handle(op, payload));
      } catch (error) {
        body = fail(error instanceof SyntaxError ? new RuntimeError("invalid_json", "request is not JSON") : error);
      }
      socket.end(JSON.stringify(body) + "\n");
    });
    socket.on("error", () => {});
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(socketPath, () => {
      server.off("error", reject);
      resolve();
    });
  });
  if (!isPipe) await fs.chmod(socketPath, mode);
  return server;
}

export function request(socketPath, body, { timeoutMs = 25_000 } = {}) {
  return new Promise((resolve, reject) => {
    const socket = net.createConnection(socketPath);
    let data = "";
    const timer = setTimeout(() => {
      socket.destroy();
      reject(new RuntimeError("runtime_timeout", "runtime did not answer in time", { retryable: true }));
    }, timeoutMs);
    socket.setEncoding("utf8");
    socket.on("connect", () => socket.write(JSON.stringify(body) + "\n"));
    socket.on("data", (chunk) => {
      data += chunk;
    });
    socket.on("end", () => {
      clearTimeout(timer);
      try {
        resolve(JSON.parse(data));
      } catch {
        reject(new RuntimeError("protocol_error", "runtime reply was not JSON", { retryable: true }));
      }
    });
    socket.on("error", () => {
      clearTimeout(timer);
      reject(new RuntimeError("runtime_unreachable", "runtime socket is not reachable", { retryable: true }));
    });
  });
}
