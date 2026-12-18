// Run engines. An engine turns one accepted run into ordered events through `emit(kind, text)`
// and must stop promptly when `signal` aborts. The service owns durability and sequencing.
//
// * "simulated" (default): credential-free, deterministic, visibly fake. Its text matches the
//   Demarly fake provider exactly so a fake run and a VM run produce the same event contract.
// * "pi": the Pi agent loop against OpenRouter (src/pi-engine.js). Its packages load lazily in
//   `open()`, so the simulator keeps working in a release without node_modules.

import { createHash } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { piEngine } from "./pi-engine.js";
import { RuntimeError } from "./protocol.js";

export function simulatedReply(modelId, input) {
  const digest = createHash("sha256").update(`${modelId}\n${input}`, "utf8").digest("hex").slice(0, 8);
  const words = input.split(/\s+/u).filter(Boolean);
  const preview = Array.from(words.join(" ")).slice(0, 160).join("");
  const n = words.length;
  return [
    `[simulated ${modelId}] No model was called; this is the local fake runtime. `,
    `I received ${n} word${n !== 1 ? "s" : ""}: "${preview}". `,
    `Reply fingerprint ${digest}.`,
  ];
}

export function simulatedEngine({ stepMs = 200 } = {}) {
  return {
    name: "simulated",
    available: () => ({ ok: true }),
    async run({ run, signal, emit }) {
      const chunks = simulatedReply(run.model_id, run.input);
      const fail = run.input.includes("[fake:fail]");
      const script = fail
        ? [["assistant", chunks[0]], ["failed", "simulated failure requested by input"]]
        : [...chunks.map((c) => ["assistant", c]), ["result", chunks.join("")]];
      for (const [kind, text] of script) {
        await sleep(stepMs, undefined, { signal });
        await emit(kind, text);
      }
    },
  };
}

export { piEngine };

export function createEngine(name, options = {}) {
  if (!name || name === "simulated") return simulatedEngine(options);
  if (name === "pi") return piEngine(options);
  throw new RuntimeError("engine_unavailable", `unknown engine ${name}`);
}
