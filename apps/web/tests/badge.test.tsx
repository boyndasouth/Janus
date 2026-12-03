import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Badge } from "@/components/ui/StatusBadge";

describe("Badge", () => {
  it("always shows a word next to the (decorative) icon", () => {
    render(<Badge tone="verified">Verified</Badge>);
    const badge = screen.getByText("Verified");
    expect(badge.textContent).toBe("Verified");
    expect(badge.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  });
});
