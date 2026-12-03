"use client";

import type { Session } from "@supabase/supabase-js";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { GithubIcon } from "@/components/icons";
import { buttonClass } from "@/components/ui/button";
import { browserSupabase } from "@/lib/supabase/browser";
import { useSession } from "@/lib/use-session";

export function signInWithGithub(next: string): Promise<unknown> {
  const redirectTo = `${window.location.origin}/auth/callback?next=${encodeURIComponent(next)}`;
  return browserSupabase().auth.signInWithOAuth({ provider: "github", options: { redirectTo } });
}

function displayName(session: Session): string {
  const meta = session.user.user_metadata as Record<string, unknown>;
  const name = meta.user_name ?? meta.preferred_username ?? meta.name ?? session.user.email;
  return typeof name === "string" && name ? name : "Account";
}

export function SignInButton({ next, label = "Sign in with GitHub" }: { next?: string; label?: string }) {
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={buttonClass("secondary")}
      disabled={busy}
      onClick={() => {
        setBusy(true);
        void signInWithGithub(next ?? pathname).catch(() => setBusy(false));
      }}
    >
      <GithubIcon />
      {busy ? "Opening GitHub…" : label}
    </button>
  );
}

/** Header auth area. Client-side so pages stay static; the session lives in cookies. */
export function AuthMenu() {
  const session = useSession();

  if (session === undefined) return <div className="min-h-11 w-40" aria-hidden="true" />;
  if (!session) return <SignInButton />;
  return (
    <div className="flex items-center gap-2">
      <Link href="/dashboard" className={buttonClass("quiet")}>
        Your scans
      </Link>
      <span className="hidden text-sm text-ink-soft sm:inline">{displayName(session)}</span>
      <form action="/auth/signout" method="post">
        <button type="submit" className={buttonClass("secondary")}>
          Sign out
        </button>
      </form>
    </div>
  );
}
