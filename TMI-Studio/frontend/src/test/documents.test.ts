import { afterEach, describe, expect, it, vi } from "vitest";
import { configureHttp } from "../api/http";
import { documents, markdownTables, markdownToDeck, markdownToWorkbook } from "../api/documents";

const MD = "# Report\nIntro text.\n\n## Prices\n| Tool | Price |\n|---|---|\n| A | 10 |\n| **B** | 20 |\n\n## Notes\n- one\n- two\n";

afterEach(() => configureHttp({ fetch: (i, n) => fetch(i, n) }));

describe("documents helpers", () => {
  it("extracts GFM tables", () => {
    expect(markdownTables(MD)).toEqual([[["Tool", "Price"], ["A", "10"], ["**B**", "20"]]]);
  });
  it("builds a workbook spec from tables, or null without one", () => {
    expect(markdownToWorkbook(MD)).toEqual({ sheets: [{ name: "Table 1", rows: [["Tool", "Price"], ["A", "10"], ["B", "20"]], header: true }] });
    expect(markdownToWorkbook("no tables")).toBeNull();
  });
  it("builds a deck spec with one slide per section", () => {
    const deck = markdownToDeck("Deck", MD) as { title: string; slides: { layout: string; title: string; bullets?: string[] }[] };
    expect(deck.title).toBe("Deck");
    expect(deck.slides.map((s) => [s.layout, s.title])).toEqual([["content", "Report"], ["table", "Prices"], ["content", "Notes"]]);
    expect(deck.slides[2]!.bullets).toEqual(["one", "two"]);
  });
  it("posts create requests to /api/documents/create", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    configureHttp({ fetch: vi.fn(async (url: string, init?: RequestInit) => { calls.push({ url, init }); return new Response(JSON.stringify({ id: "x__v1__pdf", download_url: "/api/documents/deliverables/x__v1__pdf/download" })); }) as unknown as typeof fetch });
    const r = await documents.create("pdf", "x", { title: "X", markdown: "hi" });
    expect(calls[0]!.url).toBe("/api/documents/create");
    expect(JSON.parse(String(calls[0]!.init?.body))).toEqual({ format: "pdf", name: "x", spec: { title: "X", markdown: "hi" } });
    expect(r.download_url).toContain("/download");
  });
});
