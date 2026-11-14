import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SnapshotCard } from "@/components/snapshot-card";
import * as api from "@/lib/api";

vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), getHealth: vi.fn(), getMarketContext: vi.fn() }));

const health = { status: "ok", version: "0.1.0", llm_provider: "fake", live_fetch: false, snapshot_name: "snap-1", as_of: "2026-11-12" } as const;

beforeEach(() => {
  vi.mocked(api.getHealth).mockResolvedValue(health);
  vi.mocked(api.getMarketContext).mockResolvedValue({ as_of: "2026-11-12", snapshot: "snap-1", series: [] });
});

describe("SnapshotCard", () => {
  it("takes the snapshot name and newest date from /health", async () => {
    render(<SnapshotCard />);
    expect(await screen.findByText("snap-1")).toBeInTheDocument();
    expect(screen.getAllByText("2026-11-12").length).toBeGreaterThan(0);
  });

  it("still shows the name and date when the series call fails", async () => {
    vi.mocked(api.getMarketContext).mockRejectedValue(new Error("down"));
    render(<SnapshotCard />);
    expect(await screen.findByText("snap-1")).toBeInTheDocument();
  });

  it("says so when no snapshot is found", async () => {
    vi.mocked(api.getHealth).mockResolvedValue({ ...health, snapshot_name: null, as_of: null });
    render(<SnapshotCard />);
    expect(await screen.findByText("none found")).toBeInTheDocument();
  });
});
