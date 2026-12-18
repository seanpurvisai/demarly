import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SWRConfig } from "swr";

import { fetcher } from "@/lib/swr";
import { ToastProvider } from "@/components/ui/toast";
import { ManagedRuntime } from "./managed-controls";
import { AgentLogo } from "./agent-logo";
import { ManagedCreateSheet, computeSentence } from "./managed-create-sheet";
import { MANAGED_COLOR_IDS } from "./managed-model";
import type { ManagedOptions } from "./types";

const options: ManagedOptions = {
  enabled: true,
  models: [{ id: "demo-grok", label: "Demo Grok" }, { id: "demo-claude", label: "Demo Claude" }],
  colors: MANAGED_COLOR_IDS.map((id) => ({ id, label: id[0].toUpperCase() + id.slice(1) })),
  provider: "fake",
  size: "small",
  estimate_monthly_usd: 13.14,
};

const accepted = () => new Response(JSON.stringify({ agent_id: "a1", operation_id: "o1" }), { status: 202, headers: { "content-type": "application/json" } });
const keyOf = (call: unknown[]) => new Headers((call[1] as RequestInit).headers).get("Idempotency-Key");

function mount(onCreated = vi.fn(), onOpenChange = vi.fn()) {
  render(<ManagedCreateSheet open onOpenChange={onOpenChange} options={options} onCreated={onCreated} />);
  return { onCreated, onOpenChange };
}
const nameInput = () => screen.getByLabelText(/^Name/) as HTMLInputElement;
const form = () => nameInput().closest("form") as HTMLFormElement;
const emblemHeader = () => screen.getByRole("button", { name: /^Emblem colour/ });

describe("ManagedCreateSheet", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("asks for name, model and color in one labelled sheet", () => {
    mount();
    expect(screen.getByRole("dialog", { name: "Create an agent" })).toBeTruthy();
    expect(nameInput()).toBeTruthy();
    expect(screen.getByRole("combobox", { name: /Model/ })).toBeTruthy();
    expect(emblemHeader().textContent).toContain("Lime");
    expect(emblemHeader().getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("radiogroup", { name: "Emblem colour" })).toBeNull();
    fireEvent.click(emblemHeader());
    expect(screen.getByRole("radiogroup", { name: "Emblem colour" })).toBeTruthy();
    // Every color is a radio with its name in words, and exactly one is selected.
    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(32);
    expect(radios.map((r) => r.textContent)).toEqual(options.colors.map((choice) => choice.label));
    expect(radios.filter((r) => r.getAttribute("aria-checked") === "true")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Create agent" })).toBeTruthy();
  });

  it("previews the mark in the chosen color", () => {
    mount();
    expect(screen.getByRole("img", { name: "Demarly agent, lime" })).toBeTruthy();
    fireEvent.click(emblemHeader());
    fireEvent.click(screen.getByRole("radio", { name: "Lagoon" }));
    expect(emblemHeader().textContent).toContain("Lagoon");
    fireEvent.click(emblemHeader());
    expect(screen.queryByRole("radio", { name: "Lagoon" })).toBeNull();
    expect(screen.getByRole("img", { name: "Demarly agent, lagoon" })).toBeTruthy();
  });

  it("will not send without a name", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    mount();
    fireEvent.submit(form());
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByText("Give this agent a name.")).toBeTruthy();
  });

  it("creates once for a double submit, with a key, and resets after the server accepts", async () => {
    const fetchMock = vi.fn(async () => accepted());
    vi.stubGlobal("fetch", fetchMock);
    const { onCreated, onOpenChange } = mount();
    fireEvent.change(nameInput(), { target: { value: "  Scout " } });
    fireEvent.click(emblemHeader());
    fireEvent.click(screen.getByRole("radio", { name: "Ochre" }));
    fireEvent.submit(form());
    fireEvent.submit(form());
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ agent_id: "a1", operation_id: "o1" }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({ name: "Scout", model_id: "demo-grok", color: "ochre" });
    expect(keyOf(fetchMock.mock.calls[0])).toBeTruthy();
    expect(onOpenChange).toHaveBeenCalledWith(false);
    await waitFor(() => expect(nameInput().value).toBe(""));
  });

  it("keeps the entries and the same key when the answer was lost, then uses a new key for new input", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockImplementation(async () => accepted());
    vi.stubGlobal("fetch", fetchMock);
    const { onCreated } = mount();
    fireEvent.change(nameInput(), { target: { value: "Scout" } });

    fireEvent.submit(form());
    await screen.findByText(/will not create a second agent/);
    expect(nameInput().value).toBe("Scout");

    fireEvent.submit(form()); // same input: the same request
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await screen.findByText(/will not create a second agent/);
    expect(keyOf(fetchMock.mock.calls[1])).toBe(keyOf(fetchMock.mock.calls[0]));

    fireEvent.change(nameInput(), { target: { value: "Scout two" } }); // different input: a different request
    fireEvent.submit(form());
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(keyOf(fetchMock.mock.calls[2])).not.toBe(keyOf(fetchMock.mock.calls[0]));
  });

  it("shows a refusal and keeps the form so it can be corrected", async () => {
    const refusal = new Response(JSON.stringify({ error: { code: "name_taken", message: "An agent called Scout already exists." } }), { status: 409, headers: { "content-type": "application/json" } });
    vi.stubGlobal("fetch", vi.fn(async () => refusal));
    mount();
    fireEvent.change(nameInput(), { target: { value: "Scout" } });
    fireEvent.submit(form());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("An agent called Scout already exists.");
    expect(nameInput().value).toBe("Scout");
  });

  it("shows the Boat estimate and submits the selected catalogue ID", async () => {
    const live = {
      ...options, provider: "boat" as const,
      models: [{ id: "anthropic/claude-fixture", label: "Claude fixture" }],
    };
    const fetchMock = vi.fn(async () => accepted());
    vi.stubGlobal("fetch", fetchMock);
    render(<ManagedCreateSheet open onOpenChange={vi.fn()} options={live} onCreated={vi.fn()} />);
    expect(screen.getByText(/Boat computer.*\$13\.14 for 730 hours/)).toBeTruthy();
    expect(screen.getByRole("combobox", { name: /Model/ }).textContent).toContain("Claude fixture");
    fireEvent.change(nameInput(), { target: { value: "Scout" } });
    fireEvent.submit(form());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(init.body as string).model_id).toBe("anthropic/claude-fixture");
  });

  it("searches the entire catalogue by label and ID and submits an exact OpenRouter variant", async () => {
    const live = {
      ...options,
      provider: "boat" as const,
      models: [
        ...Array.from({ length: 75 }, (_, i) => ({ id: `vendor/model-${i}`, label: `Fixture model ${i}` })),
        { id: "google/gemini-fixture:free", label: "Gemini Flash" },
      ],
    };
    const fetchMock = vi.fn(async () => accepted());
    vi.stubGlobal("fetch", fetchMock);
    render(<ManagedCreateSheet open onOpenChange={vi.fn()} options={live} onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole("combobox", { name: "Model" }));
    const search = await screen.findByRole("combobox", { name: "Search models" });
    expect(screen.getAllByRole("option")).toHaveLength(60);
    fireEvent.change(search, { target: { value: "FLASH" } });
    expect(screen.getByRole("option", { name: /Gemini Flash/ })).toBeTruthy();
    fireEvent.change(search, { target: { value: "google/gemini-fixture:free" } });
    fireEvent.keyDown(search, { key: "ArrowDown" });
    fireEvent.keyDown(search, { key: "Enter" });
    expect(screen.getByRole("combobox", { name: "Model" }).textContent).toContain("Gemini Flash");
    fireEvent.change(nameInput(), { target: { value: "Scout" } });
    fireEvent.submit(form());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(init.body as string).model_id).toBe("google/gemini-fixture:free");
  });

  it("keeps an unpublished saved model visible while only allowing available replacements", async () => {
    const original = "vendor/retired";
    const live = { ...options, provider: "boat", models: [{ id: "vendor/current", label: "Current model" }] };
    const onModelChange = vi.fn();
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(live)));
    render(<SWRConfig value={{ provider: () => new Map(), fetcher }}>
      <ToastProvider>
        <ManagedRuntime agent={{ id: "a1", name: "Scout" }}
          managed={{ provider: "boat", state: "ready", model_id: original, color: "lime", operation_id: null, error_code: null }}
          modelId={original} colorId="lime" onModelChange={onModelChange} onColorChange={vi.fn()} />
      </ToastProvider>
    </SWRConfig>);
    expect(await screen.findByText(/This model is no longer listed/)).toBeTruthy();
    const model = screen.getByRole("combobox", { name: "Model" });
    expect(model.textContent).toContain(original);
    fireEvent.click(model);
    expect(screen.queryByRole("option", { name: /retired/ })).toBeNull();
    fireEvent.click(await screen.findByRole("option", { name: /Current model/ }));
    expect(onModelChange).toHaveBeenCalledWith("vendor/current");
  });

  it("does not silently replace an explicit choice removed while creating an agent", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const callbacks = { onOpenChange: vi.fn(), onCreated: vi.fn() };
    const { rerender } = render(<ManagedCreateSheet open {...callbacks} options={options} />);
    fireEvent.click(screen.getByRole("combobox", { name: "Model" }));
    fireEvent.click(await screen.findByRole("option", { name: /Demo Claude/ }));
    fireEvent.change(nameInput(), { target: { value: "Scout" } });
    rerender(<ManagedCreateSheet open {...callbacks} options={{ ...options, models: [options.models[0]] }} />);
    expect(screen.getByText("This model is no longer available. Choose another model.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create agent" }).hasAttribute("disabled")).toBe(true);
    fireEvent.submit(form());
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps a demo agent readable when Boat is the configured provider", async () => {
    const live = { ...options, provider: "boat", models: [{ id: "x-ai/grok-fixture", label: "Grok fixture" }] };
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(live)));
    render(<SWRConfig value={{ provider: () => new Map(), fetcher }}>
      <ToastProvider>
        <ManagedRuntime agent={{ id: "a1", name: "Scout" }}
          managed={{ provider: "fake", state: "ready", model_id: "demo-grok", color: "lime", operation_id: null, error_code: null }}
          modelId="demo-grok" colorId="lime" onModelChange={vi.fn()} onColorChange={vi.fn()} />
      </ToastProvider>
    </SWRConfig>);
    expect(await screen.findByText(/Enable the demo provider/)).toBeTruthy();
    const model = screen.getByRole("combobox", { name: /Model/ });
    expect(model.textContent).toContain("demo-grok");
    expect(model.hasAttribute("disabled") || model.getAttribute("aria-disabled") === "true").toBe(true);
    expect(screen.queryByRole("button", { name: "Delete agent" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("keeps a Boat computer manageable while the model catalogue is unavailable", async () => {
    const current = "google/gemini-fixture";
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...options, provider: "boat", models: [], enabled: false })));
    render(<SWRConfig value={{ provider: () => new Map(), fetcher }}>
      <ToastProvider>
        <ManagedRuntime agent={{ id: "a1", name: "Scout" }}
          managed={{ provider: "boat", state: "ready", model_id: current, color: "lime", operation_id: null, error_code: null }}
          modelId={current} colorId="lime" onModelChange={vi.fn()} onColorChange={vi.fn()} />
      </ToastProvider>
    </SWRConfig>);
    expect(await screen.findByText("No model choices are available right now.")).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Model" }).textContent).toContain(current);
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Delete agent" })).toBeTruthy();
  });

  it("states dedicated always-on compute and the estimate, or demo mode", () => {
    expect(computeSentence({ provider: null, size: "small", estimate_monthly_usd: 13.14 })).toBe(
      "Each agent gets its own dedicated small computer that stays on. About $13.14 a month for the computer, billed by your compute account.",
    );
    expect(computeSentence({ provider: null, size: null, estimate_monthly_usd: null })).toBe("Each agent gets its own dedicated computer that stays on.");
    expect(computeSentence({ provider: "fake", size: "small", estimate_monthly_usd: 13.14 })).toMatch(/Demo mode/);
  });
});

describe("AgentLogo for a Demarly-run agent", () => {
  afterEach(cleanup);

  it("draws the managed mark in the agent's color, and leaves other logos alone", () => {
    const { container } = render(
      <>
        <AgentLogo adapter_type="boat_managed" managed={{ state: "ready", model_id: "demo-grok", color: "cyan", operation_id: null, error_code: null }} size={38} />
        <AgentLogo product="claude" size={38} />
        <AgentLogo is_orchestrator size={38} />
      </>,
    );
    const marks = [...container.querySelectorAll("[data-agent-logo]")].map((n) => n.getAttribute("data-agent-logo"));
    expect(marks).toEqual(["managed", "claude", "demarly"]);
    expect(container.querySelector('[data-agent-logo="managed"] [data-managed-color]')?.getAttribute("data-managed-color")).toBe("cyan");
    expect(container.querySelector('[data-agent-logo="claude"] [data-managed-color]')).toBeNull();
    expect(screen.getByRole("img", { name: "Demarly agent, cyan" })).toBeTruthy();
  });
});
