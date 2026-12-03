/** API errors: every non-2xx response is `{error: {code, message}}` (SPEC §8). */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    /** Seconds, from the Retry-After header (rate_limited, queue_full). */
    readonly retryAfter?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** URL rejection codes from the API's safety check (core/ssrf.py RejectCode). */
export const URL_ERROR_CODES = new Set([
  "invalid_url",
  "scheme_not_allowed",
  "credentials_not_allowed",
  "port_not_allowed",
  "dns_failed",
  "blocked_ip",
  "too_many_redirects",
]);

function retryAfter(response: Response): number | undefined {
  const raw = response.headers.get("Retry-After");
  if (!raw) return undefined;
  const seconds = Number(raw);
  if (Number.isFinite(seconds) && seconds >= 0) return seconds;
  const date = Date.parse(raw);
  return Number.isNaN(date) ? undefined : Math.max(0, Math.round((date - Date.now()) / 1000));
}

function isErrorBody(body: unknown): body is { error: { code: string; message: string } } {
  if (!body || typeof body !== "object" || !("error" in body)) return false;
  const error = (body as { error: unknown }).error;
  return (
    !!error &&
    typeof error === "object" &&
    typeof (error as { code?: unknown }).code === "string" &&
    typeof (error as { message?: unknown }).message === "string"
  );
}

/** An ApiError from a failed response and its parsed body (anything, if it was not JSON). */
export function toApiError(response: Response, body: unknown): ApiError {
  if (isErrorBody(body)) {
    return new ApiError(response.status, body.error.code, body.error.message, retryAfter(response));
  }
  return new ApiError(
    response.status,
    response.status >= 500 ? "unavailable" : "unknown",
    "The service could not be reached. Please try again shortly.",
    retryAfter(response),
  );
}

export function networkError(): ApiError {
  return new ApiError(0, "network", "The service could not be reached. Check your connection.");
}

function minutes(seconds: number): string {
  const m = Math.max(1, Math.ceil(seconds / 60));
  return m === 1 ? "about a minute" : `about ${m} minutes`;
}

export type ErrorView = {
  /** Shown next to the URL field (aria-describedby), or as a page-level alert. */
  where: "field" | "page";
  message: string;
  /** Extra guidance, e.g. "Sign in for a higher limit." */
  hint?: string;
};

/** What the scan form shows for an error from POST /api/scans. */
export function scanErrorView(error: ApiError, signedIn: boolean): ErrorView {
  if (URL_ERROR_CODES.has(error.code)) return { where: "field", message: error.message };
  if (error.code === "validation_error") {
    return { where: "field", message: "Enter a full web address, like https://example.gov/." };
  }
  if (error.code === "rate_limited") {
    const wait = error.retryAfter ? ` Try again in ${minutes(error.retryAfter)}.` : "";
    return {
      where: "page",
      message: `Hourly scan limit reached.${wait}`,
      hint: signedIn ? undefined : "Signed-in users can run 10 scans an hour.",
    };
  }
  if (error.code === "queue_full") {
    const wait = error.retryAfter ? ` Try again in ${minutes(error.retryAfter)}.` : "";
    return { where: "page", message: `Janus is busy right now.${wait}` };
  }
  return { where: "page", message: error.message || "Something went wrong. Please try again." };
}
