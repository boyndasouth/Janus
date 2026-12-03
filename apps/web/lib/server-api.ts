import { type Api, makeApi, unwrap } from "./client";
import { apiInternalUrl } from "./env";
import { ApiError } from "./errors";

type Call<T> = (api: Api) => Promise<{ data?: T; error?: unknown; response: Response }>;

/** API calls from server components (API_INTERNAL_URL). Responses are never cached: scans
 * change while they run. A rejected token falls back to an anonymous call. */
export async function serverCall<T>(
  call: Call<T>,
  access: { token?: string; slug?: string } = {},
): Promise<T> {
  const noStore: typeof fetch = (input, init) => fetch(input, { ...init, cache: "no-store" });
  try {
    return await unwrap(call(makeApi(apiInternalUrl(), access, noStore)));
  } catch (error) {
    if (error instanceof ApiError && error.code === "invalid_token" && access.token) {
      return unwrap(call(makeApi(apiInternalUrl(), { slug: access.slug }, noStore)));
    }
    throw error;
  }
}
