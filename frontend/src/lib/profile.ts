import type { ExperienceLevel, Profile, RiskLevel } from "@/lib/types";

// The wording of the backend's SHARIAH_MESSAGE (backend/app/portfolio/schemas.py): the toggle is shown, disabled, with this reason.
export const SHARIAH_REASON =
  "Shariah filter: stored but switched off. No verified list of Shariah-compliant stocks is in the data sources, so the suggestion does NOT filter by it. Provide a verified list to switch it on.";

/** Cut-offs of the questionnaire total (docs/portfolio.md). Our own assumptions, not a standard. */
export const LEVEL_CUTOFFS: { level: RiskLevel; from: number; to: number }[] = [
  { level: "conservative", from: 0, to: 9 },
  { level: "moderate", from: 10, to: 16 },
  { level: "aggressive", from: 17, to: 24 },
];

export const QUESTIONNAIRE_RULES = [
  'Answering "None of it" to the loss question makes the level conservative, whatever the total.',
  'Answering "Sell everything" after a 10 % fall caps the level at moderate.',
];

export type ProfileDraft = {
  capital_pkr: string;
  horizon_days: "1" | "2" | "5";
  target_return_pct: string;
  max_loss_per_trade_pct: string;
  max_loss_per_day_pct: string;
  risk_level: RiskLevel;
  experience_level: ExperienceLevel;
  sectors_to_avoid: string[];
  max_stocks: string;
};

export function draftFromProfile(p: Profile): ProfileDraft {
  return {
    capital_pkr: String(p.capital_pkr),
    horizon_days: String(p.horizon_days) as ProfileDraft["horizon_days"],
    target_return_pct: String(p.target_return_pct),
    max_loss_per_trade_pct: String(p.max_loss_per_trade_pct),
    max_loss_per_day_pct: String(p.max_loss_per_day_pct),
    risk_level: p.risk_level,
    experience_level: p.experience_level,
    sectors_to_avoid: p.sectors_to_avoid,
    max_stocks: String(p.max_stocks),
  };
}

export type ProfileErrors = Partial<Record<keyof ProfileDraft, string>>;

function num(s: string): number {
  return s.trim() === "" ? NaN : Number(s);
}

/** The same limits the backend enforces (Profile model), so the form can say what is wrong before sending. */
export function validateDraft(d: ProfileDraft): ProfileErrors {
  const e: ProfileErrors = {};
  const capital = num(d.capital_pkr);
  if (!Number.isFinite(capital) || capital < 0) e.capital_pkr = "Enter an amount in PKR, zero or more.";
  const target = num(d.target_return_pct);
  if (!Number.isFinite(target) || target < 0 || target > 50) e.target_return_pct = "Enter a target between 0 and 50 %.";
  const trade = num(d.max_loss_per_trade_pct);
  if (!Number.isFinite(trade) || trade <= 0 || trade > 20) e.max_loss_per_trade_pct = "Enter a loss limit above 0 and at most 20 %.";
  const day = num(d.max_loss_per_day_pct);
  if (!Number.isFinite(day) || day <= 0 || day > 50) e.max_loss_per_day_pct = "Enter a loss limit above 0 and at most 50 %.";
  const stocks = num(d.max_stocks);
  if (!Number.isInteger(stocks) || stocks < 1 || stocks > 25) e.max_stocks = "Enter a whole number from 1 to 25.";
  return e;
}

export function applyDraft(base: Profile, d: ProfileDraft): Profile {
  return {
    ...base,
    capital_pkr: Number(d.capital_pkr),
    horizon_days: Number(d.horizon_days) as Profile["horizon_days"],
    target_return_pct: Number(d.target_return_pct),
    max_loss_per_trade_pct: Number(d.max_loss_per_trade_pct),
    max_loss_per_day_pct: Number(d.max_loss_per_day_pct),
    risk_level: d.risk_level,
    experience_level: d.experience_level,
    sectors_to_avoid: d.sectors_to_avoid,
    max_stocks: Number(d.max_stocks),
  };
}
