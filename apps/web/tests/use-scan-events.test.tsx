import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { eventsUrl, type SourceFactory, useScanEvents } from "@/lib/events/use-scan-events";

import { SAMPLES } from "./event-samples";

class FakeSource {
  static all: FakeSource[] = [];
  readyState = 0;
  onerror: ((ev: Event) => unknown) | null = null;
  onopen: ((ev: Event) => unknown) | null = null;
  closed = false;
  private listeners: Record<string, ((ev: MessageEvent<string>) => void)[]> = {};
  constructor(readonly url: string) {
    FakeSource.all.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent<string>) => void) {
    (this.listeners[type] ??= []).push(fn);
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
  emit(type: string, data: unknown) {
    for (const fn of this.listeners[type] ?? []) fn({ data: JSON.stringify(data) } as MessageEvent<string>);
  }
  fail(closed: boolean) {
    this.readyState = closed ? 2 : 0;
    this.onerror?.(new Event("error"));
  }
}

const factory: SourceFactory = (url) => new FakeSource(url) as unknown as ReturnType<SourceFactory>;
const ev = (id: number) => ({ ...SAMPLES["step.started"], id });

afterEach(() => {
  FakeSource.all = [];
  vi.useRealTimers();
});

describe("useScanEvents", () => {
  it("puts the slug in the query (EventSource cannot send headers)", () => {
    expect(eventsUrl("http://api", "a b", "s/1", 0)).toBe("http://api/api/scans/a%20b/events?slug=s%2F1");
    expect(eventsUrl("http://api", "x", "s", 42)).toBe("http://api/api/scans/x/events?slug=s&since_id=42");
  });

  it("collects events in order and drops duplicates", () => {
    const { result } = renderHook(() => useScanEvents({ apiUrl: "http://api", scanId: "x", slug: "s", factory }));
    const source = FakeSource.all[0]!;
    act(() => {
      source.emit("scan_event", ev(1));
      source.emit("scan_event", ev(2));
      source.emit("scan_event", ev(2)); // resent after a reconnect
      source.emit("scan_event", ev(1));
    });
    expect(result.current.events.map((e) => e.id)).toEqual([1, 2]);
  });

  it("closes on `end` and reports the final status", () => {
    const { result } = renderHook(() => useScanEvents({ apiUrl: "http://api", scanId: "x", slug: "s", factory }));
    act(() => FakeSource.all[0]!.emit("end", { status: "partial" }));
    expect(result.current.ended).toBe("partial");
    expect(result.current.connection).toBe("closed");
    expect(FakeSource.all[0]!.closed).toBe(true);
  });

  it("lets the browser retry by itself (Last-Event-ID) while it is reconnecting", () => {
    const { result } = renderHook(() => useScanEvents({ apiUrl: "http://api", scanId: "x", slug: "s", factory }));
    act(() => FakeSource.all[0]!.fail(false));
    expect(result.current.connection).toBe("reconnecting");
    expect(FakeSource.all).toHaveLength(1);
  });

  it("reconnects from the last id when the stream closed without `end`", () => {
    vi.useFakeTimers();
    renderHook(() => useScanEvents({ apiUrl: "http://api", scanId: "x", slug: "s", factory, retryMs: 1000 }));
    act(() => {
      FakeSource.all[0]!.emit("scan_event", ev(7));
      FakeSource.all[0]!.fail(true);
    });
    act(() => vi.advanceTimersByTime(1000));
    expect(FakeSource.all).toHaveLength(2);
    expect(FakeSource.all[1]!.url).toContain("since_id=7");
  });

  it("waits for a slug before connecting", () => {
    renderHook(() => useScanEvents({ apiUrl: "http://api", scanId: "x", slug: null, factory }));
    expect(FakeSource.all).toHaveLength(0);
  });
});
