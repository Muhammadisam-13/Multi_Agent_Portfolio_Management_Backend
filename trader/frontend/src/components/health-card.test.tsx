import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HealthCard } from "@/components/health-card";
import * as api from "@/lib/api";

vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), getHealth: vi.fn(), getModelHealth: vi.fn() }));

describe("HealthCard", () => {
  it("shows the model's name, not an object", async () => {
    vi.mocked(api.getHealth).mockResolvedValue({ status: "ok", version: "0.1.0", llm_provider: "groq", live_fetch: false, snapshot_name: null, as_of: null });
    vi.mocked(api.getModelHealth).mockResolvedValue({ provider: "groq", model: "openai/gpt-oss-120b", reachable: true, message: "ok", checked_at: "2026-11-14T00:00:00Z", usage: null });
    render(<HealthCard />);
    expect(await screen.findByText("openai/gpt-oss-120b (reachable)")).toBeInTheDocument();
    expect(screen.queryByText(/object Object/)).toBeNull();
  });
});
