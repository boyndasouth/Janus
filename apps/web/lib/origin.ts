/** The origin the browser used (Host / X-Forwarded-* headers). `request.nextUrl.origin` is the
 * server's bind address (http://0.0.0.0:3000 in compose), which a redirect must never use. */
export function requestOrigin(request: { headers: Headers; nextUrl: URL }): string {
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (!host) return request.nextUrl.origin;
  const proto =
    request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim() ||
    request.nextUrl.protocol.replace(/:$/, "");
  return `${proto}://${host.split(",")[0]!.trim()}`;
}
