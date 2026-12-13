import type {
  ApplyPlaysetResponse,
  ConflictDiffResponse,
  ConflictListResponse,
  ExportPlaysetResponse,
  ImportCollectionResponse,
  ModDetail,
  ModSummary,
  ParadoxPlaysetsResponse,
  ParadoxStatus,
  PlaysetDetail,
  PlaysetItemDto,
  PlaysetListResponse,
  StatusResponse,
  SteamRefreshResponse,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data?.detail) {
        detail = data.detail;
      }
    } catch {
      const text = await res.text().catch(() => "");
      if (text) detail = text;
    }
    throw new ApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export const api = {
  getStatus(): Promise<StatusResponse> {
    return requestJson<StatusResponse>("/api/status");
  },

  getParadoxStatus(): Promise<ParadoxStatus> {
    return requestJson<ParadoxStatus>("/api/system/paradox-status");
  },

  reindex(full = false): Promise<StatusResponse> {
    return requestJson<StatusResponse>(`/api/reindex?full=${full ? "true" : "false"}`, {
      method: "POST",
    });
  },

  launchStellaris(mode: "steam" | "direct"): Promise<{ status: string; mode: string }> {
    return requestJson<{ status: string; mode: string }>("/api/launch", {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
  },

  listPlaysets(): Promise<PlaysetListResponse> {
    return requestJson<PlaysetListResponse>("/api/playsets");
  },

  getPlayset(slug: string): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>(`/api/playsets/${encodeURIComponent(slug)}`);
  },

  createPlayset(payload: {
    name: string;
    slug?: string;
    clone_from?: string;
  }): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>("/api/playsets", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updatePlayset(
    slug: string,
    payload: { name?: string; items?: PlaysetItemDto[] },
  ): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>(`/api/playsets/${encodeURIComponent(slug)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  deletePlayset(slug: string): Promise<{ deleted: string; active_slug: string | null }> {
    return requestJson<{ deleted: string; active_slug: string | null }>(
      `/api/playsets/${encodeURIComponent(slug)}`,
      { method: "DELETE" },
    );
  },

  activatePlayset(slug: string): Promise<{ active_slug: string; name: string }> {
    return requestJson<{ active_slug: string; name: string }>(
      `/api/playsets/${encodeURIComponent(slug)}/activate`,
      { method: "POST" },
    );
  },

  exportPlaysetJson(slug: string): Promise<ExportPlaysetResponse> {
    return requestJson<ExportPlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/export/json`,
    );
  },

  applyPlayset(slug: string): Promise<ApplyPlaysetResponse> {
    return requestJson<ApplyPlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/apply`,
      { method: "POST" },
    );
  },

  getParadoxPlaysets(): Promise<ParadoxPlaysetsResponse> {
    return requestJson<ParadoxPlaysetsResponse>("/api/playsets/paradox");
  },

  importParadoxPlayset(payload: {
    source: "sqlite" | "dlc_load";
    playset_id?: string;
    name?: string;
    slug?: string;
    activate?: boolean;
  }): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>("/api/playsets/import/paradox", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  importCollection(payload: {
    collection: string;
    name?: string;
    slug?: string;
    activate?: boolean;
  }): Promise<ImportCollectionResponse> {
    return requestJson<ImportCollectionResponse>("/api/playsets/import/collection", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  importJsonPlayset(payload: {
    data: Record<string, unknown>;
    slug?: string;
    activate?: boolean;
  }): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>("/api/playsets/import/json", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listMods(): Promise<{ mods: ModSummary[] }> {
    return requestJson<{ mods: ModSummary[] }>("/api/mods");
  },

  getModDetail(registryId: string): Promise<ModDetail> {
    const qs = new URLSearchParams({ registry_id: registryId });
    return requestJson<ModDetail>(`/api/mods/detail?${qs.toString()}`);
  },

  refreshSteam(): Promise<SteamRefreshResponse> {
    return requestJson<SteamRefreshResponse>("/api/steam/refresh", {
      method: "POST",
    });
  },

  listConflicts(params: {
    scope?: string;
    tier?: string;
    rule?: string;
    category?: string;
    mod?: string;
    search?: string;
    hide_identical?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<ConflictListResponse> {
    const qs = new URLSearchParams();
    if (params.scope) qs.set("scope", params.scope);
    if (params.tier) qs.set("tier", params.tier);
    if (params.rule) qs.set("rule", params.rule);
    if (params.category) qs.set("category", params.category);
    if (params.mod) qs.set("mod", params.mod);
    if (params.search) qs.set("search", params.search);
    if (params.hide_identical !== undefined) {
      qs.set("hide_identical", params.hide_identical ? "true" : "false");
    }
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.offset !== undefined) qs.set("offset", String(params.offset));
    return requestJson<ConflictListResponse>(`/api/conflicts?${qs.toString()}`);
  },

  getConflictDiff(
    conflictId: string,
    leftLayer: number,
    rightLayer: number,
  ): Promise<ConflictDiffResponse> {
    const qs = new URLSearchParams({
      left_layer: String(leftLayer),
      right_layer: String(rightLayer),
    });
    return requestJson<ConflictDiffResponse>(
      `/api/conflicts/${encodeURIComponent(conflictId)}/diff?${qs.toString()}`,
    );
  },
};
