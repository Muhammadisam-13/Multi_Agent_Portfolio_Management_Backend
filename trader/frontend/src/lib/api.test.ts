import { afterEach, describe, expect, it, vi } from "vitest";

import { updateHolding } from "@/lib/api";

afterEach(() => vi.unstubAllGlobals());

describe("updateHolding", () => {
  it("sends one PUT /holdings/{id} and nothing else, so the id stays", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 7 }), { status: 200, headers: { "content-type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    await updateHolding(7, { ticker: "HBL", quantity: 3, avg_buy_price: 200, buy_date: null });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/holdings\/7$/);
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toEqual({ ticker: "HBL", quantity: 3, avg_buy_price: 200, buy_date: null });
  });
});
