import { useEffect, type DragEvent, type MutableRefObject } from "react";
import type { ModSummary } from "../../api/types";
import type { StageModEntry } from "../../utils/playsetStaging";

export const COMPARE_DRAG_MIME = "application/x-codex-compare-mods";

export interface CompareDragPayload {
  source: "left" | "right";
  mods: StageModEntry[];
  separatorIndex?: number;
}

const SEPARATOR_THEMES: Record<string, string> = {
  slate: "border-slate-500/60 bg-slate-800/70 text-slate-200",
  cyan: "border-cyan-500/50 bg-cyan-950/40 text-cyan-200",
  emerald: "border-emerald-500/50 bg-emerald-950/40 text-emerald-200",
  amber: "border-amber-500/50 bg-amber-950/40 text-amber-200",
  rose: "border-rose-500/50 bg-rose-950/40 text-rose-200",
  violet: "border-violet-500/50 bg-violet-950/40 text-violet-200",
};

export function getCompareSeparatorClasses(color: string | null | undefined): string {
  return SEPARATOR_THEMES[color ?? "cyan"] ?? SEPARATOR_THEMES.cyan;
}

export function resolveCompareModName(regId: string, mod: ModSummary | undefined): string {
  if (mod?.name) return mod.name;
  const ugcMatch = /^(?:mod\/)?ugc_(\d+)(?:\.mod)?$/i.exec(regId);
  return ugcMatch ? `Workshop #${ugcMatch[1]}` : regId;
}

export function resolveRowDropPosition(e: DragEvent<HTMLElement>): "before" | "after" {
  const rect = e.currentTarget.getBoundingClientRect();
  const rawY =
    typeof e.clientY === "number" ? e.clientY : (e.nativeEvent as MouseEvent | undefined)?.clientY;
  if (typeof rawY === "number") {
    if (rect.height > 0) return rawY > rect.top + rect.height / 2 ? "after" : "before";
    if (rawY > rect.top) return "after";
  }
  return "before";
}

export function readDragPayload(
  e: DragEvent<HTMLElement>,
  dragPayloadRef: MutableRefObject<CompareDragPayload | null>,
): CompareDragPayload | null {
  if (dragPayloadRef.current) return dragPayloadRef.current;
  try {
    const raw = e.dataTransfer?.getData(COMPARE_DRAG_MIME);
    if (raw) return JSON.parse(raw) as CompareDragPayload;
  } catch {
    /* ignore malformed drag payload */
  }
  return null;
}

export function useClearDraggingOnWindowEnd(
  draggingCount: number,
  setDraggingCount: (count: number) => void,
): void {
  useEffect(() => {
    if (draggingCount <= 0) return;
    const clear = () => setDraggingCount(0);
    window.addEventListener("drop", clear, true);
    window.addEventListener("dragend", clear, true);
    return () => {
      window.removeEventListener("drop", clear, true);
      window.removeEventListener("dragend", clear, true);
    };
  }, [draggingCount, setDraggingCount]);
}
