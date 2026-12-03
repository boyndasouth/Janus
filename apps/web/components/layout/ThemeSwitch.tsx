"use client";

import { useEffect, useState } from "react";

import { applyTheme, THEME_KEY, type ThemeChoice } from "@/lib/theme";

const CHOICES: { value: ThemeChoice; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

function saved(): ThemeChoice {
  const value = typeof localStorage === "undefined" ? null : localStorage.getItem(THEME_KEY);
  return value === "light" || value === "dark" ? value : "system";
}

/** Native radio buttons: keyboard and screen reader support come for free. */
export function ThemeSwitch() {
  const [choice, setChoice] = useState<ThemeChoice>("system");

  useEffect(() => {
    // read the saved choice after hydration (the server cannot know it)
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setChoice(saved());
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const follow = () => saved() === "system" && applyTheme("system");
    media.addEventListener("change", follow);
    return () => media.removeEventListener("change", follow);
  }, []);

  function choose(value: ThemeChoice) {
    setChoice(value);
    if (value === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, value);
    applyTheme(value);
  }

  return (
    <fieldset className="flex items-center gap-3 text-sm">
      <legend className="sr-only">Colour theme</legend>
      <span aria-hidden="true" className="text-ink-soft">
        Theme
      </span>
      {CHOICES.map((c) => (
        <label key={c.value} className="inline-flex cursor-pointer items-center gap-1.5">
          <input
            type="radio"
            name="theme"
            value={c.value}
            checked={choice === c.value}
            onChange={() => choose(c.value)}
            className="accent-[var(--accent)]"
          />
          {c.label}
        </label>
      ))}
    </fieldset>
  );
}
