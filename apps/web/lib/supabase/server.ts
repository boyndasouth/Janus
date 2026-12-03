import { createServerClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";
import { cookies } from "next/headers";

import { publicEnv } from "../env";

/** A Supabase client for server components and route handlers (session from cookies). */
export async function serverSupabase(): Promise<SupabaseClient> {
  const store = await cookies();
  return createServerClient(publicEnv.supabaseUrl, publicEnv.supabaseAnonKey, {
    cookies: {
      getAll: () => store.getAll(),
      setAll: (items) => {
        try {
          for (const { name, value, options } of items) store.set(name, value, options);
        } catch {
          // Server components cannot set cookies; proxy.ts refreshes the session instead.
        }
      },
    },
  });
}

export type Viewer = { id: string; name: string; avatarUrl?: string; token: string };

/** The signed-in (non-anonymous) user, verified with getClaims(), or null. */
export async function currentViewer(): Promise<Viewer | null> {
  const supabase = await serverSupabase();
  const { data, error } = await supabase.auth.getClaims();
  const claims = data?.claims;
  if (error || !claims || claims.is_anonymous) return null;
  const { data: session } = await supabase.auth.getSession();
  const token = session.session?.access_token;
  if (!token) return null;
  const meta = (claims.user_metadata ?? {}) as Record<string, unknown>;
  const name = [meta.user_name, meta.preferred_username, meta.name, claims.email].find(
    (v): v is string => typeof v === "string" && v.length > 0,
  );
  const avatar = typeof meta.avatar_url === "string" ? meta.avatar_url : undefined;
  return { id: claims.sub, name: name ?? "Signed in", avatarUrl: avatar, token };
}
