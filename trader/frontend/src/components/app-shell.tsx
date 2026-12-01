"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, type ReactNode } from "react";

import { AI_WARNING } from "@/components/ai-warning";
import { ThemeToggle } from "@/components/theme";
import { Badge } from "@/components/ui/badge";
import { cn } from "cn";

export const NAV = [
  { href: "/", label: "Dashboard" },
  { href: "/profile", label: "Profile" },
  { href: "/holdings", label: "Holdings" },
  { href: "/suggestions", label: "Suggestions" },
  { href: "/debates", label: "Debates" },
  { href: "/evidence", label: "Evidence" },
  { href: "/portfolio", label: "Portfolio" },
  { href: "/about", label: "About" },
];

function isActive(path: string, href: string) {
  return href === "/" ? path === "/" : path === href || path.startsWith(`${href}/`);
}

function NavList({ path }: { path: string | null }) {
  return (
    <nav aria-label="Main" className="mx-auto max-w-6xl overflow-x-auto px-2 sm:px-4">
      <ul className="flex min-w-max gap-1 pb-2">
        {NAV.map((n) => {
          const active = path !== null && isActive(path, n.href);
          return (
            <li key={n.href}>
              <Link
                href={n.href}
                aria-current={active ? "page" : undefined}
                ref={(el) => {
                  // on a narrow screen the row scrolls sideways: bring the current tab into view (no page scroll)
                  if (active && el?.scrollIntoView) el.scrollIntoView({ inline: "center", block: "nearest" });
                }}
                className={cn(
                  "inline-flex h-8 items-center rounded-lg px-3 text-sm font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
                  active && "bg-primary/10 text-primary hover:bg-primary/10 hover:text-primary",
                )}
              >
                {n.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** Reads the current path, which is only known at request time, so it sits behind Suspense (the links render at once without the highlight). */
function ActiveNav() {
  return <NavList path={usePathname()} />;
}

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="border-b">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-3">
            <span className="text-lg font-semibold tracking-tight">FaithfulTrader</span>
            <Badge variant="secondary" className="hidden sm:inline-flex">
              PSX · paper trading
            </Badge>
          </Link>
          <ThemeToggle />
        </div>
        <Suspense fallback={<NavList path={null} />}>
          <ActiveNav />
        </Suspense>
      </header>

      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 px-4 py-8 sm:px-6">{children}</main>

      {/* Persistent on every page */}
      <footer className="border-t">
        <p className="mx-auto max-w-6xl px-4 py-5 text-xs text-muted-foreground sm:px-6">{AI_WARNING}</p>
      </footer>
    </>
  );
}

/** Title block used at the top of every screen. */
export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <section className="space-y-2">
      <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
      {children && <div className="max-w-3xl text-muted-foreground">{children}</div>}
    </section>
  );
}
