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

  it("syncWorkshop posts to /api/steam/sync-workshop with X-Codex-Request header", async () => {
    const payload = {
      created: ["mod/ugc_555.mod"],
      updated: [],
      pruned: [],
      unchanged_count: 3,
      metadata_drift: [],
      skipped_non_mods: [],
      warnings: [],
      synced_at: "2026-12-18T12:00:00Z",
      reindexed: true,
      refreshed_steam_count: 4,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const res = await api.syncWorkshop();
    expect(res).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/steam/sync-workshop",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          "X-Codex-Request": "1",
        }),
      }),
    );
  });
});
