import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SuggestionsScreen } from "@/components/suggestions-screen";
import * as api from "@/lib/api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  getPrices: vi.fn(),
  getDebates: vi.fn(),
  getProfile: vi.fn(),
  getSuggestions: vi.fn(),
  getJob: vi.fn(),
  startSuggest: vi.fn(),
}));

describe("start a suggestion", () => {
  beforeEach(() => {
    vi.mocked(api.getPrices).mockResolvedValue({ rows: [] } as never);
    vi.mocked(api.getDebates).mockResolvedValue({ runs: [] } as never);
    vi.mocked(api.getProfile).mockResolvedValue({ profile: { horizon_days: 2 } } as never);
    vi.mocked(api.getSuggestions).mockResolvedValue({ suggestions: [] } as never);
    vi.mocked(api.getJob).mockResolvedValue({ job: { job_id: "j1", status: "running" } } as never);
  });

  it("sends one request however often Start is clicked, and disables the button while it works", async () => {
    let release: (v: unknown) => void = () => {};
    vi.mocked(api.startSuggest).mockReturnValue(new Promise((r) => (release = r)) as never);
    render(<SuggestionsScreen />);
    const form = screen.getByRole("form", { name: "Start a suggestion" });
    const button = screen.getByRole("button", { name: "Start" });
    fireEvent.click(button);
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(screen.getByRole("button", { name: "Working…" })).toBeDisabled();
    expect(api.startSuggest).toHaveBeenCalledTimes(1);
    release({ job: { job_id: "j1", status: "running" } });
    await waitFor(() => expect(screen.getByTestId("job-progress")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Working…" })).toBeDisabled();
    fireEvent.submit(form);
    expect(api.startSuggest).toHaveBeenCalledTimes(1);
  });
});
