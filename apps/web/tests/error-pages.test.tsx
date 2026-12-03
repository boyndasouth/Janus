import { render, screen } from "@testing-library/react";
import type React from "react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import ErrorPage from "@/app/error";
import GlobalError from "@/app/global-error";

const failure = Object.assign(new Error("Traceback: secret token sk-123 in /srv/app.py"), {
  digest: "abc",
});

describe("error pages", () => {
  it("explain plainly, offer a retry and never show error details", async () => {
    const reset = vi.fn();
    render(<ErrorPage error={failure} reset={reset} />);
    expect(screen.getByRole("heading", { level: 1, name: "Something went wrong" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Go to the start page" }).getAttribute("href")).toBe("/");
    expect(document.body.textContent).not.toMatch(/Traceback|sk-123|app\.py|abc/);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reset).toHaveBeenCalledOnce();
  });

  it("the root fallback has its own document, a heading and no details", () => {
    type El = { type: unknown; props: { lang?: string; children: El } };
    const html = GlobalError({ error: failure, reset: vi.fn() }) as unknown as El;
    expect(html.type).toBe("html");
    expect(html.props.lang).toBe("en");
    const body = html.props.children;
    expect(body.type).toBe("body");
    render(body.props.children as unknown as React.ReactElement); // <main>
    expect(screen.getByRole("heading", { level: 1, name: "Something went wrong" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Traceback|sk-123/);
  });
});
