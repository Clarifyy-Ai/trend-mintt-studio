import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import App from "../App";
import { configureHttp } from "../api/http";

describe("App smoke", () => {
  it("renders layout and an honest shell for a missing /api/v1 endpoint", async () => {
    configureHttp({
      fetch: vi.fn(async (url: string) => {
        const body = url.startsWith("/api/conversations") ? { active: null, conversations: [{ id: "c1", title: "First chat" }] }
          : url.startsWith("/api/approvals") ? { approvals: [], budget_usd: 5, spent_usd: 0, remaining_usd: 5 }
          : null;
        return new Response(JSON.stringify(body ?? { detail: "Not Found" }), { status: body ? 200 : 404 });
      }) as unknown as typeof fetch,
    });
    window.location.hash = "#/skills";
    render(<App />);
    expect(await screen.findByText("First chat")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
    expect((await screen.findAllByTestId("not-available"))[0]).toHaveTextContent("/api/v1/skills");
  });
});
