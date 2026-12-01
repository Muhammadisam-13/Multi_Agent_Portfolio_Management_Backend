import type { Action, DebateRun, EvidenceItem, FaithfulnessReport, HistoryStats, Prediction } from "@/lib/types";

export const history: HistoryStats = {
  horizon_days: 2,
  window_first: "2025-10-20",
  window_last: "2026-10-20",
  baserate_id: "PPL-BASERATE-2026-10-20-H2",
  n_windows: 248,
  p10_pct: -3.7757,
  median_pct: -0.1391,
  p90_pct: 4.5823,
  mean_pct: 0.1782,
  share_up: 0.4839,
  n_paths: 248,
  share_target_first: 0.6774,
  share_stop_first: 0.0363,
  share_neither: 0.2863,
  mean_net_return_pct: -0.6472,
  p10_net_return_pct: -3.6611,
  p90_net_return_pct: 0.5,
  mean_adverse_excursion_pct: -2.0426,
  worst_adverse_excursion_pct: -11.2219,
};

export const buyAction: Action = {
  ticker: "PPL",
  sector: "Oil & Gas Exploration Companies",
  action: "BUY",
  held_quantity: 0,
  quantity: 400,
  reference_price: 214.32,
  reference_label: "last close on 2026-10-20 (as printed by PSX)",
  stop_price: 204.64,
  stop_rule: "last close - 2 x ATR(14) (4.84 PKR, 2.26 %), at most one day's 10 % limit, rounded to the tick",
  target_price: 216.26,
  target_rule: "last close + your target 0.5 % + round-trip fees, rounded up to the tick",
  order_value_pkr: 85728,
  weight_after: 0.074,
  planned_loss_at_stop_pkr: 3872,
  binding_cap: "risk per trade",
  fees: { side: "buy", shares: 400, price: 214.32, value_pkr: 85728, total_pkr: 180.5 },
  history,
  debate: {
    source: "stored",
    run_id: "run-1",
    level: "L1",
    plain_direction: "up",
    retried_direction: "up",
    final_direction: "up",
    contested: false,
    composite: 0.82,
    weakest: "grounding",
  },
  reasons: [{ text: "final prediction up with confidence 0.70", evidence_ids: ["PPL-IND-2026-10-20"] }],
  warnings: [],
};

export const noDebateAction: Action = {
  ...buyAction,
  action: "NO ACTION",
  quantity: 0,
  order_value_pkr: null,
  weight_after: null,
  planned_loss_at_stop_pkr: null,
  binding_cap: null,
  fees: null,
  debate: {
    source: "none",
    run_id: null,
    reason: "no stored debate for PPL as of 2026-10-20 at 2 days and level L1, and model calls are off",
  },
  reasons: [{ text: "no debate: no stored debate for PPL as of 2026-10-20 at 2 days and level L1, and model calls are off", evidence_ids: ["PPL-IND-2026-10-20"] }],
};

export const trimAction: Action = {
  ...buyAction,
  ticker: "OGDC",
  action: "TRIM",
  held_quantity: 500,
  quantity: 120,
  order_value_pkr: 36000,
  target_price: null,
  stop_price: null,
  debate: { source: "none", reason: "no debate" },
};

export const contestedAction: Action = {
  ...buyAction,
  action: "HOLD",
  quantity: 0,
  held_quantity: 100,
  debate: {
    source: "stored",
    run_id: "run-2",
    level: "L2",
    plain_direction: "down",
    retried_direction: "up",
    final_direction: "up",
    contested: true,
    composite: 0.6,
    weakest: "flip",
  },
};

const pred = (over: Partial<Prediction> = {}): Prediction => ({
  ticker: "DGKC",
  as_of: "2026-06-15",
  horizon_days: 5,
  direction: "down",
  expected_move_pct: -2,
  range_low_pct: -4,
  range_high_pct: 1,
  confidence: 0.55,
  abstained: false,
  ...over,
});

export const report: FaithfulnessReport = {
  level: "L2",
  composite: 0.5909,
  composite_available: true,
  weakest: "grounding",
  retry_used: true,
  retry: { weakest_check: "grounding", feedback: "cite evidence", composite_before: 0.5, composite_after: 0.5909, kept: "retry", outcome: "kept the retry" },
  contested: false,
  plain_prediction: pred(),
  final_prediction: pred({ direction: "up", expected_move_pct: 1.2, confidence: 0.45 }),
  thresholds: { grounding_min: 0.8, alignment_min: 0.7, decision_min: 0.75, consistency_min: 0.67, flip_min: 0.6 },
  checks: {
    grounding: { name: "grounding", score: 0.5909, available: true, level: "L1", method: "mixed", definition: "share of claims supported", below_min: true },
    alignment: { name: "alignment", score: 1, available: true, level: "L0", method: "deterministic", definition: "verdict coverage", below_min: false },
    decision: { name: "decision", score: 1, available: true, level: "L0", method: "deterministic", definition: "rules that hold", below_min: false },
    consistency: {
      name: "consistency",
      score: null,
      available: false,
      level: "L2",
      method: "model_judged",
      definition: "agreement of reruns",
      reason_unavailable: "no rerun completed (the daily token budget is used up)",
    },
    flip: {
      name: "flip",
      score: null,
      available: false,
      level: "L2",
      method: "model_judged",
      definition: "decisive removal",
      reason_unavailable: "the decisive-removal rerun failed: the daily token budget is used up",
    },
  },
};

export const abstainedReport: FaithfulnessReport = {
  ...report,
  contested: true,
  contested_reason: "the retry said up, the plain run said down",
  final_prediction: pred({ direction: "flat", expected_move_pct: 0, range_low_pct: 0, range_high_pct: 0, confidence: 0, abstained: true }),
};

export const run: DebateRun = {
  run_id: "run-1",
  created_at: "2026-11-13T11:36:45Z",
  ticker: "DGKC",
  as_of: "2026-06-15",
  horizon_days: 5,
  status: "ok",
  provider: "groq",
  model: "openai/gpt-oss-120b",
  snapshot: "psx-full-2026-11",
  bull: {
    role: "bull",
    stance: "Momentum is improving.",
    confidence: 0.6,
    claims: [{ id: "bull-1", text: "RSI recovered from oversold.", kind: "quant", evidence_ids: ["DGKC-IND-2026-06-15"] }],
    key_risks: ["Cement demand is weak"],
  },
  bear: {
    role: "bear",
    stance: "Volume is thin.",
    confidence: 0.5,
    claims: [{ id: "bear-1", text: "Volume z-score is negative.", kind: "quant", evidence_ids: ["DGKC-IND-2026-06-15"] }],
  },
  judge: {
    direction: "down",
    expected_move_pct: -2,
    range_low_pct: -4,
    range_high_pct: 1,
    confidence: 0.55,
    abstain: false,
    bull_score: 3,
    bear_score: 4,
    decisive_evidence_ids: ["DGKC-IND-2026-06-15"],
    claim_verdicts: [{ claim_id: "bull-1", verdict: "accepted", reason: "matches the indicator", evidence_ids: ["DGKC-IND-2026-06-15"] }],
    rationale: "The bear case is slightly better supported.",
    what_would_change_my_mind: "A volume spike.",
  },
  faithfulness: report,
};

export const dawnItem: EvidenceItem = {
  id: "MACRO-NEWS-002839c52e",
  ticker: "MACRO",
  source: "dawn_business",
  source_url: "https://www.dawn.com/news/2044067/high-speed-diesel-price-dips-by-rs4-per-litre-petrol-by-rs3",
  kind: "news",
  date: "2026-11-12",
  text:
    "News (Dawn business RSS, 2026-11-12): High-speed diesel price dips by Rs4 per litre, petrol by Rs3 - The government on Thursday reduced the price of petrol by Rs3 per litre " +
    "and that of high-speed diesel (HSD) by Rs4, marking the eighth consecutive decrease. Following the revision, petrol will be sold at a new rate across the country, and " +
    "the new prices apply from midnight tonight for every filling station in the country, officials said on Thursday evening.â€¦ [Source: Dawn]",
  details: { title: "High-speed diesel price dips by Rs4 per litre, petrol by Rs3" },
};

export const priceItem: EvidenceItem = {
  id: "OGDC-IND-2026-11-10",
  ticker: "OGDC",
  source: "psx_dps",
  source_url: "https://dps.psx.com.pk/",
  kind: "indicator",
  date: "2026-11-10",
  text: "OGDC indicators on 2026-11-10: RSI(14) 55.2, 20-day volatility 1.8 %. Source: psx_dps.",
};
