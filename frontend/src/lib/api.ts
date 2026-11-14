// Backend client. The base URL comes from NEXT_PUBLIC_API_URL (inlined at build time; see frontend/.env.example).
// Nothing secret lives here: the browser only talks to our own backend, which holds every key.

import type {
  DebateListItem,
  DebateRun,
  EvidenceItem,
  FaithfulnessReport,
  Holding,
  HoldingRow,
  Job,
  Outcome,
  OutcomeSummary,
  PaperState,
  PriceRow,
  Profile,
  ProfileOut,
  QuestionnaireOut,
  QuestionnaireScore,
  Suggestion,
  SuggestionSummary,
  TickerInfo,
} from "@/lib/types";

export const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

/** An API failure with a message a person can read. `status` is 0 when the backend could not be reached at all. */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type ValidationItem = { loc?: unknown[]; msg?: string };

/** FastAPI's `detail` is a string, or a list of {loc, msg} objects (422), or something else entirely. Turn any of them into one sentence. */
export function formatDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail.trim() || null;
  if (Array.isArray(detail)) {
    const parts = (detail as ValidationItem[])
      .map((d) => {
        if (typeof d === "string") return d;
        const field = (d.loc ?? []).filter((p) => p !== "body" && p !== "query" && p !== "path").join(".");
        const msg = d.msg ?? "is not valid";
        return field ? `${field}: ${msg}` : msg;
      })
      .filter(Boolean);
    return parts.length ? parts.join("; ") : null;
  }
  if (detail && typeof detail === "object") {
    const o = detail as { message?: unknown; msg?: unknown };
    if (typeof o.message === "string") return o.message;
    if (typeof o.msg === "string") return o.msg;
  }
  return null;
}

/** One place that turns anything thrown (ApiError, Error, a string, nothing useful) into text for the screen. */
export function readError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err) return err;
  return "Something went wrong and no reason was given.";
}

type RequestOptions = { method?: "GET" | "POST" | "PUT" | "DELETE"; body?: unknown; timeoutMs?: number };

export async function request<T>(path: string, { method = "GET", body, timeoutMs = 20000 }: RequestOptions = {}): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  let resp: Response;
  try {
    resp = await fetch(url, {
      method,
      cache: "no-store",
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (err) {
    const timedOut = err instanceof Error && err.name === "TimeoutError";
    throw new ApiError(0, `Backend ${timedOut ? `no answer within ${timeoutMs / 1000} s` : "not reachable"} at ${API_BASE_URL}. Is uvicorn running?`);
  }
  if (!resp.ok) {
    let parsed: unknown = null;
    try {
      parsed = await resp.json();
    } catch {
      parsed = null;
    }
    const obj = (parsed && typeof parsed === "object" ? parsed : {}) as { detail?: unknown; message?: unknown };
    const text = formatDetail(obj.detail) ?? (typeof obj.message === "string" ? obj.message : null);
    const where = `${method} ${path}`;
    throw new ApiError(resp.status, text ? `${text} (HTTP ${resp.status}, ${where})` : `The backend answered HTTP ${resp.status} for ${where} without a reason.`);
  }
  try {
    return (await resp.json()) as T;
  } catch {
    throw new ApiError(resp.status, `The backend's answer to ${method} ${path} was not readable JSON.`);
  }
}

// --- health -------------------------------------------------------------------------------------------------

export type Health = {
  status: "ok";
  version: string;
  llm_provider: string;
  live_fetch: boolean;
};

export const getHealth = (timeoutMs = 5000) => request<Health>("/health", { timeoutMs });

export type ModelUsage = {
  date: string; // the UTC day the counts belong to
  used_tokens: number;
  used_requests: number;
  tokens_per_day_limit: number; // 0 = no limit
  tokens_per_minute_limit: number;
  requests_per_minute_limit: number;
  max_output_tokens: number;
  resets_at: string; // when the daily count starts again (UTC)
  fallback_models: string[];
};

export type ModelHealth = {
  provider: string;
  model: string;
  reachable: boolean;
  message: string;
  checked_at: string;
  usage: ModelUsage | null;
};

/** GET /model/health. A 503 carries a readable message from the backend, which becomes the error text. */
export const getModelHealth = (timeoutMs = 15000) => request<ModelHealth>("/model/health", { timeoutMs });

export type MarketContext = { as_of: string; snapshot: string; series: { series: string; observation_date: string; stale: boolean; age_text: string }[] };
export const getMarketContext = () => request<MarketContext>("/market/context");

// --- profile, holdings, questionnaire -----------------------------------------------------------------------

export const getProfile = () => request<ProfileOut>("/profile");
export const putProfile = (profile: Profile) => request<ProfileOut>("/profile", { method: "PUT", body: profile });
export const getHoldings = () => request<{ holdings: HoldingRow[] }>("/holdings");
export const getQuestionnaire = () => request<QuestionnaireOut>("/questionnaire");
export const scoreQuestionnaire = (answers: Record<string, number>) =>
  request<{ score: QuestionnaireScore }>("/questionnaire/score", { method: "POST", body: { answers } });

// --- data ---------------------------------------------------------------------------------------------------

export const getTickers = () => request<TickerInfo[]>("/tickers");
export const getPrices = (ticker: string, start?: string) =>
  request<{ rows: PriceRow[]; snapshot: string }>(`/tickers/${encodeURIComponent(ticker)}/prices${start ? `?start=${start}` : ""}`);

export type EvidenceList = { ticker: string | null; as_of: string; snapshot: string; count: number; note: string; items: EvidenceItem[] };

export const getNews = (ticker: string, asOf: string, limit = 25) =>
  request<EvidenceList>(`/tickers/${encodeURIComponent(ticker)}/news?as_of=${asOf}&include_market=true&limit=${limit}`);
export const getAnnouncements = (ticker: string, asOf: string, limit = 25) =>
  request<EvidenceList>(`/tickers/${encodeURIComponent(ticker)}/announcements?as_of=${asOf}&limit=${limit}`);
export const getIndicator = (ticker: string, asOf: string) =>
  request<{ item: EvidenceItem; snapshot: string; as_of: string }>(`/tickers/${encodeURIComponent(ticker)}/indicators?as_of=${asOf}`);
export const getMacroItems = (asOf: string) => request<{ items: EvidenceItem[]; snapshot: string; as_of: string }>(`/market/context?as_of=${asOf}`);
export const getEvidence = (id: string, asOf?: string) =>
  request<{ id: string; as_of: string | null; snapshot: string; attribution: string[]; item: EvidenceItem }>(
    `/evidence/${encodeURIComponent(id)}${asOf ? `?as_of=${asOf}` : ""}`,
  );

// --- debates ------------------------------------------------------------------------------------------------

export const getDebates = (limit = 50) => request<{ count: number; runs: DebateListItem[] }>(`/debates?limit=${limit}`);
export const getDebate = (runId: string) => request<{ run: DebateRun; note: string }>(`/debate/${encodeURIComponent(runId)}`);
export const getFaithfulness = (runId: string) => request<{ report: FaithfulnessReport; note: string }>(`/debate/${encodeURIComponent(runId)}/faithfulness`);

// --- suggestions, jobs, paper portfolio, outcomes ----------------------------------------------------------------

export type SuggestInput = { as_of?: string | null; horizon_days?: 1 | 2 | 5 | null; max_debates?: number | null };
export const startSuggest = (input: SuggestInput) => request<{ job: Job }>("/suggest", { method: "POST", body: input });
export const getJob = (jobId: string) => request<{ job: Job }>(`/jobs/${encodeURIComponent(jobId)}`);
export const getSuggestion = (id: string) => request<{ suggestion: Suggestion }>(`/suggestions/${encodeURIComponent(id)}`);
export const getSuggestions = (limit = 20) => request<{ count: number; suggestions: SuggestionSummary[] }>(`/suggestions?limit=${limit}`);
export const acceptSuggestion = (suggestionId: string) => request<{ paper: PaperState }>("/paper/accept", { method: "POST", body: { suggestion_id: suggestionId } });
export const getPaperPortfolio = () => request<{ paper: PaperState }>("/paper/portfolio");
export const resolveOutcome = (body: { suggestion_id?: string; as_of?: string }) =>
  request<{ outcomes: Outcome[]; refused: { suggestion_id: string; reason: string }[] }>("/outcomes/resolve", { method: "POST", body });
export const getOutcomeSummary = () => request<{ summary: OutcomeSummary }>("/outcomes/summary");

// --- holdings ---------------------------------------------------------------------------------------------------

export const addHolding = (h: Holding) => request<{ id: number }>("/holdings", { method: "POST", body: h });
export const deleteHolding = (id: number) => request<{ deleted: number }>(`/holdings/${id}`, { method: "DELETE" });

/**
 * The backend has no PUT /holdings/{id}. PUT /profile replaces the whole holdings list in one transaction, so an edit reads the profile,
 * swaps the one row (rows come back in id order in both calls) and writes it back. Questionnaire answers travel with it unchanged.
 */
export async function updateHolding(id: number, next: Holding): Promise<void> {
  const [{ holdings: rows }, { profile }] = await Promise.all([getHoldings(), getProfile()]);
  const index = rows.findIndex((r) => r.id === id);
  if (index < 0 || profile.holdings.length !== rows.length) {
    throw new ApiError(404, `Holding ${id} no longer exists. Reload the page and try again.`);
  }
  const holdings = profile.holdings.map((h, i) => (i === index ? next : h));
  await putProfile({ ...profile, holdings });
}
