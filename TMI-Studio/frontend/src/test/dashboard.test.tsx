import { describe, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { toCsv } from "../api/dashboard";
import { DataTable } from "../components/DataTable";
import { Delta } from "../components/charts";
import { money } from "../screens/Home";

type Row = { id: string; name: string; amount: number };
const rows: Row[] = Array.from({ length: 23 }, (_, i) => ({ id: `r${i}`, name: `item ${String(i).padStart(2, "0")}`, amount: i * 1.5 }));

describe("DataTable", () => {
  const cols = [
    { key: "name", header: "Name", sort: (r: Row) => r.name, cell: (r: Row) => r.name },
    { key: "amount", header: "Amount", align: "right" as const, sort: (r: Row) => r.amount, cell: (r: Row) => money(r.amount) },
  ];
  it("paginates, sorts, filters and opens a detail drawer", () => {
    render(<DataTable label="Ledger" rows={rows} rowKey={(r) => r.id} columns={cols} pageSize={10} search={(r) => r.name}
      initialSort={{ key: "amount", dir: "desc" }} detail={(r) => <p>Detail for {r.name}</p>} detailTitle={(r) => r.name} />);
    const table = screen.getByRole("table", { name: "Ledger" });
    expect(within(table).getAllByRole("row")).toHaveLength(11);
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("item 22");
    expect(screen.getByText("1–10 of 23")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("11–20 of 23")).toBeInTheDocument();
    fireEvent.click(within(table).getByRole("button", { name: /Name/ }));
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "item 03" } });
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    fireEvent.click(within(table).getAllByRole("row")[1]!);
    expect(screen.getByRole("dialog")).toHaveTextContent("Detail for item 03");
  });
  it("shows empty and loading states", () => {
    const { rerender } = render(<DataTable label="T" rows={[]} rowKey={(r: Row) => r.id} columns={cols} empty="Nothing here" />);
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
    rerender(<DataTable label="T" rows={undefined} loading rowKey={(r: Row) => r.id} columns={cols} />);
    expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "true");
  });
});

describe("dashboard helpers", () => {
  it("toCsv quotes and neutralises formula cells", () => {
    expect(toCsv(["a", "b"], [["x,y", '=HYPERLINK("e")'], [1.5, null]])).toBe('a,b\r\n"x,y","\'=HYPERLINK(""e"")"\r\n1.5,');
  });
  it("money keeps precision for small spends", () => {
    expect(money(0)).toBe("$0.00");
    expect(money(0.0042)).toBe("$0.0042");
    expect(money(12.5)).toBe("$12.50");
  });
  it("delta colours by direction and intent", () => {
    const { container } = render(<><Delta now={2} prev={1} goodWhenUp={false} /><Delta now={2} prev={1} /></>);
    const [a, b] = Array.from(container.querySelectorAll(".delta"));
    expect(a).toHaveClass("delta-bad");
    expect(b).toHaveClass("delta-good");
  });
});
