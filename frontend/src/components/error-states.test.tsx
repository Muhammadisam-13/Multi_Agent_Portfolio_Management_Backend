import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HoldingsScreen } from "@/components/holdings-manager";
import { AsyncView, EmptyState, ErrorState, LoadingState } from "@/components/state-views";
import { ApiError, formatDetail, readError, request } from "@/lib/api";

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

afterEach(() => vi.unstubAllGlobals());

describe("readError / formatDetail", () => {
  it("reads a string detail (404)", () => {
    expect(formatDetail("no suggestion 'nope'")).toBe("no suggestion 'nope'");
  });

  it("reads a FastAPI 422 list without the 'body' prefix", () => {
    expect(formatDetail([{ type: "literal_error", loc: ["body", "horizon_days"], msg: "Input should be 1, 2 or 5" }])).toBe("horizon_days: Input should be 1, 2 or 5");
    expect(
      formatDetail([
        { loc: ["body", "a"], msg: "x" },
        { loc: ["body", "b", 0], msg: "y" },
      ]),
    ).toBe("a: x; b.0: y");
  });

  it("has a fallback for anything else", () => {
    expect(formatDetail(null)).toBeNull();
    expect(readError(undefined)).toMatch(/no reason was given/);
    expect(readError("plain")).toBe("plain");
    expect(readError(new Error("boom"))).toBe("boom");
    expect(readError(new ApiError(500, "x"))).toBe("x");
  });
});

describe("request()", () => {
  it("turns a 404 into the backend's sentence plus the status and the call", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(404, { detail: "no suggestion 'nope'" })));
    await expect(request("/suggestions/nope")).rejects.toThrow("no suggestion 'nope' (HTTP 404, GET /suggestions/nope)");
  });

  it("turns a 422 list into one readable sentence", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(422, { detail: [{ loc: ["body", "horizon_days"], msg: "Input should be 1, 2 or 5" }] })));
    await expect(request("/suggest", { method: "POST", body: {} })).rejects.toThrow("horizon_days: Input should be 1, 2 or 5 (HTTP 422, POST /suggest)");
  });

  it("uses the message of a 503 body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(503, { provider: "groq", message: "The daily token budget is used up" })));
    await expect(request("/model/health")).rejects.toThrow(/daily token budget is used up/);
  });

  it("says what happened for an HTML 500 with no JSON", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>oops</html>", { status: 500 })));
    await expect(request("/x")).rejects.toThrow("The backend answered HTTP 500 for GET /x without a reason.");
  });

  it("says the backend is unreachable when the network fails, and names the address", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = await request("/health").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(0);
    expect((err as ApiError).message).toMatch(/Backend not reachable at http:\/\/localhost:8000\. Is uvicorn running\?/);
  });

  it("says when the answer is not JSON", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("not json", { status: 200 })));
    await expect(request("/x")).rejects.toThrow(/not readable JSON/);
  });
});

describe("state views", () => {
  it("shows loading, error with retry, and empty", async () => {
    const user = userEvent.setup();
    const retry = vi.fn();
    const { rerender } = render(<AsyncView state={{ status: "loading" }}>{() => <p>data</p>}</AsyncView>);
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    rerender(
      <AsyncView state={{ status: "error", message: "It broke (HTTP 500)" }} onRetry={retry}>
        {() => <p>data</p>}
      </AsyncView>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("It broke (HTTP 500)");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
    rerender(
      <AsyncView state={{ status: "ok", data: [] as number[] }} isEmpty={(d) => d.length === 0} empty={<EmptyState title="Nothing here" />}>
        {() => <p>data</p>}
      </AsyncView>,
    );
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
    rerender(<AsyncView state={{ status: "ok", data: [1] }}>{() => <p>data</p>}</AsyncView>);
    expect(screen.getByText("data")).toBeInTheDocument();
  });

  it("standalone pieces render", () => {
    render(
      <>
        <LoadingState label="Wait" />
        <ErrorState message="msg" title="Title" />
      </>,
    );
    expect(screen.getByText("Wait")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Title");
  });
});

describe("a screen when the backend is down or has no data", () => {
  it("shows a readable message, not a blank page", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<HoldingsScreen />);
    const alerts = await screen.findAllByRole("alert");
    expect(alerts[0]).toHaveTextContent(/Backend not reachable at http:\/\/localhost:8000/);
    expect(alerts[0]).toHaveTextContent("Your holdings could not be loaded");
  });

  it("shows an empty state when there are no holdings", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string) =>
        url.endsWith("/holdings") ? json(200, { holdings: [] }) : json(200, [{ ticker: "OGDC", name: "Oil & Gas Development", sector: "Oil", verified_on: null }]),
      ),
    );
    render(<HoldingsScreen />);
    expect(await screen.findByText("No holdings yet")).toBeInTheDocument();
  });
});
