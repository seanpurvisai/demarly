#!/usr/bin/env node
// agentctl: the fixed command Demarly runs through Boat. It reads one versioned JSON request on
// stdin (Boat keeps stdin out of command history), forwards it to the local runtime socket and
// prints exactly one JSON response line. Exit codes: 0 ok, 1 runtime refused, 3 transport failure.

import { loadConfig } from "../src/config.js";
import { MAX_REQUEST_BYTES, RuntimeError, fail, validateRequest } from "../src/protocol.js";
import { request } from "../src/server.js";

async function readStdin(limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > limit) throw new RuntimeError("request_too_large", "request is too large");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function print(body, code) {
  process.stdout.write(JSON.stringify(body) + "\n", () => process.exit(code));
}

try {
  const text = await readStdin(MAX_REQUEST_BYTES);
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new RuntimeError("invalid_json", "request is not JSON");
  }
  const { op, payload } = validateRequest(parsed);
  const reply = await request(loadConfig().socketPath, { v: parsed.v, op, payload });
  print(reply, reply && reply.ok === true ? 0 : 1);
} catch (error) {
  const transport = error instanceof RuntimeError && ["runtime_unreachable", "runtime_timeout", "protocol_error"].includes(error.code);
  print(fail(error), transport ? 3 : 1);
}
