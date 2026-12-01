import { describe, expect, it } from "vitest";

import { clip, pct, pkr, repairMojibake, share } from "@/lib/format";
import { draftFromProfile, validateDraft } from "@/lib/profile";
import { validateHolding } from "@/components/holdings-manager";

describe("format", () => {
  it("formats money, percentages and shares", () => {
    expect(pkr(1000000)).toBe("PKR 1,000,000");
    expect(pkr(null)).toBe("n/a");
    expect(pct(0.5, 2, true)).toBe("+0.50 %");
    expect(pct(-0.6472, 2, true)).toBe("-0.65 %");
    expect(share(0.6774)).toBe("68 %");
  });

  it("clips to at most the given length at a word", () => {
    const long = "word ".repeat(100);
    const c = clip(long, 200);
    expect(c.length).toBeLessThanOrEqual(200);
    expect(c.endsWith("…")).toBe(true);
    expect(clip("short text", 200)).toBe("short text");
  });

  it("repairs text whose UTF-8 was read as Windows-1252, and leaves other text alone", () => {
    expect(repairMojibake("petrolâ€¦")).toBe("petrol…");
    expect(repairMojibake("itâ€™s")).toBe("it’s");
    expect(repairMojibake("Plain text with é and — already right")).toBe("Plain text with é and — already right");
    expect(repairMojibake("Rs4 per litre")).toBe("Rs4 per litre");
  });
});

describe("profile validation (the backend's limits)", () => {
  const ok = draftFromProfile({
    capital_pkr: 100000,
    horizon_days: 2,
    target_return_pct: 0.5,
    max_loss_per_trade_pct: 1,
    max_loss_per_day_pct: 2,
    questionnaire_answers: null,
    risk_level: "moderate",
    experience_level: "beginner",
    sectors_to_avoid: [],
    max_stocks: 5,
    shariah_only: false,
    holdings: [],
    updated_at: null,
  });

  it("accepts the defaults", () => {
    expect(validateDraft(ok)).toEqual({});
  });

  it("names each bad field", () => {
    const e = validateDraft({ ...ok, capital_pkr: "abc", target_return_pct: "60", max_loss_per_trade_pct: "0", max_loss_per_day_pct: "51", max_stocks: "2.5" });
    expect(Object.keys(e).sort()).toEqual(["capital_pkr", "max_loss_per_day_pct", "max_loss_per_trade_pct", "max_stocks", "target_return_pct"]);
  });
});

describe("holding validation", () => {
  it("needs a stock, whole shares and a price above zero", () => {
    expect(validateHolding({ ticker: "", quantity: "1.5", price: "0" }).errors).toMatchObject({ ticker: expect.any(String), quantity: expect.any(String), price: expect.any(String) });
    expect(validateHolding({ ticker: "OGDC", quantity: "500", price: "300.5" }).holding).toEqual({ ticker: "OGDC", quantity: 500, avg_buy_price: 300.5 });
  });
});
