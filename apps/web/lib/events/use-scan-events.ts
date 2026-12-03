"use client";

import { useEffect, useRef, useState } from "react";

import type { ScanEvent } from "../types";

export type Connection = "connecting" | "open" | "reconnecting" | "closed";

export type StreamState = {
  events: ScanEvent[];
  connection: Connection;
  /** The scan's final status from the `end` event; undefined until then. */
  ended: string | null | undefined;
};

type Source = Pick<EventSource, "addEventListener" | "close" | "readyState"> & {
  onerror: ((this: EventSource, ev: Event) => unknown) | null;
  onopen: ((this: EventSource, ev: Event) => unknown) | null;
};
export type SourceFactory = (url: string) => Source;

const CLOSED = 2;

export function eventsUrl(apiUrl: string, scanId: string, slug: string, sinceId: number): string {
  const params = new URLSearchParams({ slug });
  if (sinceId > 0) params.set("since_id", String(sinceId));
  return `${apiUrl}/api/scans/${encodeURIComponent(scanId)}/events?${params}`;
}

/**
 * Follow a scan's live events over SSE (EventSource cannot send headers: the slug goes in the
 * query). The browser reconnects by itself with Last-Event-ID; when the server ends the
 * stream without an `end` event (its time limit) we reconnect from the last id we saw.
 * Duplicate ids (a resent batch) are dropped.
 */
export function useScanEvents(
  options: {
    apiUrl: string;
    scanId: string;
    slug: string | null;
    retryMs?: number;
    factory?: SourceFactory;
  },
): StreamState {
  const { apiUrl, scanId, slug, retryMs = 3000 } = options;
  const factory = options.factory ?? ((url: string) => new EventSource(url));
  const factoryRef = useRef(factory);
  const [state, setState] = useState<StreamState>({
    events: [],
    connection: "connecting",
    ended: undefined,
  });

  useEffect(() => {
    if (!slug) return;
    let lastId = 0;
    let source: Source | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const connect = () => {
      const es = factoryRef.current(eventsUrl(apiUrl, scanId, slug, lastId));
      source = es;
      es.onopen = () => setState((s) => ({ ...s, connection: "open" }));
      es.addEventListener("scan_event", (message) => {
        let event: ScanEvent;
        try {
          event = JSON.parse((message as MessageEvent<string>).data) as ScanEvent;
        } catch {
          return;
        }
        if (typeof event.id !== "number" || event.id <= lastId) return;
        lastId = event.id;
        setState((s) => ({ ...s, events: [...s.events, event] }));
      });
      es.addEventListener("end", (message) => {
        let status: string | null = null;
        try {
          status = (JSON.parse((message as MessageEvent<string>).data) as { status: string | null })
            .status;
        } catch {
          status = null;
        }
        stopped = true;
        es.close();
        setState((s) => ({ ...s, ended: status, connection: "closed" }));
      });
      es.onerror = () => {
        if (stopped) return;
        if (es.readyState === CLOSED) {
          // the browser gave up: start again from the last event we have
          setState((s) => ({ ...s, connection: "reconnecting" }));
          retry = setTimeout(connect, retryMs);
        } else {
          setState((s) => ({ ...s, connection: "reconnecting" })); // browser retries itself
        }
      };
    };

    connect();
    return () => {
      stopped = true;
      if (retry) clearTimeout(retry);
      source?.close();
    };
  }, [apiUrl, scanId, slug, retryMs]);

  return state;
}
