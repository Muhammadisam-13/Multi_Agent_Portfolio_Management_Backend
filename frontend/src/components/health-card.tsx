"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { API_BASE_URL, getHealth, getModelHealth, type Health, type ModelHealth } from "@/lib/api";

type ModelState = { kind: "ok"; model: ModelHealth } | { kind: "error"; message: string };

type State =
  | { kind: "loading" }
  | { kind: "ok"; health: Health; model: ModelState; checkedAt: Date }
  | { kind: "error"; message: string; checkedAt: Date };

async function checkModel(): Promise<ModelState> {
  try {
    return { kind: "ok", model: await getModelHealth() };
  } catch (err) {
    return { kind: "error", message: err instanceof Error ? err.message : String(err) };
  }
}

async function check(): Promise<State> {
  try {
    const [health, model] = await Promise.all([getHealth(), checkModel()]);
    return { kind: "ok", health, model, checkedAt: new Date() };
  } catch (err) {
    return { kind: "error", message: err instanceof Error ? err.message : String(err), checkedAt: new Date() };
  }
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right font-medium">{value}</dd>
    </div>
  );
}

export function HealthCard() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let active = true;
    check().then((s) => active && setState(s));
    return () => {
      active = false;
    };
  }, []);

  async function refresh() {
    setState({ kind: "loading" });
    setState(await check());
  }

  return (
    <Card className="w-full max-w-md">
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle>Backend status</CardTitle>
          {state.kind === "ok" && (
            <Badge>
              <span className="size-1.5 rounded-full bg-primary-foreground" aria-hidden /> Online
            </Badge>
          )}
          {state.kind === "error" && <Badge variant="outline">Unreachable</Badge>}
          {state.kind === "loading" && <Badge variant="secondary">Checking…</Badge>}
        </div>
        <CardDescription>
          Source: {API_BASE_URL}/health and {API_BASE_URL}/model/health
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {state.kind === "ok" && (
          <dl className="divide-y">
            <Row label="Version" value={state.health.version} />
            <Row label="AI model provider" value={state.health.llm_provider} />
            <Row
              label="AI model"
              value={
                state.model.kind === "ok"
                  ? `${state.model.model} (reachable)`
                  : "Not reachable"
              }
            />
            <Row label="Market data" value={state.health.live_fetch ? "Live fetching on" : "Cached data only"} />
          </dl>
        )}
        {state.kind === "ok" && state.model.kind === "error" && (
          <p className="text-muted-foreground">AI model: {state.model.message}</p>
        )}
        {state.kind === "error" && <p className="text-muted-foreground">{state.message}</p>}
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-muted-foreground">
            {state.kind === "loading" ? "Checking now" : `Checked ${state.checkedAt.toLocaleString()}`}
          </span>
          <Button variant="outline" size="sm" onClick={refresh} disabled={state.kind === "loading"}>
            <RefreshCw aria-hidden /> Check again
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
