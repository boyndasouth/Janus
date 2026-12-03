import { createBrowserClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";

import { publicEnv } from "../env";

let client: SupabaseClient | undefined;

/** The browser's Supabase client (publishable key only; session in cookies). */
export function browserSupabase(): SupabaseClient {
  client ??= createBrowserClient(publicEnv.supabaseUrl, publicEnv.supabaseAnonKey);
  return client;
}
