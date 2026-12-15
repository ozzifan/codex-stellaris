import { useEffect, type ReactNode } from "react";

interface ModalShellProps {
  ariaLabel: string;
  variant?: "modal" | "drawer";
  onClose: () => void;
  closeDisabled?: boolean;
  backdropClassName?: string;
  panelClassName: string;
  children: ReactNode;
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
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !closeDisabled) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, closeDisabled]);

  const defaultBackdrop =
    variant === "drawer"
      ? "fixed inset-0 z-50 flex justify-end bg-slate-950/70 backdrop-blur-xs"
      : "fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs";

  return (
    <div
      className={backdropClassName ?? defaultBackdrop}
      onClick={(e) => {
        if (e.target === e.currentTarget && !closeDisabled) {
          onClose();
        }
      }}
    >
      <div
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
