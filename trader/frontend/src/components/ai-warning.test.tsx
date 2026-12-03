import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { AI_WARNING, AiWarningGate } from "@/components/ai-warning";

describe("first-visit warning modal", () => {
  it("opens on the first visit with the exact AI warning", async () => {
    render(<AiWarningGate />);
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(AI_WARNING);
    expect(AI_WARNING).toBe("This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice.");
  });

  it("must be accepted: Continue stays disabled until the box is ticked, and there is no close button", async () => {
    const user = userEvent.setup();
    render(<AiWarningGate />);
    const button = await screen.findByRole("button", { name: "Continue" });
    expect(button).toBeDisabled();
    expect(screen.queryByRole("button", { name: /close/i })).toBeNull();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox"));
    expect(button).toBeEnabled();
  });

  it("remembers the acceptance in this browser and stays closed afterwards", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<AiWarningGate />);
    await user.click(await screen.findByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(window.localStorage.getItem("faithfultrader.aiWarningAccepted.v1")).toBe("yes");
    unmount();
    render(<AiWarningGate />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
