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

    await api.unfinalizePlayset("main playset", true);
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/playsets/main%20playset/unfinalize?set_live=true",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("calls Q4b finalize progress, launch force, fork, upstream-checked, mod files, and whole-file patch endpoints", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.getFinalizeProgress();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/frozen-mods/progress",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.launchStellaris("steam", true);
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/launch",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "steam", force: true }),
      }),
    );

    await api.launchStellaris("direct");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/launch",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "direct" }),
      }),
    );

    await api.forkMod({
      registry_id: "mod/ugc_123.mod",
      custom_name: "My Fork",
      swap_in_active_playset: false,
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mods/fork",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/ugc_123.mod",
          custom_name: "My Fork",
          swap_in_active_playset: false,
        }),
      }),
    );

    await api.markUpstreamChecked("mod/my_fork.mod");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mod-records/mod%2Fmy_fork.mod/upstream-checked",
      expect.objectContaining({ method: "POST" }),
    );

    await api.getModFiles("mod/ugc_123.mod", "buildings", 200);
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/mods/files?registry_id=mod%2Fugc_123.mod&search=buildings&limit=200",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.createPatchEntryFromMod("my patch", {
      source_registry_id: "mod/ugc_123.mod",
      source_relpath: "common/buildings/00_b.txt",
      replace: true,
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/patches/my%20patch/entries/from-mod",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          source_registry_id: "mod/ugc_123.mod",
          source_relpath: "common/buildings/00_b.txt",
          replace: true,
        }),
      }),
    );
  });

  it("parses top-level code field on 409 entry_exists responses", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: "File already exists.",
          code: "entry_exists",
          existing_entry_id: "abc123",
        }),
        { status: 409, headers: { "Content-Type": "application/json" } },
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await expect(
      api.createPatchEntryFromMod("my_patch", {
        source_registry_id: "mod/ugc_1.mod",
        source_relpath: "common/a.txt",
      }),
    ).rejects.toMatchObject({
      status: 409,
      code: "entry_exists",
      detail: "File already exists.",
    });
  });

  it("calls all 9 Q6 pin-sources, upstream-diff, and external-patches endpoints with expected URL/verb/body", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await api.getPinSourcesPreview("my patch");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/patches/my%20patch/pin-sources/preview",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.pinPatchSources("my patch", {
      pins: [{ entry_id: "e1", mark_new_in_patch: true }],
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/patches/my%20patch/pin-sources",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ pins: [{ entry_id: "e1", mark_new_in_patch: true }] }),
      }),
    );

    await api.getNativeUpstreamDiff("my patch", "e/1");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/patches/my%20patch/entries/e%2F1/upstream-diff",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.listExternalPatches();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.createExternalPatch({
      registry_id: "mod/ext.mod",
      name: "Ext",
      entries: [
        {
          entry_id: "abc1234567890123",
          tier: "file",
          category: "common/buildings",
          key: "common/buildings/a.txt",
          rule: "LOAD_ORDER",
          source_registry_id: "vanilla",
          source_relpath: "common/buildings/a.txt",
        },
      ],
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          registry_id: "mod/ext.mod",
          name: "Ext",
          entries: [
            {
              entry_id: "abc1234567890123",
              tier: "file",
              category: "common/buildings",
              key: "common/buildings/a.txt",
              rule: "LOAD_ORDER",
              source_registry_id: "vanilla",
              source_relpath: "common/buildings/a.txt",
            },
          ],
        }),
      }),
    );

    await api.pinExternalPatch("my ext", {
      entries: [{ entry_id: "abc1234567890123", source_registry_id: "vanilla" }],
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches/my%20ext/pin",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          entries: [{ entry_id: "abc1234567890123", source_registry_id: "vanilla" }],
        }),
      }),
    );

    await api.getExternalUpstreamDiff("my ext", "e/1");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches/my%20ext/entries/e%2F1/upstream-diff",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Codex-Request": "1" }),
      }),
    );

    await api.deleteExternalPatch("my ext");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches/my%20ext",
      expect.objectContaining({ method: "DELETE" }),
    );

    await api.resetExternalPatches();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/external-patches/reset",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
