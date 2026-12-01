// Response shapes of the backend (see the OpenAPI schema at <API>/openapi.json). Only the fields the screens use are listed.

export type Direction = "up" | "down" | "flat";
export type ActionName = "BUY" | "SELL" | "TRIM" | "HOLD" | "NO ACTION";
export type RiskLevel = "conservative" | "moderate" | "aggressive";
export type ExperienceLevel = "beginner" | "intermediate" | "expert";

export type Holding = { ticker: string; quantity: number; avg_buy_price: number; buy_date?: string | null };

export type Profile = {
  capital_pkr: number;
  horizon_days: 1 | 2 | 5;
  target_return_pct: number;
  max_loss_per_trade_pct: number;
  max_loss_per_day_pct: number;
  questionnaire_answers: Record<string, number> | null;
  risk_level: RiskLevel;
  experience_level: ExperienceLevel;
  sectors_to_avoid: string[];
  max_stocks: number;
  shariah_only: boolean;
  holdings: Holding[];
  updated_at: string | null;
};

export type RiskParams = {
  level: RiskLevel;
  max_weight: number;
  max_stocks: number;
  stop_atr_mult: number;
  min_liquidity_pkr: number;
  cash_reserve: number;
  max_correlation: number;
  pair_max_weight: number;
  sector_max_weight: number;
  vol_band: [number, number];
};

export type ProfileOut = { profile: Profile; risk_params: RiskParams; shariah: string | null; sectors: string[]; warning?: string };

export type HoldingRow = Holding & { id: number };

export type QuestionOption = { index: number; text: string };
export type Question = { id: string; text: string; options: QuestionOption[] };
export type QuestionnaireOut = { questions: Question[]; note: string };

export type QuestionnaireScore = {
  total: number;
  max_total: number;
  points: Record<string, number>;
  level_by_total: RiskLevel;
  level: RiskLevel;
  rules_applied: string[];
  warnings: string[];
  experience_level: ExperienceLevel;
  params: RiskParams;
  note: string;
};

export type Prediction = {
  ticker: string;
  as_of: string;
  horizon_days: number;
  direction: Direction;
  expected_move_pct: number;
  range_low_pct: number;
  range_high_pct: number;
  confidence: number;
  abstained?: boolean;
  cited_ids?: string[];
};

export type Fees = { side: string; shares: number; price: number; value_pkr: number; total_pkr: number; note?: string };

export type HistoryStats = {
  horizon_days: number;
  window_first: string | null;
  window_last: string | null;
  baserate_id: string | null;
  n_windows: number;
  p10_pct: number | null;
  median_pct: number | null;
  p90_pct: number | null;
  mean_pct: number | null;
  share_up: number | null;
  n_paths: number;
  share_target_first: number | null;
  share_stop_first: number | null;
  share_neither: number | null;
  mean_net_return_pct: number | null;
  p10_net_return_pct: number | null;
  p90_net_return_pct: number | null;
  mean_adverse_excursion_pct: number | null;
  worst_adverse_excursion_pct: number | null;
  note?: string;
};

export type PickDebate = {
  source: "stored" | "new" | "none";
  run_id?: string | null;
  reason?: string;
  level?: string | null;
  template_note?: string | null;
  plain_prediction?: Prediction | null;
  final_prediction?: Prediction | null;
  plain_direction?: string | null;
  retried_direction?: string | null;
  final_direction?: string | null;
  contested?: boolean | null;
  composite?: number | null;
  weakest?: string | null;
  scores?: Record<string, number | null>;
  faithfulness?: string | null;
  note?: string;
  link?: string | null;
};

export type Reason = { text: string; evidence_ids?: string[] };

export type Action = {
  ticker: string;
  sector: string;
  action: ActionName;
  held_quantity?: number;
  quantity?: number;
  reference_price?: number | null;
  reference_label?: string;
  stop_price?: number | null;
  stop_rule?: string | null;
  target_price?: number | null;
  target_rule?: string | null;
  order_value_pkr?: number | null;
  weight_after?: number | null;
  planned_loss_at_stop_pkr?: number | null;
  binding_cap?: string | null;
  caps_shares?: Record<string, number>;
  fees?: Fees | null;
  history?: HistoryStats | null;
  debate?: PickDebate | null;
  risk_fit?: number | null;
  reasons?: Reason[];
  warnings?: string[];
};

export type Exclusion = { ticker: string; code: string; reason: string; evidence_ids?: string[] };

export type PortfolioStats = {
  available: boolean;
  reason?: string | null;
  equity_pkr?: number;
  cash_after_pkr?: number;
  n_distinct_windows?: number;
  n_non_overlapping?: number;
  first_date?: string | null;
  last_date?: string | null;
  mean_pct?: number | null;
  median_pct?: number | null;
  p10_pct?: number | null;
  p90_pct?: number | null;
  share_loss?: number | null;
  p5_pnl_pkr?: number | null;
  share_reach_target?: number | null;
  planned_loss_all_stops_pkr?: number;
  daily_limit_pkr?: number;
  note?: string;
};

export type OutcomePick = {
  ticker: string;
  action: string;
  quantity: number;
  reference_price: number;
  end_date: string;
  end_close: number;
  return_pct: number;
  in_history_range: boolean | null;
  history_range: [number, number] | null;
  first_hit: string | null;
  exit_date: string | null;
  net_return_pct_if_bought: number | null;
  plain_result: string | null;
  final_result: string | null;
  contested: boolean | null;
};

export type Outcome = {
  suggestion_id: string;
  as_of: string;
  horizon_days: number;
  resolved_through: string;
  picks: OutcomePick[];
  portfolio: {
    pnl_pkr: number;
    return_pct: number;
    simulated_range: [number, number] | null;
    in_simulated_range: boolean | null;
    reached_target: boolean | null;
  };
  note: string;
};

export type Suggestion = {
  suggestion_id: string;
  created_at: string;
  as_of: string;
  snapshot: string;
  horizon_days: number;
  level: string;
  risk_level: string;
  equity_pkr: number;
  capital_pkr: number;
  actions: Action[];
  exclusions: Exclusion[];
  portfolio: PortfolioStats;
  feasibility: string;
  warnings: string[];
  notice?: string;
  averages_note?: string;
  not_modelled?: string[];
  model_calls?: number;
  outcome?: Outcome | null;
};

export type SuggestionSummary = {
  suggestion_id: string;
  created_at: string;
  as_of: string;
  horizon_days: number;
  snapshot: string;
  level: string;
  actions: Record<string, string>;
  outcome_recorded: boolean;
};

export type Job = {
  job_id: string;
  status?: "queued" | "running" | "done" | "failed";
  stage?: string;
  progress?: string;
  step?: number;
  total?: number;
  error?: string | null;
  error_kind?: string | null;
  resets_at?: string | null;
  suggestion_id?: string | null;
};

export type OutcomeSummary = {
  suggestions: number;
  resolved: number;
  picks: number;
  by_action: Record<string, number>;
  plain_direction: Record<string, number>;
  final_direction: Record<string, number>;
  inside_history_range: { yes: number; of: number };
  portfolio_inside_simulated_range: { yes: number; of: number };
  note: string;
};

export type PaperPosition = {
  id: number;
  suggestion_id?: string | null;
  ticker: string;
  quantity: number;
  avg_price: number;
  stop_price: number | null;
  target_price: number | null;
  status: string;
  opened_on: string | null;
  closed_on: string | null;
  exit_price: number | null;
  exit_reason: string | null;
  mark_price?: number | null;
  mark_date?: string | null;
  mark_label?: string;
  value_pkr?: number | null;
  unrealised_pkr?: number | null;
};

export type PaperTrade = {
  id: number;
  ticker: string;
  side: string;
  quantity: number;
  status: string;
  reason: string;
  order_date: string;
  fill_date: string | null;
  fill_price: number | null;
  fees_pkr: number | null;
  note: string | null;
};

export type PaperState =
  | { exists: false; note: string }
  | {
      exists: true;
      portfolio: { start_cash_pkr: number; start_date: string; cash_pkr: number };
      cash_pkr: number;
      positions_value_pkr: number;
      equity_pkr: number;
      paper_gain_pkr: number;
      real_sale_proceeds_pkr: number;
      real_holdings_value_pkr: number;
      real_holdings: PaperPosition[];
      data_through: string;
      snapshot: string;
      open_positions: PaperPosition[];
      closed_positions: PaperPosition[];
      trades: PaperTrade[];
      rules: string;
    };

export type Claim = {
  id: string;
  text: string;
  evidence_ids?: string[];
  kind: string;
  numbers_used?: { value: number; unit?: string; item_id: string }[];
  rebuts?: string[];
};

export type AgentArgument = { role: "bull" | "bear"; stance: string; claims: Claim[]; key_risks?: string[]; confidence: number };

export type ClaimVerdict = { claim_id: string; verdict: "accepted" | "partly" | "rejected"; reason: string; evidence_ids?: string[] };

export type JudgeDecision = {
  direction: Direction;
  expected_move_pct: number;
  range_low_pct: number;
  range_high_pct: number;
  confidence: number;
  abstain: boolean;
  bull_score: number;
  bear_score: number;
  decisive_evidence_ids?: string[];
  claim_verdicts?: ClaimVerdict[];
  rationale: string;
  what_would_change_my_mind: string;
};

export type Issue = { check: string; code: string; role: string; claim_id?: string | null; evidence_id?: string | null; reason: string; severity?: string };

export type CheckResult = {
  name: string;
  score?: number | null;
  available: boolean;
  level: string;
  method: string;
  definition: string;
  reason_unavailable?: string | null;
  below_min?: boolean | null;
  issues?: Issue[];
};

export type FaithfulnessReport = {
  level: string;
  checks: Record<string, CheckResult>;
  composite?: number | null;
  composite_available?: boolean;
  weakest?: string | null;
  retry_used?: boolean;
  retry?: {
    weakest_check: string;
    feedback: string;
    composite_before: number;
    composite_after?: number | null;
    kept?: string | null;
    outcome: string;
  } | null;
  plain_prediction: Prediction;
  final_prediction: Prediction;
  retried_prediction?: Prediction | null;
  contested?: boolean;
  contested_reason?: string | null;
  informative?: boolean | null;
  informative_note?: string | null;
  thresholds?: Record<string, number>;
  notes?: string[];
  error?: string | null;
};

export type DebateRun = {
  run_id: string;
  created_at: string;
  ticker: string;
  as_of: string;
  horizon_days: number;
  status?: "ok" | "failed";
  error?: string | null;
  provider?: string;
  model?: string;
  snapshot?: string;
  bull?: AgentArgument | null;
  bear?: AgentArgument | null;
  bull_rebuttal?: AgentArgument | null;
  bear_rebuttal?: AgentArgument | null;
  judge?: JudgeDecision | null;
  plain_prediction?: Prediction | null;
  final_prediction?: Prediction | null;
  faithfulness?: FaithfulnessReport | null;
  flags?: string[];
  outcome?: Record<string, unknown> | null;
};

export type DebateListItem = {
  run_id: string;
  created_at: string;
  ticker: string;
  as_of: string;
  horizon_days: number;
  status: string;
  provider: string;
  model: string;
  faith_level?: string | null;
  faith_composite?: number | null;
  faith_contested?: boolean | null;
  final_direction?: string | null;
  final_abstained?: boolean | null;
  final_confidence?: number | null;
};

export type SourceRef = { source: string; url?: string | null; title?: string | null; date?: string | null };

export type EvidenceItem = {
  id: string;
  ticker: string;
  source: string;
  source_url?: string | null;
  kind: string;
  date: string;
  text: string;
  published_at?: string | null;
  category?: string | null;
  details?: Record<string, unknown> | null;
  sources?: SourceRef[] | null;
};

export type TickerInfo = { ticker: string; name: string; sector: string; verified_on: string | null };
export type PriceRow = { date: string; close: number };
