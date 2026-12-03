// Display helpers. Every number is formatted the same way everywhere; the dates and sources are added by the components.

const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

export const dash = "n/a";

export function pkr(n: number | null | undefined, digits = 0): string {
  if (n === null || n === undefined || Number.isNaN(n)) return dash;
  return `PKR ${n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export function int(n: number | null | undefined): string {
  return n === null || n === undefined ? dash : nf0.format(n);
}

export function price(n: number | null | undefined): string {
  if (n === null || n === undefined) return dash;
  return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** A percentage that is already in percent units (0.5 = 0.5 %). `sign` adds + for positive values. */
export function pct(n: number | null | undefined, digits = 2, sign = false): string {
  if (n === null || n === undefined || Number.isNaN(n)) return dash;
  const s = n.toFixed(digits);
  return `${sign && n > 0 ? "+" : ""}${s} %`;
}

/** A share given as a fraction (0.64 = 64 %). */
export function share(n: number | null | undefined, digits = 0): string {
  if (n === null || n === undefined || Number.isNaN(n)) return dash;
  return `${(n * 100).toFixed(digits)} %`;
}

export function score(n: number | null | undefined): string {
  return n === null || n === undefined ? dash : n.toFixed(2);
}

/** Tailwind colour class for a gain or a loss. Green and red are used for nothing else. */
export function gainLossClass(n: number | null | undefined): string {
  if (n === null || n === undefined || n === 0) return "";
  return n > 0 ? "text-gain" : "text-loss";
}

export function utcDateTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

// --- text repair ----------------------------------------------------------------------------------------------

// Windows-1252 bytes 0x80-0x9F as the characters they display as. Text that was UTF-8 but read as Windows-1252 shows up as "â€¦" etc.
const CP1252: Record<string, number> = {
  "€": 0x80, "‚": 0x82, "ƒ": 0x83, "„": 0x84, "…": 0x85, "†": 0x86, "‡": 0x87, "ˆ": 0x88, "‰": 0x89, "Š": 0x8a, "‹": 0x8b, "Œ": 0x8c, "Ž": 0x8e,
  "‘": 0x91, "’": 0x92, "“": 0x93, "”": 0x94, "•": 0x95, "–": 0x96, "—": 0x97, "˜": 0x98, "™": 0x99, "š": 0x9a, "›": 0x9b, "œ": 0x9c, "ž": 0x9e, "Ÿ": 0x9f,
};

/**
 * Display-only repair of text whose UTF-8 was read as Windows-1252 (the stored Dawn items contain "â€¦" for "…").
 * The stored item is not changed. Text that does not look damaged, or does not decode cleanly, is returned as it is.
 */
export function repairMojibake(text: string): string {
  if (!/[ÂÃâ][\u0080-¿€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]/.test(text)) return text;
  const bytes: number[] = [];
  for (const ch of text) {
    const cp = ch.codePointAt(0) as number;
    if (cp < 0x100) bytes.push(cp);
    else if (CP1252[ch] !== undefined) bytes.push(CP1252[ch]);
    else return text; // a real character outside Windows-1252: the text is not (only) damaged this way
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(bytes));
  } catch {
    return text;
  }
}

/** At most `max` characters, cut at a word and ended with "…" when something was left out. */
export function clip(text: string, max = 200): string {
  const t = text.replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).replace(/[\s,;:.-]+$/, "")}…`;
}
