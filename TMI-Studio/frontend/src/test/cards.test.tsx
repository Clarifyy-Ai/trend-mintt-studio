import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApprovalCard, MediaCard, SecretCard } from "../components/cards";
import { useUi } from "../state/ui";

const SECRET = "sk-live-SUPERSECRET-1234567890";

describe("SecretCard", () => {
  it("posts the value once, clears the input, and never stores or logs it", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => undefined));
    const onDecide = vi.fn(async () => undefined);
    const { container } = render(<SecretCard keyName="OPENAI_API_KEY" onDecide={onDecide} />);
    const input = screen.getByLabelText(/Value for OPENAI_API_KEY/) as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.autocomplete).toBe("new-password");

    await userEvent.type(input, SECRET);
    await userEvent.click(screen.getByRole("button", { name: "Save key" }));

    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith("approve", SECRET);
    expect(input.value).toBe("");
    expect(container.innerHTML).not.toContain(SECRET);
    expect(JSON.stringify(useUi.getState())).not.toContain(SECRET);
    for (const spy of spies) {
      for (const call of spy.mock.calls) expect(JSON.stringify(call)).not.toContain(SECRET);
      spy.mockRestore();
    }
  });

  it("requires a value and skip sends deny without a value", async () => {
    const onDecide = vi.fn(async () => undefined);
    render(<SecretCard keyName="GEMINI_API_KEY" onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Save key" }));
    expect(onDecide).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a value first.");
    await userEvent.type(screen.getByLabelText(/Value for/), "abc");
    await userEvent.click(screen.getByRole("button", { name: "Skip" }));
    expect(onDecide).toHaveBeenCalledWith("deny");
    expect((screen.getByLabelText(/Value for/) as HTMLInputElement).value).toBe("");
  });

  it("does not echo the secret in a server error message", async () => {
    const onDecide = vi.fn(async () => { throw new Error("Invalid key format"); });
    const { container } = render(<SecretCard keyName="K" onDecide={onDecide} />);
    await userEvent.type(screen.getByLabelText(/Value for/), SECRET);
    await userEvent.click(screen.getByRole("button", { name: "Save key" }));
    expect(await screen.findByText("Invalid key format")).toBeInTheDocument();
    expect(container.innerHTML).not.toContain(SECRET);
  });
});

describe("ApprovalCard", () => {
  it("shows ₹ and $ and calls onDecide", async () => {
    const onDecide = vi.fn(async () => undefined);
    render(<ApprovalCard approval={{ id: "a1", kind: "spend", provider: "openai", operation: "image", amount_usd: 0.04, amount_inr: 3.4, status: "pending" }} onDecide={onDecide} remainingUsd={4.5} />);
    expect(screen.getByText("₹3.40")).toBeInTheDocument();
    expect(screen.getByText(/\$0\.0400/)).toBeInTheDocument();
    expect(screen.getByText(/Budget left: \$4\.50/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledWith("approve");
  });
});

describe("MediaCard", () => {
  it("renders images and videos and drops unsafe URLs", () => {
    const { container } = render(<MediaCard urls={["episodes/a.png", "/media/b.mp4", "javascript:alert(1)"]} />);
    expect(container.querySelector("img")?.getAttribute("src")).toBe("/media/episodes/a.png");
    expect(container.querySelector("video")?.getAttribute("src")).toBe("/media/b.mp4");
    expect(container.innerHTML).not.toContain("javascript:");
  });
});
