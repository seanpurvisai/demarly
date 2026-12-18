import { record } from "./protocol.ts";
import type { HarnessKind } from "./protocol.ts";

export type Emit = (event: string, data?: Record<string, unknown>) => void;
export interface Turn {
  output: string;
  session_id?: string;
  usage?: Record<string, number>;
  cost_usd?: number;
  failed: boolean;
  finished: boolean;
}

function string(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function numbers(value: unknown, mapping: Record<string, string>): Record<string, number> {
  const source = record(value);
  const result: Record<string, number> = {};
  for (const [from, to] of Object.entries(mapping)) {
    const number = source[from];
    if (typeof number === "number" && Number.isSafeInteger(number) && number >= 0) result[to] = number;
  }
  return result;
}

export class StreamParser {
  readonly turn: Turn = { output: "", failed: false, finished: false };

  constructor(privateKind: HarnessKind, emit: Emit, secret: string) {
    this.kind = privateKind;
    this.emit = emit;
    this.secret = secret;
  }

  private readonly kind: HarnessKind;
  private readonly emit: Emit;
  private readonly secret: string;

  parse(line: string): void {
    let value: Record<string, unknown>;
    try {
      value = record(JSON.parse(line));
    } catch {
      return;
    }
    if (this.kind === "claude") this.claude(value);
    else this.codex(value);
  }

  private clean(value: unknown, limit = 20_000): string {
    return string(value).replaceAll(this.secret, "[redacted]").replaceAll("\0", "").slice(0, limit);
  }

  private message(text: string): void {
    if (!text) return;
    this.turn.output = text;
    if (!text.trimStart().startsWith("DEMARLY_CLARIFY:")) this.emit("message.delta", { delta: text });
  }

  private claude(value: Record<string, unknown>): void {
    if (typeof value.session_id === "string") this.turn.session_id = this.clean(value.session_id, 128);
    const content = record(value.message).content;
    if ((value.type === "assistant" || value.type === "user") && Array.isArray(content)) {
      const text = [];
      for (const item of content.map(record)) {
        if (value.type === "assistant" && item.type === "text") text.push(this.clean(item.text));
        if (item.type === "tool_use") this.emit("tool.started", {
          tool_call_id: this.clean(item.id, 200), tool_name: this.clean(item.name, 200),
        });
        if (item.type === "tool_result") this.emit(item.is_error === true ? "tool.failed" : "tool.completed", {
          tool_call_id: this.clean(item.tool_use_id, 200),
        });
      }
      this.message(text.join("\n").slice(0, 20_000));
    }
    if (value.type === "result") {
      this.turn.output = this.clean(value.result) || this.turn.output;
      this.turn.failed = value.is_error === true || value.subtype !== "success";
      this.turn.finished = true;
      this.turn.usage = numbers(value.usage, {
        input_tokens: "input_tokens", output_tokens: "output_tokens", cache_read_input_tokens: "cached_tokens",
      });
      if (typeof value.total_cost_usd === "number" && Number.isFinite(value.total_cost_usd)) {
        this.turn.cost_usd = value.total_cost_usd;
      }
    }
  }

  private codex(value: Record<string, unknown>): void {
    if (value.type === "thread.started") this.turn.session_id = this.clean(value.thread_id, 128);
    const item = record(value.item);
    if (value.type === "item.completed" && item.type === "agent_message") this.message(this.clean(item.text));
    if (typeof item.type === "string" && ["mcp_tool_call", "command_execution", "file_change", "web_search",
      "collab_agent_tool_call"].includes(item.type)) {
      const tool_call_id = this.clean(item.id, 200);
      if (value.type === "item.started") this.emit("tool.started", {
        tool_call_id, tool_name: this.clean(item.tool || item.type, 200),
      });
      if (value.type === "item.completed") this.emit(item.status === "failed" ? "tool.failed" : "tool.completed", {
        tool_call_id,
      });
    }
    if (value.type === "turn.completed" || value.type === "turn.failed") {
      this.turn.failed = value.type === "turn.failed";
      this.turn.finished = true;
      this.turn.usage = numbers(value.usage, {
        input_tokens: "input_tokens", output_tokens: "output_tokens", cached_input_tokens: "cached_tokens",
      });
    }
  }
}
