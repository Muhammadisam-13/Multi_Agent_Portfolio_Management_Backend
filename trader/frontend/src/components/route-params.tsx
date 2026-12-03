"use client";

import { useParams } from "next/navigation";

import { StoredDebate } from "@/components/debate-view";
import { ErrorState } from "@/components/state-views";
import { StoredSuggestion } from "@/components/suggestions-screen";

function useRouteParam(name: string): string | null {
  const v = useParams<Record<string, string | string[]>>()[name];
  const id = Array.isArray(v) ? v[0] : v;
  return id ? decodeURIComponent(id) : null;
}

/** Reads /suggestions/[id] in the browser, so the page itself needs no request data and can be prerendered. */
export function SuggestionRoute() {
  const id = useRouteParam("id");
  return id ? <StoredSuggestion id={id} /> : <ErrorState message="The address has no suggestion id." />;
}

export function DebateRoute() {
  const id = useRouteParam("runId");
  return id ? <StoredDebate runId={id} /> : <ErrorState message="The address has no debate id." />;
}
