import { useEffect, useState } from "react";
import { ArrowRight, Plus } from "lucide-react";
import type { PlaysetDiffResponse } from "../../api/types";

type DiffTab = "moved" | "added" | "removed" | "toggled";

interface CompareDiffSummaryProps {
  diff: PlaysetDiffResponse;
  loading: boolean;
  disabled?: boolean;
  onStageMod: (registryId: string) => void;
}

export function CompareDiffSummary({
  diff,
  loading,
  disabled = false,
  onStageMod,
}: CompareDiffSummaryProps) {
  const [activeTab, setActiveTab] = useState<DiffTab>(() => {
    if (diff.moved.length > 0) return "moved";
    if (diff.added.length > 0) return "added";
    if (diff.removed.length > 0) return "removed";
    if (diff.toggled.length > 0) return "toggled";
    return "moved";
  });

  useEffect(() => {
    const counts: Record<DiffTab, number> = {
      moved: diff.moved.length,
      added: diff.added.length,
      removed: diff.removed.length,
      toggled: diff.toggled.length,
    };
    if (counts[activeTab] > 0) return;
    if (counts.moved > 0) setActiveTab("moved");
    else if (counts.added > 0) setActiveTab("added");
    else if (counts.removed > 0) setActiveTab("removed");
    else if (counts.toggled > 0) setActiveTab("toggled");
  }, [diff, activeTab]);

  const tabs: Array<{ id: DiffTab; label: string; count: number }> = [
    { id: "moved", label: "Moved", count: diff.summary.moved },
    { id: "added", label: "Added", count: diff.summary.added },
    { id: "removed", label: "Removed", count: diff.summary.removed },
    { id: "toggled", label: "Toggled", count: diff.summary.toggled },
  ];

  return (
    <div data-testid="compare-diff-summary" className="flex min-h-0 flex-1 flex-col">
      {/* Live Left vs. Staged Right Header & 4 Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-950/40 px-5 py-2.5">
        <div className="flex flex-wrap items-center gap-1">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              aria-pressed={activeTab === tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                activeTab === tab.id
                  ? "bg-cyan-600/25 text-cyan-300 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              {tab.label}
              <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[10px]">
                {tab.count}
              </span>
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <span className="text-slate-400">
            Left (<span className="text-slate-200">{diff.left_label}</span>) vs. Staged Right (
            <span className="text-cyan-300">{diff.right_label}</span>)
          </span>
          <span className="font-mono text-slate-400">{diff.summary.unchanged} unchanged</span>
        </div>
      </div>

      {/* Tab Content */}
      <div className="flex-1 space-y-1.5 overflow-y-auto px-5 py-4">
        {loading ? (
          <div className="py-10 text-center text-xs text-slate-400">Comparing playsets...</div>
        ) : activeTab === "moved" ? (
          diff.moved.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">No position changes.</div>
          ) : (
            diff.moved.map((m) => (
              <div
                key={m.registry_id}
                className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-slate-100">{m.mod_name}</div>
                  <div className="truncate font-mono text-[11px] text-slate-500">
                    {m.registry_id}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                  <span className="text-slate-300">#{m.left_pos}</span>
                  <ArrowRight className="h-3 w-3 text-slate-500" />
                  <span className="text-cyan-300">#{m.right_pos}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 ${
                      m.delta < 0
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "bg-amber-500/15 text-amber-300"
                    }`}
                  >
                    {m.delta > 0 ? `+${m.delta}` : m.delta}
                  </span>
                </div>
              </div>
            ))
          )
        ) : activeTab === "added" ? (
          diff.added.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">No mods added.</div>
          ) : (
            diff.added.map((a) => (
              <div
                key={a.registry_id}
                className="flex items-center justify-between gap-3 rounded-lg border border-emerald-500/25 bg-emerald-950/20 px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-emerald-200">{a.mod_name}</div>
                  <div className="truncate font-mono text-[11px] text-slate-400">
                    {a.registry_id}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                  <span className="text-emerald-300">#{a.right_pos}</span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                    {a.enabled ? "enabled" : "disabled"}
                  </span>
                </div>
              </div>
            ))
          )
        ) : activeTab === "removed" ? (
          diff.removed.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">No mods removed.</div>
          ) : (
            diff.removed.map((r) => (
              <div
                key={r.registry_id}
                className="flex items-center justify-between gap-3 rounded-lg border border-rose-500/25 bg-rose-950/20 px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-rose-200">{r.mod_name}</div>
                  <div className="truncate font-mono text-[11px] text-slate-400">
                    {r.registry_id}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                  <span className="text-rose-300">was #{r.left_pos}</span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                    {r.enabled ? "enabled" : "disabled"}
                  </span>
                  <button
                    type="button"
                    disabled={disabled}
                    aria-label={`Stage ${r.mod_name} in Right`}
                    onClick={() => onStageMod(r.registry_id)}
                    className="inline-flex items-center gap-0.5 rounded border border-cyan-500/50 bg-cyan-500/15 px-2 py-0.5 font-sans text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-40"
                  >
                    <Plus className="h-3 w-3" /> Stage in Right
                  </button>
                </div>
              </div>
            ))
          )
        ) : diff.toggled.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-400">
            No enabled/disabled changes.
          </div>
        ) : (
          diff.toggled.map((t) => (
            <div
              key={t.registry_id}
              className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
            >
              <div className="min-w-0">
                <div className="truncate font-medium text-slate-100">{t.mod_name}</div>
                <div className="truncate font-mono text-[11px] text-slate-500">
                  {t.registry_id}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                <span className={t.left_enabled ? "text-emerald-300" : "text-slate-400"}>
                  {t.left_enabled ? "enabled" : "disabled"}
                </span>
                <ArrowRight className="h-3 w-3 text-slate-500" />
                <span className={t.right_enabled ? "text-emerald-300" : "text-rose-300"}>
                  {t.right_enabled ? "enabled" : "disabled"}
                </span>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
