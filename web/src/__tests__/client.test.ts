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

  it("extracts detail.preview onto ApiError on 409 responses", async () => {
    const preview = { undone_by_link: true, undone_by_link_detail: "Blocked by link" };
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: { reason: "Link refused", preview } }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      }),
    ) as unknown as typeof fetch;

    await expect(
      api.reorderPlaysetRelative("main", {
        registry_id: "mod/a.mod",
        relation: "before",
        target_registry_id: "mod/b.mod",
        dry_run: false,
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      detail: "Link refused",
      preview,
    });
  });

  it("calls all 5 mod-records endpoints with encoded query strings and X-Codex-Request header", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ records: {}, warnings: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.getModRecords();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.createModLink("mod/a.mod", "mod/b.mod");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/links",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/a.mod",
          target_registry_id: "mod/b.mod",
        }),
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.deleteModLink("mod/a.mod", "mod/b.mod");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/links?registry_id=mod%2Fa.mod&target_registry_id=mod%2Fb.mod",
      expect.objectContaining({
        method: "DELETE",
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.markModLinkChecked("mod/a.mod", "mod/b.mod");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/links/mark-checked",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/a.mod",
          target_registry_id: "mod/b.mod",
        }),
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.updateModNotes("mod/a.mod", "hello notes");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/notes",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({
          registry_id: "mod/a.mod",
          notes: "hello notes",
        }),
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.createModLink("mod/a.mod", "mod/b.mod", {
      source: "steam",
      quote: "Load A after B.",
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/links",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/a.mod",
          target_registry_id: "mod/b.mod",
          source: "steam",
          quote: "Load A after B.",
        }),
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.getModSuggestions();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/suggestions",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.dismissModSuggestion("mod/a.mod", "mod/b.mod");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/suggestions/dismiss",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/a.mod",
          target_registry_id: "mod/b.mod",
        }),
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );
  });

  it("extracts detail.code and detail.old_commit onto ApiError", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            reason: "Stale error.log",
            code: "stale_error_log",
            old_commit: "abc1234",
          },
        }),
        {
          status: 409,
          headers: { "Content-Type": "application/json" },
        },
      ),
    ) as unknown as typeof fetch;

    await expect(api.pinErrorLogBaseline()).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      detail: "Stale error.log",
      code: "stale_error_log",
      oldCommit: "abc1234",
    } satisfies Partial<ApiError>);
  });

  it("sends force body only when pinErrorLogBaseline(true) is called", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ log_available: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.pinErrorLogBaseline();
    const defaultInit = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/validate/error-log/pin",
      expect.objectContaining({ method: "POST" }),
    );
    expect(defaultInit.body).toBeUndefined();

    await api.pinErrorLogBaseline(true);
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/validate/error-log/pin",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ force: true }),
      }),
    );
  });

  it("calls system version and update endpoints with expected methods and URLs", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({}), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.getSystemVersion();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/system/version",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.checkSystemUpdates();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/system/update/check",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.applySystemUpdate();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/system/update/apply",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );
  });

  it("calls all 7 frozen-mods and finalize endpoints with proper encoding and dry_run query", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({}), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.getFrozenMods();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/frozen-mods",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.setFrozenModsLocation("D:\\Frozen");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/frozen-mods/location",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ path: "D:\\Frozen" }),
      }),
    );

    await api.openFrozenModsFolder();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/frozen-mods/open",
      expect.objectContaining({ method: "POST" }),
    );

    await api.deleteFrozenMod("patch_my mod", "abc/def");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/frozen-mods/patch_my%20mod/abc%2Fdef",
      expect.objectContaining({ method: "DELETE" }),
    );

    await api.previewFinalizePlayset("main playset");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/playsets/main%20playset/finalize?dry_run=true",
      expect.objectContaining({ method: "POST" }),
    );

    await api.finalizePlayset("main playset");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/playsets/main%20playset/finalize",
      expect.objectContaining({ method: "POST" }),
    );

    await api.unfinalizePlayset("main playset");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/playsets/main%20playset/unfinalize",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
