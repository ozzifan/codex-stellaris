import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { ModalShell } from "../components/ModalShell";
import { ImportModal } from "../components/ImportModal";
import { ManualMergeModal } from "../components/ManualMergeModal";
import type { ConflictRecordDto, MergePreviewResponse } from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error { detail = ""; blockingRelpath = null; }
  return { ApiError, api: { getConflictMergePreview: vi.fn(), resolveConflictToPatch: vi.fn(), importJsonPlayset: vi.fn(), getParadoxPlaysets: vi.fn() } };
});

afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ""; });

const tab = (shift = false) => fireEvent.keyDown(document.activeElement ?? window, { key: "Tab", shiftKey: shift });

describe("ModalShell", () => {
  it("Tab / Shift+Tab wrap", () => {
    render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><button>A</button><button>B</button></ModalShell>);
    const a = screen.getByText("A"), b = screen.getByText("B");
    expect(document.activeElement).toBe(a);
    b.focus(); tab(); expect(document.activeElement).toBe(a);
    tab(true); expect(document.activeElement).toBe(b);
  });
  it("zero focusables keeps focus on panel", () => {
    render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><p>x</p></ModalShell>);
    const d = screen.getByRole("dialog");
    expect(document.activeElement).toBe(d);
    tab(); expect(document.activeElement).toBe(d);
  });
  it("disabled last button skipped; tabindex=-1 skipped", () => {
    render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><button>A</button><button>B</button><span tabIndex={-1}>S</span><button disabled>C</button></ModalShell>);
    screen.getByText("B").focus(); tab(); expect(document.activeElement).toBe(screen.getByText("A"));
  });
  it("hidden elements are skipped so Tab still wraps", () => {
    render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><button>A</button><button>B</button><input type="hidden" /><button hidden>H</button><div style={{ display: "none" }}><button>D</button></div></ModalShell>);
    screen.getByText("B").focus(); tab();
    expect(document.activeElement).toBe(screen.getByText("A"));
  });
  it("dynamic focusables picked up", () => {
    function T() { const [n, setN] = useState(1); return <ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><button onClick={() => setN(2)}>A</button>{n > 1 && <button>New</button>}</ModalShell>; }
    render(<T />);
    fireEvent.click(screen.getByText("A"));
    screen.getByText("New").focus(); tab(); expect(document.activeElement).toBe(screen.getByText("A"));
  });
  it("nested Escape closes only top", () => {
    const outer = vi.fn(); 
    function T() { const [open, setOpen] = useState(true); return (<>
      <ModalShell panelClassName="p" ariaLabel="outer" onClose={outer}><button>O</button></ModalShell>
      {open && <ModalShell panelClassName="p" ariaLabel="inner" onClose={() => setOpen(false)}><button>I</button></ModalShell>}
    </>); }
    render(<T />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "inner" })).toBeNull();
    expect(outer).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(outer).toHaveBeenCalledTimes(1);
  });
  it("nested: top closeDisabled blocks Escape for both", () => {
    const outer = vi.fn(), inner = vi.fn();
    render(<><ModalShell panelClassName="p" ariaLabel="o" onClose={outer}><button>O</button></ModalShell><ModalShell panelClassName="p" ariaLabel="i" closeDisabled onClose={inner}><button>I</button></ModalShell></>);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(outer).not.toHaveBeenCalled(); expect(inner).not.toHaveBeenCalled();
  });
  it("backdrop drag guard", () => {
    const c = vi.fn();
    render(<ModalShell panelClassName="p" ariaLabel="d" onClose={c}><button>A</button></ModalShell>);
    const bd = screen.getByRole("dialog").parentElement!;
    fireEvent.mouseDown(screen.getByText("A")); fireEvent.mouseUp(bd); fireEvent.click(bd);
    expect(c).not.toHaveBeenCalled();
    fireEvent.mouseDown(bd); fireEvent.mouseUp(bd); fireEvent.click(bd);
    expect(c).toHaveBeenCalledTimes(1);
  });
  it("focus restored after unmount", () => {
    const t = document.createElement("button"); document.body.appendChild(t); t.focus();
    const { unmount } = render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><button>A</button></ModalShell>);
    unmount(); expect(document.activeElement).toBe(t);
  });
  it("focus restore with autoFocus child (TopBar pattern)", () => {
    const t = document.createElement("button"); document.body.appendChild(t); t.focus();
    const { unmount } = render(<ModalShell panelClassName="p" ariaLabel="d" onClose={() => {}}><input autoFocus /><button>A</button></ModalShell>);
    unmount(); expect(document.activeElement).toBe(t);
  });
});

const conflict = { conflict_id: "c", tier: "object", scope: "mod_conflict", category: "events", key: "k", rule: "FIOS", resolution_reason: "", identical: false, winner_layer: 2, losing_layers: [1], timeline: [] } as unknown as ConflictRecordDto;
const unsupported = { conflict_id: "c", supported: false, reason: "no", mode: "2way", base_layer: null, left_layer: 1, right_layer: 2, header: "", footer: "", fields: [], summary: {}, default_merged_text: "", var_warnings: [] } as unknown as MergePreviewResponse;
const supported = { ...unsupported, supported: true, reason: null, header: "e = {", footer: "}", default_merged_text: "e = {\n  t = r\n}",
  fields: [{ key: "t", repeatable: false, required: false, status: "conflict", default_choice: "right", base_raw: null, left_raw: "t = l", right_raw: "t = r", both_raw: null, both_warning: null }] } as unknown as MergePreviewResponse;

function renderMerge(onClose = vi.fn(), onSaved = vi.fn()) {
  render(<ManualMergeModal open conflict={conflict} patchSlug="p" patchName="P" leftLabel="L" rightLabel="R" leftLayer={1} rightLayer={2} leftText="a = 1" rightText="a = 2" onClose={onClose} onSaved={onSaved} />);
  return onClose;
}

describe("ManualMergeModal dirty prompt", () => {
  it("no prompt when untouched (unsupported)", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(unsupported);
    const cs = vi.spyOn(window, "confirm");
    const oc = renderMerge();
    await screen.findByDisplayValue("a = 2");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cs).not.toHaveBeenCalled(); expect(oc).toHaveBeenCalled();
  });
  it("no prompt when untouched (supported)", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(supported);
    const cs = vi.spyOn(window, "confirm");
    const oc = renderMerge();
    await waitFor(() => expect(screen.getAllByText(/Agreed/).length).toBeGreaterThan(0));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cs).not.toHaveBeenCalled(); expect(oc).toHaveBeenCalled();
  });
  it("prompts on X, Cancel, backdrop when dirty", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(unsupported);
    const cs = vi.spyOn(window, "confirm").mockReturnValue(false);
    const oc = renderMerge();
    fireEvent.change(await screen.findByDisplayValue("a = 2"), { target: { value: "zzz" } });
    fireEvent.click(screen.getByTitle("Close manual merge"));
    fireEvent.click(screen.getByText("Cancel"));
    const bd = screen.getByRole("dialog").parentElement!;
    fireEvent.mouseDown(bd); fireEvent.click(bd);
    expect(cs).toHaveBeenCalledTimes(3); expect(oc).not.toHaveBeenCalled();
  });
  it("edit typed during preview loading then close", async () => {
    let resolve: (v: MergePreviewResponse) => void = () => {};
    vi.mocked(api.getConflictMergePreview).mockReturnValue(new Promise<MergePreviewResponse>((r) => (resolve = r)));
    const cs = vi.spyOn(window, "confirm").mockReturnValue(false);
    const oc = renderMerge();
    fireEvent.change(await screen.findByDisplayValue("a = 2"), { target: { value: "typed while loading" } });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cs).toHaveBeenCalledTimes(1); expect(oc).not.toHaveBeenCalled();
    await act(async () => resolve(supported));
    // The loaded preview must not overwrite what was typed.
    expect(screen.getByDisplayValue("typed while loading")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cs).toHaveBeenCalledTimes(2); expect(oc).not.toHaveBeenCalled();
  });
  it("seed-from button without edits (supported) does not prompt", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(supported);
    const cs = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderMerge();
    await waitFor(() => expect(screen.getAllByText(/Agreed/).length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("tab", { name: /Raw/i }));
    fireEvent.click(screen.getByText(/Right \(R\)/));
    fireEvent.click(screen.getByText(/Right \(R\)/));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cs).not.toHaveBeenCalled();
  });
  it("switching back to Smart after seeding restores the merged text", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(supported);
    const cs = vi.spyOn(window, "confirm");
    renderMerge();
    await waitFor(() => expect(screen.getAllByText(/Agreed/).length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("tab", { name: /Raw/i }));
    fireEvent.click(screen.getByText(/Left \(L\)/));
    expect(screen.getByDisplayValue("a = 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Smart/i }));
    fireEvent.click(screen.getByRole("tab", { name: /Raw/i }));
    expect(screen.queryByDisplayValue("a = 1")).toBeNull();
    expect(cs).not.toHaveBeenCalled();
  });
  it("seeding over typed edits asks first", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(unsupported);
    const cs = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderMerge();
    fireEvent.change(await screen.findByDisplayValue("a = 2"), { target: { value: "mine" } });
    fireEvent.click(screen.getByText(/Left \(L\)/));
    expect(cs).toHaveBeenCalledTimes(1);
    expect(screen.getByDisplayValue("mine")).toBeTruthy();
  });
  it("no prompt after successful save", async () => {
    vi.mocked(api.getConflictMergePreview).mockResolvedValue(unsupported);
    vi.mocked(api.resolveConflictToPatch).mockResolvedValue({} as Awaited<ReturnType<typeof api.resolveConflictToPatch>>);
    const cs = vi.spyOn(window, "confirm");
    const oc = renderMerge();
    fireEvent.change(await screen.findByDisplayValue("a = 2"), { target: { value: "zzz" } });
    fireEvent.click(screen.getByText("Save & Commit to Patch"));
    await waitFor(() => expect(oc).toHaveBeenCalledTimes(1));
    expect(cs).not.toHaveBeenCalled();
  });
});

describe("ImportModal JSON mode", () => {
  it("the typed name wins over the name in the JSON", async () => {
    vi.mocked(api.getParadoxPlaysets).mockResolvedValue({ sqlite_playsets: [], dlc_load_available: false });
    vi.mocked(api.importJsonPlayset).mockResolvedValue({ name: "Typed" } as never);
    render(<ImportModal open initialMode="json" onClose={() => {}} onImported={async () => {}} />);
    fireEvent.change(screen.getByPlaceholderText(/"game": "stellaris"/), {
      target: { value: '{"name": "From File", "mods": [{"steamId": "1"}]}' },
    });
    fireEvent.change(screen.getByPlaceholderText("Leave blank to use source name"), { target: { value: " Typed " } });
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    await waitFor(() => expect(api.importJsonPlayset).toHaveBeenCalledWith({
      data: { name: "Typed", mods: [{ steamId: "1" }] },
      activate: true,
    }));
  });
});
