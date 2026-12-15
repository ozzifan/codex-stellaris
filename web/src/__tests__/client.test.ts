import { describe, expect, it, vi, afterEach } from "vitest";
import { api, ApiError } from "../api/client";

describe("api client error handling (M7)", () => {
  const origFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = origFetch;
    vi.restoreAllMocks();
  });

  it("preserves non-JSON text error bodies instead of losing the stream", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response("Internal Server Error", {
        status: 500,
        headers: { "Content-Type": "text/plain" },
      }),
    ) as unknown as typeof fetch;

    await expect(api.getStatus()).rejects.toMatchObject({
      name: "ApiError",
      status: 500,
      detail: "Internal Server Error",
    } satisfies Partial<ApiError>);
  });

  it("formats FastAPI 422 validation error arrays cleanly", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: [{ loc: ["body", "name"], msg: "Field required", type: "missing" }],
        }),
        {
          status: 422,
          headers: { "Content-Type": "application/json" },
        },
      ),
    ) as unknown as typeof fetch;

    await expect(api.getStatus()).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      detail: "body.name: Field required",
    } satisfies Partial<ApiError>);
  });
});
