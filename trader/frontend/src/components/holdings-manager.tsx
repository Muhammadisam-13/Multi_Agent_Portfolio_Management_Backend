"use client";

import { useState } from "react";
import { Pencil, Plus, Trash2 } from "lucide-react";

import { Explain } from "@/components/experience";
import { AsyncView, EmptyState, ErrorState } from "@/components/state-views";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/field";
import { addHolding, deleteHolding, getHoldings, getTickers, readError, updateHolding } from "@/lib/api";
import { int, pkr } from "@/lib/format";
import type { Holding, HoldingRow, TickerInfo } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

type Draft = { ticker: string; quantity: string; price: string };
const blank: Draft = { ticker: "", quantity: "", price: "" };

export function validateHolding(d: Draft): { holding?: Holding; errors: Partial<Record<keyof Draft, string>> } {
  const errors: Partial<Record<keyof Draft, string>> = {};
  if (!d.ticker) errors.ticker = "Choose a stock.";
  const q = Number(d.quantity);
  if (d.quantity.trim() === "" || !Number.isInteger(q) || q <= 0) errors.quantity = "Enter a whole number of shares above 0.";
  const p = Number(d.price);
  if (d.price.trim() === "" || !Number.isFinite(p) || p <= 0) errors.price = "Enter the price you paid per share, above 0.";
  if (Object.keys(errors).length) return { errors };
  return { errors, holding: { ticker: d.ticker, quantity: q, avg_buy_price: p } };
}

function HoldingForm({
  tickers,
  initial,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  tickers: TickerInfo[];
  initial: Draft;
  submitLabel: string;
  onSubmit: (h: Holding) => Promise<void>;
  onCancel?: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(initial);
  const [errors, setErrors] = useState<Partial<Record<keyof Draft, string>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const v = validateHolding(draft);
    setErrors(v.errors);
    if (!v.holding) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(v.holding);
      setDraft(blank);
    } catch (err) {
      setError(readError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3" aria-label={submitLabel}>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Stock" htmlFor="h-ticker" error={errors.ticker}>
          <Select id="h-ticker" value={draft.ticker} onChange={(e) => setDraft({ ...draft, ticker: e.target.value })} aria-invalid={!!errors.ticker}>
            <option value="">Choose…</option>
            {tickers.map((t) => (
              <option key={t.ticker} value={t.ticker}>
                {t.ticker} · {t.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Quantity (shares)" htmlFor="h-qty" error={errors.quantity}>
          <Input id="h-qty" inputMode="numeric" value={draft.quantity} onChange={(e) => setDraft({ ...draft, quantity: e.target.value })} aria-invalid={!!errors.quantity} />
        </Field>
        <Field label="Buy price (PKR per share)" htmlFor="h-price" error={errors.price}>
          <Input id="h-price" inputMode="decimal" value={draft.price} onChange={(e) => setDraft({ ...draft, price: e.target.value })} aria-invalid={!!errors.price} />
        </Field>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          <Plus aria-hidden /> {busy ? "Saving…" : submitLabel}
        </Button>
        {onCancel && (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
      {error && <ErrorState message={error} title="The holding was not saved" />}
    </form>
  );
}

function Row({ row, tickers, onChanged }: { row: HoldingRow; tickers: TickerInfo[]; onChanged: () => void }) {
  const [mode, setMode] = useState<"view" | "edit" | "confirm">("view");
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setError(null);
    try {
      await deleteHolding(row.id);
      onChanged();
    } catch (err) {
      setError(readError(err));
      setMode("view");
    }
  }

  if (mode === "edit") {
    return (
      <li className="py-4">
        <HoldingForm
          tickers={tickers}
          initial={{ ticker: row.ticker, quantity: String(row.quantity), price: String(row.avg_buy_price) }}
          submitLabel="Save changes"
          onSubmit={async (h) => {
            await updateHolding(row.id, { ...h, buy_date: row.buy_date ?? null });
            onChanged();
          }}
          onCancel={() => setMode("view")}
        />
      </li>
    );
  }

  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">{row.ticker}</p>
          <p className="text-sm text-muted-foreground">
            {int(row.quantity)} shares bought at {pkr(row.avg_buy_price, 2)} each, {pkr(row.quantity * row.avg_buy_price)} in all
          </p>
        </div>
        <div className="flex gap-2">
          {mode === "confirm" ? (
            <>
              <Button variant="destructive" size="sm" onClick={remove}>
                Confirm delete
              </Button>
              <Button variant="outline" size="sm" onClick={() => setMode("view")}>
                Keep
              </Button>
            </>
          ) : (
            <>
              <Button variant="outline" size="sm" onClick={() => setMode("edit")} aria-label={`Edit ${row.ticker}`}>
                <Pencil aria-hidden /> Edit
              </Button>
              <Button variant="outline" size="sm" onClick={() => setMode("confirm")} aria-label={`Delete ${row.ticker}`}>
                <Trash2 aria-hidden /> Delete
              </Button>
            </>
          )}
        </div>
      </div>
      {error && <ErrorState message={error} title="The holding was not deleted" />}
    </li>
  );
}

export function HoldingsScreen() {
  const [holdings, reloadHoldings] = useAsync(getHoldings, []);
  const [tickers, reloadTickers] = useAsync(getTickers, []);

  return (
    <div className="space-y-6">
      <Explain>
        Holdings are the shares you already own. The builder counts them toward every limit and decides, for each one, whether to hold, trim or sell. Add
        the price you paid per share, not today&apos;s price.
      </Explain>

      <Card>
        <CardHeader>
          <CardTitle>Your holdings</CardTitle>
          <CardDescription>Stocks from the 25-stock universe only.</CardDescription>
        </CardHeader>
        <CardContent>
          <AsyncView
            state={holdings}
            onRetry={reloadHoldings}
            loadingLabel="Loading your holdings…"
            errorTitle="Your holdings could not be loaded"
            isEmpty={(d) => d.holdings.length === 0}
            empty={<EmptyState title="No holdings yet">Add a stock below if you already own shares. If you start with cash only, you can leave this empty.</EmptyState>}
          >
            {(d) => (
              <ul className="divide-y" aria-label="Holdings">
                {tickers.status === "ok" &&
                  d.holdings.map((r) => <Row key={`${r.id}-${r.quantity}-${r.avg_buy_price}`} row={r} tickers={tickers.data} onChanged={reloadHoldings} />)}
              </ul>
            )}
          </AsyncView>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Add a holding</CardTitle>
        </CardHeader>
        <CardContent>
          <AsyncView state={tickers} onRetry={reloadTickers} loadingLabel="Loading the stock list…" errorTitle="The stock list could not be loaded">
            {(t) => (
              <HoldingForm
                tickers={t}
                initial={blank}
                submitLabel="Add holding"
                onSubmit={async (h) => {
                  await addHolding(h);
                  reloadHoldings();
                }}
              />
            )}
          </AsyncView>
        </CardContent>
      </Card>
    </div>
  );
}
