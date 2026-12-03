"use client";

import type { Session } from "@supabase/supabase-js";
import { useEffect, useState } from "react";

import { browserSupabase } from "./supabase/browser";

/** The browser session: undefined while loading, null when signed out (or anonymous). */
export function useSession(): Session | null | undefined {
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  useEffect(() => {
    const supabase = browserSupabase();
    const keep = (s: Session | null) => setSession(s && !s.user.is_anonymous ? s : null);
    void supabase.auth.getSession().then(({ data }) => keep(data.session));
    const { data } = supabase.auth.onAuthStateChange((_event, next) => keep(next));
    return () => data.subscription.unsubscribe();
  }, []);
  return session;
}
