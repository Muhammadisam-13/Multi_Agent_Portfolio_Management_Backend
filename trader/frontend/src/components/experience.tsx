"use client";

import { createContext, useContext, useEffect, type ReactNode } from "react";

import { getProfile } from "@/lib/api";
import type { ExperienceLevel } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

const ORDER: ExperienceLevel[] = ["beginner", "intermediate", "expert"];
/** Fired by the profile form after a save so the level used for explanations is read again. */
export const PROFILE_SAVED_EVENT = "faithfultrader:profile-saved";
const ExperienceContext = createContext<ExperienceLevel>("beginner");

/** Reads the saved profile once. Until it is known (or if the backend is down) the app explains as for a beginner. */
export function ExperienceProvider({ children }: { children: ReactNode }) {
  const [state, reload] = useAsync(getProfile, []);
  useEffect(() => {
    window.addEventListener(PROFILE_SAVED_EVENT, reload);
    return () => window.removeEventListener(PROFILE_SAVED_EVENT, reload);
  }, [reload]);
  const level: ExperienceLevel = state.status === "ok" ? state.data.profile.experience_level : "beginner";
  return <ExperienceContext.Provider value={level}>{children}</ExperienceContext.Provider>;
}

export function useExperience(): ExperienceLevel {
  return useContext(ExperienceContext);
}

/**
 * Plain-language help. Shown to beginners; intermediate users see it with `upTo="intermediate"`; experts see it only with `upTo="expert"`.
 * The experience level comes from the profile and changes only how much the screens explain, never the numbers.
 */
export function Explain({ children, upTo = "beginner" }: { children: ReactNode; upTo?: ExperienceLevel }) {
  const level = useExperience();
  if (ORDER.indexOf(level) > ORDER.indexOf(upTo)) return null;
  return <p className="rounded-lg bg-muted px-3 py-2 text-sm text-muted-foreground">{children}</p>;
}
