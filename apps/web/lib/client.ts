/** Typed API client (openapi-fetch over the generated `paths`). */
import createClient, { type Client } from "openapi-fetch";

import type { paths } from "./api";
import { ApiError, networkError, toApiError } from "./errors";

export type Api = Client<paths>;

export type Access = {
  /** Supabase access token (signed-in owner). */
  token?: string;
  /** Share slug (anyone with the link, including anonymous creators). */
  slug?: string;
};

export function makeApi(baseUrl: string, access: Access = {}, fetchImpl?: typeof fetch): Api {
  const headers: Record<string, string> = {};
  if (access.token) headers.Authorization = `Bearer ${access.token}`;
  if (access.slug) headers["X-Share-Slug"] = access.slug;
  return createClient<paths>({ baseUrl, headers, ...(fetchImpl ? { fetch: fetchImpl } : {}) });
}

type Result<T> = { data?: T; error?: unknown; response: Response };

/** The data of a successful call; throws ApiError otherwise (network failures included). */
export async function unwrap<T>(call: Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await call;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw networkError();
  }
  if (!result.response.ok || result.data === undefined) {
    throw toApiError(result.response, result.error);
  }
  return result.data;
}
