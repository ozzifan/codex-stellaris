import { Component, type ReactNode } from "react";

/** Shows a render error instead of React's blank page. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: unknown }> {
  state: { error: unknown } = { error: null };

  static getDerivedStateFromError(error: unknown) {
    return { error: error ?? new Error("Unknown error") };
  }

  render() {
    const { error } = this.state;
    if (error === null) return this.props.children;
    return (
      <div role="alert" className="mx-auto mt-24 max-w-xl space-y-3 p-6 text-sm text-slate-200">
        <h1 className="text-base font-semibold">Codex hit an error and could not draw this page.</h1>
        <pre className="overflow-auto whitespace-pre-wrap rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
          {error instanceof Error ? error.message : String(error)}
        </pre>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs text-cyan-200 hover:bg-cyan-500/25"
        >
          Reload
        </button>
      </div>
    );
  }
}
