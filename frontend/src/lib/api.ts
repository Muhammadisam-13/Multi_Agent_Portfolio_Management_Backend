// Backend client. The base URL comes from NEXT_PUBLIC_API_URL (inlined at build time; see frontend/.env.example).

export const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

export type Health = {
  status: "ok";
  version: string;
  llm_provider: string;
  live_fetch: boolean;
};

export async function getHealth(timeoutMs = 5000): Promise<Health> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE_URL}/health`, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  } catch (err) {
    const reason = err instanceof Error && err.name === "TimeoutError" ? `no answer within ${timeoutMs / 1000} s` : "not reachable";
    throw new Error(`Backend ${reason} at ${API_BASE_URL}. Is uvicorn running?`);
  }
  if (!resp.ok) {
    throw new Error(`Backend answered HTTP ${resp.status} at ${API_BASE_URL}/health.`);
  }
  return (await resp.json()) as Health;
}

export type ModelHealth = {
  provider: string;
  model: string;
  reachable: boolean;
  message: string;
  checked_at: string;
};

/** GET /model/health. A 503 carries a readable message from the backend, which is thrown as the error text. */
export async function getModelHealth(timeoutMs = 15000): Promise<ModelHealth> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE_URL}/model/health`, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  } catch (err) {
    const reason = err instanceof Error && err.name === "TimeoutError" ? `no answer within ${timeoutMs / 1000} s` : "not reachable";
    throw new Error(`Backend ${reason} at ${API_BASE_URL}. Is uvicorn running?`);
  }
  if (resp.status === 503) {
    const body = (await resp.json().catch(() => null)) as Partial<ModelHealth> | null;
    throw new Error(body?.message ?? "The AI model is not reachable.");
  }
  if (!resp.ok) {
    throw new Error(`Backend answered HTTP ${resp.status} at ${API_BASE_URL}/model/health.`);
  }
  return (await resp.json()) as ModelHealth;
}
