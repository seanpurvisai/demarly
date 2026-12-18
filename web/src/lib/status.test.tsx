import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusPill } from "@/components/ui/status-pill";
import {
  AGENT_STATUSES,
  CONNECTOR_STATUSES,
  getStatusMeta,
  HANDOFF_STATES,
  humaniseStatus,
  KNOWLEDGE_STATUSES,
  STATUS_META,
} from "@/lib/status";

describe("status vocabulary", () => {
  it("has a word, glyph and tone for every SPEC value", () => {
    for (const s of [...AGENT_STATUSES, ...HANDOFF_STATES, ...CONNECTOR_STATUSES, ...KNOWLEDGE_STATUSES]) {
      const meta = STATUS_META[s];
      expect(meta, s).toBeDefined();
      expect(meta.label.length).toBeGreaterThan(0);
      // sentence case: first letter upper, rest not shouting
      expect(meta.label[0]).toBe(meta.label[0].toUpperCase());
      expect(meta.label.slice(1)).not.toMatch(/^[A-Z ]+$/);
      expect(meta.glyph).toBeTruthy();
    }
  });

  it("maps tones so failure and attention never share colour with success", () => {
    expect(getStatusMeta("failed").tone).toBe("danger");
    expect(getStatusMeta("error").tone).toBe("danger");
    expect(getStatusMeta("needs_you").tone).toBe("attention");
    expect(getStatusMeta("needs_sign_in").tone).toBe("attention");
    expect(getStatusMeta("needs_input").tone).toBe("attention");
    expect(getStatusMeta("ready").tone).toBe("success");
    expect(getStatusMeta("done").tone).toBe("success");
    expect(getStatusMeta("connected").tone).toBe("success");
    expect(getStatusMeta("working").tone).toBe("active");
    expect(getStatusMeta("offline").tone).toBe("muted");
  });

  it("labels the awkward ones in plain words", () => {
    expect(getStatusMeta("needs_you").label).toBe("Needs you");
    expect(getStatusMeta("needs_sign_in").label).toBe("Needs sign-in");
    expect(getStatusMeta("stop_requested").label).toBe("Stopping");
    expect(getStatusMeta("READY").label).toBe("Ready");
  });

  it("degrades gracefully for unknown values", () => {
    expect(getStatusMeta("waiting_for_review")).toMatchObject({ label: "Waiting for review", tone: "muted" });
    expect(getStatusMeta(null).label).toBe("Unknown");
    expect(humaniseStatus("rate-limited")).toBe("Rate limited");
  });
});

describe("<StatusPill>", () => {
  it("renders the word with a decorative glyph", () => {
    const { container } = render(<StatusPill status="needs_you" />);
    expect(screen.getByText("Needs you")).toBeTruthy();
    const pill = container.querySelector("[data-slot=status-pill]")!;
    expect(pill.getAttribute("data-tone")).toBe("attention");
    expect(pill.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  });

  it("uses stepped dots for live states and allows a label override", () => {
    const { container } = render(<StatusPill status="working" label="Working on HO-0042" />);
    expect(screen.getByText("Working on HO-0042")).toBeTruthy();
    expect(container.querySelectorAll(".working-dot")).toHaveLength(3);
  });
});
