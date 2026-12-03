import { describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import App, { queryClient } from "../App";
import { configureHttp } from "../api/http";

function mockApi() {
  configureHttp({
    fetch: vi.fn(async (url: string) => {
      const body = url.startsWith("/api/conversations") ? { active: null, conversations: [{ id: "c1", title: "First chat" }] }
        : url.startsWith("/api/approvals") ? { approvals: [], budget_usd: 5, spent_usd: 0, remaining_usd: 5 }
        : null;
      return new Response(JSON.stringify(body ?? { detail: "Not Found" }), { status: body ? 200 : 404 });
    }) as unknown as typeof fetch,
  });
}

describe("App smoke", () => {
  it("renders the grouped navigation and an honest shell for a missing /api/v1 endpoint", async () => {
    mockApi();
    window.location.hash = "#/skills";
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    for (const label of ["Home", "Chat", "Tasks", "Approvals", "Team", "Skills", "Routines", "Memory", "Documents", "Computer", "Spend & Budgets", "Settings"]) {
      expect(nav).toHaveTextContent(label);
    }
    expect((await screen.findAllByTestId("not-available"))[0]).toHaveTextContent("/api/v1/skills");
    cleanup();
    queryClient.clear();
  });
  it("shows the chats list next to the chat screen", async () => {
    mockApi();
    window.location.hash = "#/chat";
    render(<App />);
    expect(await screen.findByText("First chat")).toBeInTheDocument();
    cleanup();
    queryClient.clear();
  });
});
