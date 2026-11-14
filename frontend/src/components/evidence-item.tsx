"use client";

import { ExternalLink } from "lucide-react";
import { useState } from "react";

import { AsyncView } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { getEvidence } from "@/lib/api";
import { clip, repairMojibake } from "@/lib/format";
import type { EvidenceItem } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

export const isDawn = (item: EvidenceItem) => item.source.toLowerCase().startsWith("dawn");

/** Headline of a news item: the stored title, else the first source reference's title. */
export function headlineOf(item: EvidenceItem): string | null {
  const t = item.details && typeof item.details.title === "string" ? item.details.title : (item.sources?.[0]?.title ?? null);
  return t ? repairMojibake(t) : null;
}

/**
 * At most 200 characters of the article text for a Dawn item (the headline and our own "News (...)" prefix and "[Source: Dawn]" suffix are removed).
 * We use Dawn under its written permission (docs/permissions.md): a short extract with the link and the source named, never the article.
 */
export function dawnSnippet(item: EvidenceItem): string {
  let body = repairMojibake(item.text);
  body = body.replace(/^News \([^)]*\):\s*/, "").replace(/\s*\[Source:[^\]]*\]\s*$/, "");
  const title = headlineOf(item);
  if (title && body.startsWith(title)) body = body.slice(title.length).replace(/^\s*[-–—:]\s*/, "");
  if (/^https?:\/\/\S+$/.test(body.trim())) return ""; // some feed entries carry only a link as their text
  return clip(body, 200);
}

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-1.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words font-medium">{children}</dd>
    </div>
  );
}

/** One piece of evidence with its date, type, source and id. Dawn items show the headline, the link, a snippet of at most 200 characters and "Source: Dawn". */
export function EvidenceItemView({ item }: { item: EvidenceItem }) {
  const dawn = isDawn(item);
  const headline = dawn ? headlineOf(item) : null;
  return (
    <article className="space-y-2 rounded-lg border p-3 text-sm" data-testid="evidence-item">
      <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        <Meta label="Date">{item.date}</Meta>
        <Meta label="Type">{item.kind}</Meta>
        <Meta label="Source">{item.source}</Meta>
        <Meta label="ID">
          <code className="font-mono">{item.id}</code>
        </Meta>
      </dl>
      {dawn ? (
        <div className="space-y-1">
          {headline &&
            (item.source_url ? (
              <a href={item.source_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-start gap-1 font-medium text-primary hover:underline">
                {headline} <ExternalLink className="mt-1 size-3 shrink-0" aria-hidden />
              </a>
            ) : (
              <p className="font-medium">{headline}</p>
            ))}
          {dawnSnippet(item) && <p className="text-muted-foreground">{dawnSnippet(item)}</p>}
          <p className="text-xs text-muted-foreground">Source: Dawn</p>
        </div>
      ) : (
        <div className="space-y-1">
          <p>{repairMojibake(item.text)}</p>
          {item.source_url && (
            <a href={item.source_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-xs text-primary hover:underline">
              Open the source <ExternalLink className="size-3" aria-hidden />
            </a>
          )}
        </div>
      )}
    </article>
  );
}

function EvidenceDialogBody({ id, asOf }: { id: string; asOf?: string }) {
  const [state, reload] = useAsync(() => getEvidence(id, asOf), [id, asOf]);
  return (
    <AsyncView state={state} onRetry={reload} loadingLabel="Loading the evidence item…" errorTitle="This evidence item could not be loaded">
      {(d) => <EvidenceItemView item={d.item} />}
    </AsyncView>
  );
}

/** An evidence id that opens the item when pressed. Only items dated on or before `asOf` can be opened (the backend refuses newer ones). */
export function EvidenceChip({ id, asOf }: { id: string; asOf?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className="rounded-md" aria-label={`Show evidence ${id}`}>
        <Badge variant="outline" className="cursor-pointer font-mono text-[0.7rem] hover:bg-muted">
          {id}
        </Badge>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Evidence {id}</DialogTitle>
            <DialogDescription>{asOf ? `As seen on ${asOf}: nothing dated later is shown.` : "As stored in the snapshot."}</DialogDescription>
          </DialogHeader>
          {open && <EvidenceDialogBody id={id} asOf={asOf} />}
        </DialogContent>
      </Dialog>
    </>
  );
}

export function EvidenceChips({ ids, asOf }: { ids?: string[]; asOf?: string }) {
  if (!ids || ids.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {ids.map((id) => (
        <EvidenceChip key={id} id={id} asOf={asOf} />
      ))}
    </span>
  );
}
