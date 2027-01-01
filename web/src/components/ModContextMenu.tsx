import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ArrowDownToLine,
  ArrowUpToLine,
  Copy,
  ExternalLink,
  Eye,
  FolderSymlink,
  Globe,
  Link2,
  Power,
  RefreshCw,
  Swords,
  Trash2,
} from "lucide-react";
import type { ModSummary } from "../api/types";
import {
  resolveSteamWorkshopId,
  steamClientLinkHandlers,
  steamClientWorkshopUrl,
  steamWebWorkshopUrl,
} from "../utils/steamUrl";

const VIEWPORT_MARGIN = 8;

async function copyTextSafe(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to execCommand fallback
  }
  try {
    if (typeof document !== "undefined" && typeof document.execCommand === "function") {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.setAttribute("readonly", "");
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      const ok = document.execCommand("copy");
      textarea.remove();
      if (ok) return true;
    }
  } catch {
    // Clipboard unavailable
  }
  return false;
}

export interface ModContextMenuProps {
  anchor: { x: number; y: number };
  registryId: string;
  mod: ModSummary | undefined;
  enabled: boolean;
  index: number;
  itemsLength: number;
  separatorsCount: number;
  targetSepTitle: string | null;
  busyAction: string | null;
  blockedApply: boolean;
  finalized?: boolean;
  canSyncWorkshop: boolean;
  canViewConflicts: boolean;
  hideViewConflicts?: boolean;
  returnFocusTo: HTMLElement | null;
  onClose: () => void;
  onSteamOpenError?: (detail: string) => void;
  onCopyWorkshopId: (workshopId: string, ok: boolean) => void;
  onSyncWorkshop: () => void;
  onToggleEnabled: () => void;
  onInspectMod: () => void;
  onViewConflicts: () => void;
  onMoveToTop: () => void;
  onMoveToBottom: () => void;
  onSendToTargetSection: () => void;
  onPickSection: () => void;
  onPickLoadAfter?: () => void;
  onPickLoadBefore?: () => void;
  onRemoveFromPlayset: () => void;
}

const ITEM_CLASS =
  "flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-xs text-slate-200 transition hover:bg-slate-800 hover:text-cyan-200 focus:bg-slate-800 focus:text-cyan-200 focus:outline-none";
const DISABLED_CLASS =
  "flex w-full cursor-not-allowed items-center gap-2 rounded px-2.5 py-1.5 text-left text-xs text-slate-500 opacity-50";
const DANGER_CLASS =
  "flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-xs text-rose-300 transition hover:bg-rose-950/60 hover:text-rose-200 focus:bg-rose-950/60 focus:text-rose-200 focus:outline-none";

export function ModContextMenu({
  anchor,
  registryId,
  mod,
  enabled,
  index,
  itemsLength,
  separatorsCount,
  targetSepTitle,
  busyAction,
  blockedApply,
  finalized = false,
  canSyncWorkshop,
  canViewConflicts,
  hideViewConflicts = false,
  returnFocusTo,
  onClose,
  onSteamOpenError,
  onCopyWorkshopId,
  onSyncWorkshop,
  onToggleEnabled,
  onInspectMod,
  onViewConflicts,
  onMoveToTop,
  onMoveToBottom,
  onSendToTargetSection,
  onPickSection,
  onPickLoadAfter,
  onPickLoadBefore,
  onRemoveFromPlayset,
}: ModContextMenuProps) {
  const menuRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  const returnFocusRef = useRef(returnFocusTo);
  const registryIdRef = useRef(registryId);
  const [position, setPosition] = useState<{ left: number; top: number }>({
    left: anchor.x,
    top: anchor.y,
  });

  useEffect(() => {
    onCloseRef.current = onClose;
    returnFocusRef.current = returnFocusTo;
    registryIdRef.current = registryId;
  }, [onClose, returnFocusTo, registryId]);

  const restoreFocus = () => {
    const el = returnFocusRef.current;
    if (el && el.isConnected) {
      el.focus();
    }
    // Move/section actions re-render the list and can replace the row element
    // that held focus. Once React has re-rendered, fall back to the same mod's row.
    const targetId = registryIdRef.current;
    window.setTimeout(() => {
      const current = returnFocusRef.current;
      if (current && current.isConnected) return;
      const rows = document.querySelectorAll<HTMLElement>("[data-mod-row-id]");
      for (const row of Array.from(rows)) {
        if (row.dataset.modRowId === targetId) {
          row.focus();
          return;
        }
      }
    }, 0);
  };

  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!menu) return;
    const rect = menu.getBoundingClientRect();
    const width = rect.width || menu.offsetWidth;
    const height = rect.height || menu.offsetHeight;
    const maxLeft = Math.max(VIEWPORT_MARGIN, window.innerWidth - width - VIEWPORT_MARGIN);
    const maxTop = Math.max(VIEWPORT_MARGIN, window.innerHeight - height - VIEWPORT_MARGIN);
    setPosition({
      left: Math.min(Math.max(VIEWPORT_MARGIN, anchor.x), maxLeft),
      top: Math.min(Math.max(VIEWPORT_MARGIN, anchor.y), maxTop),
    });
  }, [anchor.x, anchor.y]);

  useEffect(() => {
    const menu = menuRef.current;
    if (!menu) return;
    const firstEnabled = menu.querySelector<HTMLElement>(
      '[role="menuitem"]:not([disabled]):not([aria-disabled="true"])',
    );
    (firstEnabled ?? menu).focus();
  }, [registryId, index]);

  useEffect(() => {
    const getEnabledItems = (): HTMLElement[] => {
      if (!menuRef.current) return [];
      return Array.from(
        menuRef.current.querySelectorAll<HTMLElement>(
          '[role="menuitem"]:not([disabled]):not([aria-disabled="true"])',
        ),
      );
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Tab") {
        // Standard menu behaviour: Tab closes the menu and continues from the row.
        onCloseRef.current();
        restoreFocus();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        restoreFocus();
        return;
      }

      if (
        e.key !== "ArrowDown" &&
        e.key !== "ArrowUp" &&
        e.key !== "Home" &&
        e.key !== "End"
      ) {
        return;
      }

      const items = getEnabledItems();
      if (items.length === 0) return;
      e.preventDefault();

      const activeIdx = items.indexOf(document.activeElement as HTMLElement);
      if (e.key === "Home") {
        items[0].focus();
      } else if (e.key === "End") {
        items[items.length - 1].focus();
      } else if (e.key === "ArrowDown") {
        const nextIdx = activeIdx < 0 ? 0 : (activeIdx + 1) % items.length;
        items[nextIdx].focus();
      } else if (e.key === "ArrowUp") {
        const prevIdx = activeIdx <= 0 ? items.length - 1 : activeIdx - 1;
        items[prevIdx].focus();
      }
    };

    const onPointerDown = (e: PointerEvent) => {
      if (menuRef.current && e.target instanceof Node && !menuRef.current.contains(e.target)) {
        onCloseRef.current();
      }
    };

    const onResize = () => {
      onCloseRef.current();
    };

    const onScroll = (e: Event) => {
      if (menuRef.current && e.target instanceof Node && menuRef.current.contains(e.target)) {
        return;
      }
      onCloseRef.current();
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);

    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, []);

  const workshopId = resolveSteamWorkshopId(registryId, mod);
  const lockedTitle = finalized ? "Un-finalize playset to edit" : undefined;
  const syncDisabled = !canSyncWorkshop || busyAction !== null || blockedApply;
  const viewConflictsDisabled = !mod || !canViewConflicts;
  const moveTopDisabled = finalized || index <= 0;
  const moveBottomDisabled = finalized || index >= itemsLength - 1;

  const menuContent = (
    <div
      ref={menuRef}
      role="menu"
      aria-label={`Actions for ${mod?.name ?? registryId}`}
      tabIndex={-1}
      style={{ left: `${position.left}px`, top: `${position.top}px` }}
      className="fixed z-50 w-64 rounded-lg border border-slate-700 bg-slate-900 p-1.5 shadow-2xl ring-1 ring-slate-950/60 focus:outline-none"
    >
      <div className="truncate border-b border-slate-800 px-2.5 py-1.5 text-[11px] font-medium text-slate-400">
        {mod?.name ?? registryId}
      </div>

      <div className="mt-1 space-y-0.5">
        {workshopId ? (
          <a
            role="menuitem"
            href={steamClientWorkshopUrl(workshopId)}
            {...steamClientLinkHandlers(workshopId, onSteamOpenError, onClose)}
            className={ITEM_CLASS}
          >
            <ExternalLink className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span>Open in Steam</span>
          </a>
        ) : (
          <button
            type="button"
            role="menuitem"
            disabled
            aria-disabled="true"
            className={DISABLED_CLASS}
          >
            <ExternalLink className="h-3.5 w-3.5 shrink-0" />
            <span>Open in Steam</span>
          </button>
        )}

        {workshopId ? (
          <a
            role="menuitem"
            href={steamWebWorkshopUrl(workshopId)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={() => onClose()}
            className={ITEM_CLASS}
          >
            <Globe className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span>Open in Browser</span>
          </a>
        ) : (
          <button
            type="button"
            role="menuitem"
            disabled
            aria-disabled="true"
            className={DISABLED_CLASS}
          >
            <Globe className="h-3.5 w-3.5 shrink-0" />
            <span>Open in Browser</span>
          </button>
        )}

        <button
          type="button"
          role="menuitem"
          disabled={!workshopId}
          aria-disabled={!workshopId}
          onClick={() => {
            if (!workshopId) return;
            void copyTextSafe(workshopId).then((ok) => {
              onCopyWorkshopId(workshopId, ok);
            });
            onClose();
            restoreFocus();
          }}
          className={workshopId ? ITEM_CLASS : DISABLED_CLASS}
        >
          <Copy className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span>Copy Workshop ID</span>
        </button>

        <button
          type="button"
          role="menuitem"
          disabled={syncDisabled}
          aria-disabled={syncDisabled}
          title={
            blockedApply
              ? "Close Stellaris and Paradox Launcher before syncing Workshop descriptors"
              : undefined
          }
          onClick={() => {
            if (syncDisabled) return;
            onClose();
            onSyncWorkshop();
            restoreFocus();
          }}
          className={syncDisabled ? DISABLED_CLASS : ITEM_CLASS}
        >
          <RefreshCw className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
          <span>Sync All Workshop Mods</span>
        </button>

        <div role="separator" className="my-1 border-t border-slate-800" />

        <button
          type="button"
          role="menuitem"
          disabled={finalized}
          aria-disabled={finalized}
          title={lockedTitle}
          onClick={() => {
            if (finalized) return;
            onClose();
            onToggleEnabled();
            restoreFocus();
          }}
          className={finalized ? DISABLED_CLASS : ITEM_CLASS}
        >
          <Power className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span>{enabled ? "Disable Mod" : "Enable Mod"}</span>
        </button>

        <button
          type="button"
          role="menuitem"
          onClick={() => {
            onClose();
            onInspectMod();
          }}
          className={ITEM_CLASS}
        >
          <Eye className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span>Inspect Mod Details</span>
        </button>

        {!hideViewConflicts && (
          <button
            type="button"
            role="menuitem"
            disabled={viewConflictsDisabled}
            aria-disabled={viewConflictsDisabled}
            onClick={() => {
              if (viewConflictsDisabled) return;
              onClose();
              onViewConflicts();
            }}
            className={viewConflictsDisabled ? DISABLED_CLASS : ITEM_CLASS}
          >
            <Swords className="h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>View Mod Conflicts</span>
          </button>
        )}

        {onPickLoadAfter && (
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              onClose();
              onPickLoadAfter();
            }}
            className={ITEM_CLASS}
          >
            <Link2 className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span>Always load after...</span>
          </button>
        )}

        {onPickLoadBefore && (
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              onClose();
              onPickLoadBefore();
            }}
            className={ITEM_CLASS}
          >
            <Link2 className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span>Always load before...</span>
          </button>
        )}

        <div role="separator" className="my-1 border-t border-slate-800" />

        <button
          type="button"
          role="menuitem"
          disabled={moveTopDisabled}
          aria-disabled={moveTopDisabled}
          title={lockedTitle}
          onClick={() => {
            if (moveTopDisabled) return;
            onClose();
            onMoveToTop();
            restoreFocus();
          }}
          className={moveTopDisabled ? DISABLED_CLASS : ITEM_CLASS}
        >
          <ArrowUpToLine className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span>Move to Top</span>
        </button>

        <button
          type="button"
          role="menuitem"
          disabled={moveBottomDisabled}
          aria-disabled={moveBottomDisabled}
          title={lockedTitle}
          onClick={() => {
            if (moveBottomDisabled) return;
            onClose();
            onMoveToBottom();
            restoreFocus();
          }}
          className={moveBottomDisabled ? DISABLED_CLASS : ITEM_CLASS}
        >
          <ArrowDownToLine className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span>Move to Bottom</span>
        </button>

        {separatorsCount > 0 && targetSepTitle !== null && (
          <button
            type="button"
            role="menuitem"
            disabled={finalized}
            aria-disabled={finalized}
            title={lockedTitle}
            onClick={() => {
              if (finalized) return;
              onClose();
              onSendToTargetSection();
              restoreFocus();
            }}
            className={finalized ? DISABLED_CLASS : ITEM_CLASS}
          >
            <FolderSymlink className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span className="truncate">{`Send to "${targetSepTitle}"`}</span>
          </button>
        )}

        {separatorsCount > 0 && (
          <button
            type="button"
            role="menuitem"
            disabled={finalized}
            aria-disabled={finalized}
            title={lockedTitle}
            onClick={() => {
              if (finalized) return;
              onClose();
              onPickSection();
            }}
            className={finalized ? DISABLED_CLASS : ITEM_CLASS}
          >
            <FolderSymlink className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <span>Move to Section…</span>
          </button>
        )}

        <div role="separator" className="my-1 border-t border-slate-800" />

        <button
          type="button"
          role="menuitem"
          disabled={finalized}
          aria-disabled={finalized}
          title={lockedTitle}
          onClick={() => {
            if (finalized) return;
            onClose();
            onRemoveFromPlayset();
          }}
          className={finalized ? DISABLED_CLASS : DANGER_CLASS}
        >
          <Trash2 className="h-3.5 w-3.5 shrink-0" />
          <span>Remove from Playset</span>
        </button>
      </div>
    </div>
  );

  if (typeof document !== "undefined") {
    return createPortal(menuContent, document.body);
  }
  return menuContent;
}
