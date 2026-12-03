/** Turns the event stream into a few spoken updates for the live region: milestones only,
 * and verification results batched into one message per window. */
import type { ScanEvent } from "../types";

type Timer = ReturnType<typeof setTimeout>;

export class Announcer {
  private verified = 0;
  private rejected = 0;
  private human = 0;
  private timer: Timer | null = null;

  constructor(
    private readonly say: (message: string) => void,
    private readonly windowMs = 5000,
  ) {}

  push(event: ScanEvent): void {
    switch (event.type) {
      case "scan.started":
        this.say("Scan started.");
        break;
      case "step.finished":
        if (event.payload.step === "detect") this.say("Detection finished. Writing fixes next.");
        break;
      case "verify.finished":
        if (event.payload.status === "verified") this.verified += 1;
        else if (event.payload.status === "rejected") this.rejected += 1;
        else this.human += 1;
        this.timer ??= setTimeout(() => this.flush(), this.windowMs);
        break;
      case "scan.finished": {
        this.flush();
        const p = event.payload;
        const score =
          p.score_before != null && p.score_after != null
            ? ` Score ${p.score_before} to ${p.score_after}.`
            : "";
        this.say(`Scan finished: ${p.verified} ${p.verified === 1 ? "fix" : "fixes"} verified.${score}`);
        break;
      }
      case "scan.failed":
        this.flush();
        this.say(`Scan failed. ${event.payload.message}`);
        break;
    }
  }

  flush(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const parts = [
      this.verified && `${this.verified} ${this.verified === 1 ? "fix" : "fixes"} verified`,
      this.rejected && `${this.rejected} rejected`,
      this.human && `${this.human} need a person`,
    ].filter(Boolean);
    this.verified = this.rejected = this.human = 0;
    if (parts.length) this.say(`${parts.join(", ")}.`);
  }

  dispose(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
}
