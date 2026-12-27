import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ErrorBoundary } from "../components/ErrorBoundary";

it("shows the error text and a reload button when a child fails to render", () => {
  const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  const Broken = () => {
    throw new Error("bad playset row");
  };
  render(
    <ErrorBoundary>
      <Broken />
    </ErrorBoundary>,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("bad playset row");
  expect(screen.getByRole("button", { name: /reload/i })).toBeInTheDocument();
  errorSpy.mockRestore();
});
