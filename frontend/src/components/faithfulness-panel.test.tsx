import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FaithfulnessPanel } from "@/components/faithfulness-panel";
import { abstainedReport, report } from "@/test/fixtures";

describe("faithfulness panel", () => {
  it("shows the composite and the four scores in the product's order, with the decision check after them", () => {
    render(<FaithfulnessPanel report={report} />);
    expect(screen.getByTestId("composite")).toHaveTextContent("0.59");
    const rows = within(screen.getByRole("list", { name: "Checks" })).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-testid"))).toEqual(["check-grounding", "check-flip", "check-alignment", "check-consistency", "check-decision"]);
    expect(screen.getByTestId("check-grounding")).toHaveTextContent("0.59");
    expect(screen.getByTestId("check-alignment")).toHaveTextContent("1.00");
  });

  it("flags a score below its minimum and explains one that is unavailable", () => {
    render(<FaithfulnessPanel report={report} />);
    expect(screen.getByTestId("check-grounding")).toHaveTextContent("below 0.80");
    const flip = screen.getByTestId("check-flip");
    expect(flip).toHaveTextContent("not available");
    expect(flip).toHaveTextContent("Why not: the decisive-removal rerun failed");
  });

  it("shows plain and final prediction side by side", () => {
    render(<FaithfulnessPanel report={report} />);
    const plain = screen.getByTestId("prediction-plain");
    const final = screen.getByTestId("prediction-final");
    expect(plain).toHaveTextContent("down");
    expect(plain).toHaveTextContent("-2.00 %");
    expect(final).toHaveTextContent("up");
    expect(final).toHaveTextContent("+1.20 %");
    expect(screen.getByText(/retry used/i)).toBeInTheDocument();
  });

  it("labels an abstained and contested result and does not call it right or wrong", () => {
    render(<FaithfulnessPanel report={abstainedReport} />);
    expect(screen.getAllByText("abstained").length).toBeGreaterThan(0);
    expect(screen.getAllByText("contested").length).toBeGreaterThan(0);
    expect(screen.getByText(/the retry said up, the plain run said down/)).toBeInTheDocument();
    expect(screen.getByText(/not scored as right or wrong/)).toBeInTheDocument();
    expect(screen.getByTestId("prediction-final")).toHaveTextContent("flat (abstained)");
  });

  it("says so when the composite cannot be computed", () => {
    render(<FaithfulnessPanel report={{ ...report, composite: null, composite_available: false }} />);
    expect(screen.getByTestId("composite")).toHaveTextContent("not available");
  });
});
