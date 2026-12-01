"use client";

import { useCallback, useEffect, useState } from "react";

import { readError } from "@/lib/api";

export type AsyncState<T> = { status: "loading" } | { status: "error"; message: string } | { status: "ok"; data: T };

type Settled<T> = { key: string; state: AsyncState<T> };

/**
 * Runs `load` on mount and whenever `deps` change. Returns the state (loading, error with a readable message, or the data) and a reload function.
 * `deps` must be primitives (they are compared as JSON).
 */
export function useAsync<T>(load: () => Promise<T>, deps: unknown[] = []): [AsyncState<T>, () => void] {
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const key = `${JSON.stringify(deps)}#${attempt}`;

  useEffect(() => {
    let active = true;
    load().then(
      (data) => active && setSettled({ key, state: { status: "ok", data } }),
      (err: unknown) => active && setSettled({ key, state: { status: "error", message: readError(err) } }),
    );
    return () => {
      active = false;
    };
    // `load` is a fresh closure on every render; `key` already says when to run again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  return [settled && settled.key === key ? settled.state : { status: "loading" }, reload];
}
