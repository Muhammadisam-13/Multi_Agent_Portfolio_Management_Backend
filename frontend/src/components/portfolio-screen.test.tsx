import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PaperPortfolioView } from "@/components/portfolio-screen";
import type { PaperState } from "@/lib/types";

const paper: PaperState = {
  exists: true,
  portfolio: { start_cash_pkr: 1000000, start_date: "2026-10-20", cash_pkr: 900000 },
  cash_pkr: 900000,
  positions_value_pkr: 101000,
  equity_pkr: 1001000,
  data_through: "2026-11-12",
  snapshot: "psx-full-2026-11",
  open_positions: [
    {
      id: 1,
      suggestion_id: "abc123",
      ticker: "PPL",
      quantity: 400,
      avg_price: 214.5,
      stop_price: 204.64,
      target_price: 216.26,
      status: "open",
      opened_on: "2026-10-21",
      closed_on: null,
      exit_price: null,
      exit_reason: null,
      mark_price: 215.1,
      mark_date: "2026-11-12",
      value_pkr: 86040,
      unrealised_pkr: 240,
    },
  ],
  closed_positions: [],
  trades: [
    {
      id: 1,
      ticker: "PPL",
      side: "buy",
      quantity: 400,
      status: "filled",
      reason: "BUY",
      order_date: "2026-10-20",
      fill_date: "2026-10-21",
      fill_price: 214.5,
      fees_pkr: 181.2,
      note: null,
    },
  ],
  rules: "orders fill at the next trading day's open with fees",
};

describe("paper portfolio", () => {
  it("shows positions with the last close and its date, and the fills", () => {
    render(<PaperPortfolioView paper={paper} />);
    const open = screen.getByRole("table", { name: "Open positions" });
    expect(open).toHaveTextContent("215.10 (2026-11-12)");
    const fills = screen.getByRole("table", { name: "Orders and fills" });
    expect(fills).toHaveTextContent("2026-10-21");
    expect(fills).toHaveTextContent("214.50");
    expect(fills).toHaveTextContent("filled");
  });

  it("puts a pointer to the past average after fees next to every target price", () => {
    render(<PaperPortfolioView paper={paper} />);
    const open = screen.getByRole("table", { name: "Open positions" });
    expect(open).toHaveTextContent("216.26");
    expect(open).toHaveTextContent("A planned exit, not a forecast.");
    expect(screen.getByRole("link", { name: "Past average after fees and range" })).toHaveAttribute("href", "/suggestions/abc123");
  });

  it("explains an empty paper portfolio", () => {
    render(<PaperPortfolioView paper={{ exists: false, note: "no paper portfolio yet: accept a suggestion to start one" }} />);
    expect(screen.getByText("No paper portfolio yet")).toBeInTheDocument();
  });
});
