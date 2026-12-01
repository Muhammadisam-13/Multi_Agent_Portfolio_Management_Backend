"use client";

import { useState, useSyncExternalStore } from "react";
import { TriangleAlert } from "lucide-react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

// Exact wording required by the product brief and CLAUDE.md. Shown on entry and with every suggestion.
export const AI_WARNING =
  "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice.";

const STORAGE_KEY = "faithfultrader.aiWarningAccepted.v1";
const CHANGE_EVENT = "faithfultrader:ai-warning";

function subscribe(onChange: () => void) {
  window.addEventListener("storage", onChange);
  window.addEventListener(CHANGE_EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(CHANGE_EVENT, onChange);
  };
}

const readAccepted = () => window.localStorage.getItem(STORAGE_KEY) === "yes";
const serverAccepted = () => true; // nothing is shown during server rendering; the client decides

// Repeated on every suggestion card (product brief).
export const CARD_NOTICE = "AI-generated, not financial advice. Past ranges are not promises.";

/** Banner shown at the top of every page. */
export function AiWarningBanner() {
  return (
    <Alert role="note" className="border-primary/30 bg-primary/5">
      <TriangleAlert className="text-primary" aria-hidden />
      <AlertDescription className="text-foreground">{AI_WARNING}</AlertDescription>
    </Alert>
  );
}

/** First-visit gate: the user must accept the warning before using the app. Stored in this browser only. */
export function AiWarningGate() {
  const accepted = useSyncExternalStore(subscribe, readAccepted, serverAccepted);
  const [understood, setUnderstood] = useState(false);

  function accept() {
    window.localStorage.setItem(STORAGE_KEY, "yes");
    window.dispatchEvent(new Event(CHANGE_EVENT));
  }

  return (
    <Dialog open={!accepted} disablePointerDismissal>
      <DialogContent showCloseButton={false} className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-lg">
            <TriangleAlert className="size-5 text-primary" aria-hidden />
            Before you start
          </DialogTitle>
          <DialogDescription className="text-base text-foreground">{AI_WARNING}</DialogDescription>
        </DialogHeader>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          <li>Suggestions are averages with a range. Some picks will lose money.</li>
          <li>Past results do not predict future ones, and no pick is promised to gain.</li>
          <li>Trades here are on paper. You decide what, if anything, to do with your own money.</li>
        </ul>
        <label className="flex cursor-pointer items-start gap-3 text-sm">
          <Checkbox checked={understood} onCheckedChange={(c) => setUnderstood(c)} className="mt-0.5" />
          <span>I understand this is AI, it can be wrong, and I can lose money.</span>
        </label>
        <DialogFooter>
          <Button onClick={accept} disabled={!understood}>
            Continue
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
