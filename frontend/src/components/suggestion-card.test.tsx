import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CARD_NOTICE } from "@/components/ai-warning";
import { SuggestionCard } from "@/components/suggestion-card";
import { buyAction, contestedAction, noDebateAction, trimAction } from "@/test/fixtures";

describe("suggestion card", () => {
  it("repeats the notice on every card", () => {
    for (const a of [buyAction, noDebateAction, trimAction, contestedAction]) {
      const { unmount } = render(<SuggestionCard action={a} asOf="2026-10-20" />);
      expect(screen.getByText("AI-generated, not financial advice. Past ranges are not promises.")).toBeInTheDocument();
      unmount();
    }
    expect(CARD_NOTICE).toBe("AI-generated, not financial advice. Past ranges are not promises.");
  });

  it("shows a BUY with its size in shares and PKR, the stop and the target, dated", () => {
    render(<SuggestionCard action={buyAction} asOf="2026-10-20" snapshot="psx-full-2026-11" />);
    const card = screen.getByTestId("card-PPL");
    expect(card).toHaveTextContent("BUY");
    expect(card).toHaveTextContent("Buy 400 shares, about PKR 85,728");
    expect(card).toHaveTextContent("204.64 PKR");
    expect(card).toHaveTextContent("216.26 PKR");
    expect(card).toHaveTextContent("as of 2026-10-20 · snapshot psx-full-2026-11");
    expect(card).toHaveTextContent("last close on 2026-10-20 (as printed by PSX)");
  });

  it("shows 'Average after fees' next to the target, with a range, and the 10th to 90th historical range with its dates and source", () => {
    render(<SuggestionCard action={buyAction} asOf="2026-10-20" />);
    const target = screen.getByText("Price target").parentElement as HTMLElement;
    expect(within(target).getByText(/Average after fees in the past windows/)).toBeInTheDocument();
    expect(target).toHaveTextContent("-0.65 %");
    expect(target).toHaveTextContent("-3.66 % to +0.50 %");
    const hist = screen.getByTestId("history");
    expect(hist).toHaveTextContent("-3.78 % to +4.58 %");
    expect(hist).toHaveTextContent("10th to 90th percentile");
    expect(hist).toHaveTextContent("2025-10-20 to 2026-10-20");
    expect(hist).toHaveTextContent("PPL-BASERATE-2026-10-20-H2");
    expect(hist).toHaveTextContent("Some picks will lose");
  });

  it("says plainly when the target is hit often but the average is negative", () => {
    render(<SuggestionCard action={buyAction} asOf="2026-10-20" />);
    expect(screen.getByRole("note")).toHaveTextContent("reached often, but the average after fees was negative");
  });

  it("shows the reason when a stock has no debate", () => {
    render(<SuggestionCard action={noDebateAction} asOf="2026-10-20" />);
    const block = screen.getByTestId("no-debate");
    expect(block).toHaveTextContent("No debate for this stock");
    expect(block).toHaveTextContent("no stored debate for PPL as of 2026-10-20 at 2 days and level L1, and model calls are off");
    expect(screen.getByText("No order.")).toBeInTheDocument();
  });

  it("shows a contested debate with both directions", () => {
    render(<SuggestionCard action={contestedAction} asOf="2026-10-20" />);
    const note = screen.getAllByRole("note").find((n) => n.textContent?.includes("Contested")) as HTMLElement;
    expect(note).toHaveTextContent("plain debate said down");
    expect(note).toHaveTextContent("retry said up");
    expect(screen.getByRole("link", { name: /Read the debate/ })).toHaveAttribute("href", "/debates/run-2");
  });

  it("renders TRIM with the shares sold out of the shares held", () => {
    render(<SuggestionCard action={trimAction} asOf="2026-10-20" />);
    expect(screen.getByTestId("card-OGDC")).toHaveTextContent("Sell 120 of your 500 shares");
  });

  it("lists the evidence ids of a reason", () => {
    render(<SuggestionCard action={buyAction} asOf="2026-10-20" />);
    expect(screen.getByRole("button", { name: "Show evidence PPL-IND-2026-10-20" })).toBeInTheDocument();
  });
});
