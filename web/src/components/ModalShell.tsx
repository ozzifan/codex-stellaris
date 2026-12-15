import { useEffect, useRef, useState, type ReactNode } from "react";

interface ModalShellProps {
  ariaLabel: string;
  variant?: "modal" | "drawer";
  onClose: () => void;
  closeDisabled?: boolean;
  backdropClassName?: string;
  panelClassName: string;
  children: ReactNode;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** True when the element (and every ancestor up to the panel) is rendered and not hidden. */
function isVisibleWithin(el: HTMLElement, panel: HTMLElement): boolean {
  let node: HTMLElement | null = el;
  while (node && node !== panel.parentElement) {
    if (node.hidden || node.getAttribute("aria-hidden") === "true" || node.hasAttribute("inert")) {
      return false;
    }
    const style = window.getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden") return false;
    node = node.parentElement;
  }
  return true;
}

function focusableElements(panel: HTMLElement): HTMLElement[] {
  return Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) =>
    isVisibleWithin(el, panel),
  );
}

export function ModalShell({
  ariaLabel,
  variant = "modal",
  onClose,
  closeDisabled = false,
  backdropClassName,
  panelClassName,
  children,
}: ModalShellProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const mouseDownOnBackdropRef = useRef(false);
  const onCloseRef = useRef(onClose);
  const closeDisabledRef = useRef(closeDisabled);
  // Captured during the first render, before children's autoFocus moves focus into the dialog,
  // so focus can return to the control that opened it.
  const [previouslyFocused] = useState<HTMLElement | null>(() =>
    typeof document !== "undefined" && document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null,
  );

  useEffect(() => {
    onCloseRef.current = onClose;
    closeDisabledRef.current = closeDisabled;
  }, [onClose, closeDisabled]);

  useEffect(() => {
    const panel = panelRef.current;
    if (panel && !panel.contains(document.activeElement)) {
      const firstFocusable = focusableElements(panel)[0];
      (firstFocusable ?? panel).focus();
    }

    const isTopmostModal = () => {
      const dialogs = document.querySelectorAll('[role="dialog"][aria-modal="true"]');
      return dialogs.length === 0 || dialogs[dialogs.length - 1] === panelRef.current;
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (!isTopmostModal()) return;
      if (e.key === "Escape") {
        if (e.isComposing) return;
        if (!closeDisabledRef.current) {
          e.stopPropagation();
          onCloseRef.current();
        }
        return;
      }
      if (e.key === "Tab" && panelRef.current) {
        const focusables = focusableElements(panelRef.current);
        if (focusables.length === 0) {
          e.preventDefault();
          panelRef.current.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey) {
          if (active === first || !panelRef.current.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (active === last || !panelRef.current.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      if (previouslyFocused && previouslyFocused.isConnected) {
        previouslyFocused.focus();
      }
    };
  }, [previouslyFocused]);

  const defaultBackdrop =
    variant === "drawer"
      ? "fixed inset-0 z-50 flex justify-end bg-slate-950/70 backdrop-blur-xs"
      : "fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs";

  return (
    <div
      className={backdropClassName ?? defaultBackdrop}
      onMouseDown={(e) => {
        mouseDownOnBackdropRef.current = e.target === e.currentTarget;
      }}
      onClick={(e) => {
        const startedOnBackdrop = mouseDownOnBackdropRef.current;
        mouseDownOnBackdropRef.current = false;
        if (startedOnBackdrop && e.target === e.currentTarget && !closeDisabled) {
          onClose();
        }
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        className={panelClassName}
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );
}
