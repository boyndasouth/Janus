/** API calls from the browser, with the viewer's bearer token when signed in. */
import { type Access, type Api, makeApi, unwrap } from "./client";
import { publicEnv } from "./env";
import { ApiError } from "./errors";
import { browserSupabase } from "./supabase/browser";

export type BrowserAuth = {
  token(): Promise<string | undefined>;
  refresh(): Promise<string | undefined>;
  /** Forget the local session (the server already rejected its token). */
  dropLocal(): Promise<void>;
};

export const supabaseAuth: BrowserAuth = {
  async token() {
    const { data } = await browserSupabase().auth.getSession();
    return data.session?.access_token;
  },
  async refresh() {
    const { data } = await browserSupabase().auth.refreshSession();
    return data.session?.access_token;
  },
  async dropLocal() {
    await browserSupabase().auth.signOut({ scope: "local" });
  },
};

type Call<T> = (api: Api) => Promise<{ data?: T; error?: unknown; response: Response }>;

/**
 * Run `call` with the viewer's token (if any) and the share slug (if given). A rejected token
 * (401 invalid_token) is refreshed once; if the refreshed one fails too, the local session is
 * dropped and the call is retried anonymously.
 */
export async function browserCall<T>(
  call: Call<T>,
  options: { slug?: string; auth?: BrowserAuth; baseUrl?: string } = {},
): Promise<T> {
  const auth = options.auth ?? supabaseAuth;
  const baseUrl = options.baseUrl ?? publicEnv.apiUrl;
  const run = (token?: string) => {
    const access: Access = { token, slug: options.slug };
    return unwrap(call(makeApi(baseUrl, access)));
  };
  const token = await auth.token().catch(() => undefined);
  try {
    return await run(token);
  } catch (error) {
    if (!(error instanceof ApiError) || error.code !== "invalid_token" || !token) throw error;
  }
  const fresh = await auth.refresh().catch(() => undefined);
  if (fresh) {
    try {
      return await run(fresh);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== "invalid_token") throw error;
    }
  }
  await auth.dropLocal().catch(() => undefined);
  return run(undefined);
}
