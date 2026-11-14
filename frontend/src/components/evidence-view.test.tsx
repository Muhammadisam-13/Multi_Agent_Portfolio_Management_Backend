import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { dawnSnippet, EvidenceItemView } from "@/components/evidence-item";
import { EvidenceScreen, hiddenBy } from "@/components/evidence-view";
import * as api from "@/lib/api";
import type { EvidenceItem } from "@/lib/types";
import { dawnItem, priceItem } from "@/test/fixtures";

vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  getTickers: vi.fn(),
  getMarketContext: vi.fn(),
  getIndicator: vi.fn(),
  getAnnouncements: vi.fn(),
  getNews: vi.fn(),
  getMacroItems: vi.fn(),
}));

describe("evidence item", () => {
  it("shows date, type, source and id", () => {
    render(<EvidenceItemView item={priceItem} />);
    const item = screen.getByTestId("evidence-item");
    expect(item).toHaveTextContent("Date2026-11-10");
    expect(item).toHaveTextContent("Typeindicator");
    expect(item).toHaveTextContent("Sourcepsx_dps");
    expect(item).toHaveTextContent("IDOGDC-IND-2026-11-10");
  });

  it("shows a Dawn item as headline, link, a snippet of at most 200 characters and 'Source: Dawn'", () => {
    render(<EvidenceItemView item={dawnItem} />);
    const link = screen.getByRole("link", { name: /High-speed diesel price dips/ });
    expect(link).toHaveAttribute("href", dawnItem.source_url);
    expect(screen.getByText("Source: Dawn")).toBeInTheDocument();
    const snippet = dawnSnippet(dawnItem);
    expect(snippet.length).toBeLessThanOrEqual(200);
    expect(snippet).toMatch(/^The government on Thursday reduced the price of petrol/);
    expect(snippet.endsWith("…")).toBe(true);
    expect(screen.getByText(snippet)).toBeInTheDocument();
    // the rest of the stored article text is not displayed
    expect(screen.queryByText(/new prices apply from midnight/)).toBeNull();
  });

  it("repairs damaged characters for display only", () => {
    const item: EvidenceItem = { ...dawnItem, text: "News (Dawn business RSS, 2026-11-12): Title - It said petrolâ€¦ [Source: Dawn]", details: { title: "Title" } };
    expect(dawnSnippet(item)).toBe("It said petrol…");
  });

  it("shows no snippet when the feed text is only a link", () => {
    const item: EvidenceItem = { ...dawnItem, text: "News (Dawn business RSS, 2026-11-12): Title - https://www.dawn.com/news/2043898 [Source: Dawn]", details: { title: "Title" } };
    expect(dawnSnippet(item)).toBe("");
  });
});

const ctx = { as_of: "2026-11-12", snapshot: "snap-1", series: [] };
const day = (d: string, id: string): EvidenceItem => ({ ...priceItem, id, date: d, text: `item ${id}` });
const all = [day("2026-11-12", "NEW-1"), day("2026-11-11", "MID-1"), day("2026-11-05", "OLD-1")];

beforeEach(() => {
  vi.mocked(api.getTickers).mockResolvedValue([{ ticker: "OGDC", name: "Oil & Gas Development Company Limited", sector: "Oil", verified_on: null }]);
  vi.mocked(api.getMarketContext).mockResolvedValue(ctx as never);
  // the fake backend applies the as-of rule: nothing dated after as_of comes back
  vi.mocked(api.getIndicator).mockImplementation(async (_t, asOf) => ({ item: all.filter((i) => i.date <= asOf)[0] ?? all[2], snapshot: "snap-1", as_of: asOf }));
  vi.mocked(api.getAnnouncements).mockImplementation(async (_t, asOf) => ({
    ticker: "OGDC",
    as_of: asOf,
    snapshot: "snap-1",
    count: 0,
    note: "",
    items: all.slice(1).filter((i) => i.date <= asOf),
  }));
  vi.mocked(api.getNews).mockImplementation(async (_t, asOf) => ({
    ticker: "OGDC",
    as_of: asOf,
    snapshot: "snap-1",
    count: 0,
    note: "",
    items: [dawnItem].filter((i) => i.date <= asOf),
  }));
  vi.mocked(api.getMacroItems).mockResolvedValue({ items: [], snapshot: "snap-1", as_of: "2026-11-12" });
});

describe("evidence screen: no look-ahead is visible", () => {
  it("hiddenBy lists what the newest date has that the chosen date does not", () => {
    expect(hiddenBy(all, all.slice(2)).map((i) => i.id)).toEqual(["NEW-1", "MID-1"]);
  });

  it("changing the as-of date to an earlier day removes newer items and says how many are hidden", async () => {
    render(<EvidenceScreen />);
    await screen.findByText(/Showing \d+ item/);
    expect(screen.getByText("Source: Dawn")).toBeInTheDocument(); // the Dawn item dated 2026-11-12 is visible at the newest date

    const date = screen.getByLabelText("As-of date");
    fireEvent.change(date, { target: { value: "2026-11-06" } });

    await waitFor(() => expect(screen.getByTestId("hidden-note")).toBeInTheDocument());
    const list = screen.getByRole("list", { name: "Evidence items" });
    expect(within(list).queryByText("Source: Dawn")).toBeNull();
    for (const item of within(list).getAllByTestId("evidence-item")) {
      const d = /Date(\d{4}-\d{2}-\d{2})/.exec(item.textContent ?? "")?.[1] as string;
      expect(d <= "2026-11-06").toBe(true);
    }
    expect(screen.getByTestId("hidden-note").textContent).toMatch(/newer items? (is|are) hidden/);
  });

  it("shows a readable message when one source fails but still shows the rest", async () => {
    vi.mocked(api.getNews).mockRejectedValue(new api.ApiError(503, "News source is down (HTTP 503, GET /news)"));
    render(<EvidenceScreen />);
    expect(await screen.findByText(/news: News source is down/)).toBeInTheDocument();
    expect(screen.getAllByTestId("evidence-item").length).toBeGreaterThan(0);
  });
});
