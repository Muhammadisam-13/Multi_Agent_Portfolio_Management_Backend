import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

// The banned words are built from pieces so that this file does not contain them either.
const BANNED: [string, RegExp][] = [
  ["guarantee*", new RegExp("guar" + "ant", "i")],
  ["sure profit", new RegExp("sure[\\s-]+pro" + "fit", "i")],
  ["risk-free / risk free", new RegExp("risk[\\s-]*fr" + "ee", "i")],
  ["sure thing", new RegExp("sure[\\s-]+th" + "ing", "i")],
  ["can't lose", new RegExp("can(?:no|')t[\\s-]+lo" + "se", "i")],
];

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = path.join(dir, name);
    if (statSync(p).isDirectory()) return files(p);
    return /\.(ts|tsx|css|md|mdx|json)$/.test(name) ? [p] : [];
  });
}

describe("banned wording", () => {
  const root = path.resolve(__dirname, "..");
  // this file lists the banned words, so it is the one file left out of the scan
  const sources = files(root).filter((f) => !f.endsWith("wording.test.ts"));

  it("scans the source tree (not an empty list)", () => {
    expect(sources.length).toBeGreaterThan(20);
  });

  it.each(BANNED)("the UI source never says %s", (_label, re) => {
    const hits = sources.flatMap((f) =>
      readFileSync(f, "utf8")
        .split(/\r?\n/)
        .flatMap((line, i) => (re.test(line) ? [`${path.relative(root, f)}:${i + 1}: ${line.trim()}`] : [])),
    );
    expect(hits).toEqual([]);
  });

  it("the check itself catches the words (self-test)", () => {
    expect(BANNED[0][1].test("It is " + "guaran" + "teed")).toBe(true);
    expect(BANNED[1][1].test("a " + "sure pro" + "fit")).toBe(true);
    expect(BANNED[2][1].test("risk" + "-free")).toBe(true);
    expect(BANNED[2][1].test("risk" + " free")).toBe(true);
    expect(BANNED[0][1].test("Some picks will lose money")).toBe(false);
  });
});
