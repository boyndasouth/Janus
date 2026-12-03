/** What the user typed, as a URL the API will accept: adds https:// when no scheme is given. */
export function normalizeScanUrl(input: string): string {
  const text = input.trim();
  if (!text) return text;
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`;
}

export const PAGE_CAP = { anonymous: 5, signedIn: 15 } as const;
