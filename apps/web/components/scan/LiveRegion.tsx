"use client";

import { useEffect, useRef, useState } from "react";

import { Announcer } from "@/lib/events/announcer";
import type { ScanEvent } from "@/lib/types";

/** One polite live region for milestones (not every event: that would be far too chatty). */
export function LiveRegion({ events }: { events: ScanEvent[] }) {
  const [message, setMessage] = useState("");
  const seen = useRef(0);
  const announcer = useRef<Announcer | null>(null);

  useEffect(() => {
    // alternate a trailing space so repeating the same words is still announced
    const say = (text: string) => setMessage((prev) => (prev === text ? `${text} ` : text));
    announcer.current = new Announcer(say);
    return () => announcer.current?.dispose();
  }, []);

  useEffect(() => {
    for (const event of events.slice(seen.current)) announcer.current?.push(event);
    seen.current = events.length;
  }, [events]);

  return (
    <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
      {message}
    </div>
  );
}
