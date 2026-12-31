import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { EntityInspectorDrawer } from "../components/EntityInspectorDrawer";
import type { CatalogEntityDetail, DisableModResult, PatchSummary } from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    detail = "";
  }
  return {
    ApiError,
    api: {
      getCatalogEntity: vi.fn(),
      createPatch: vi.fn(),
      sendCatalogEntityToPatch: vi.fn(),
    },
  };
});

function makePatch(slug: string, name: string): PatchSummary {
  return {
    slug,
    name,
    description: "",
    supported_version: "",
    tags: [],
    entry_count: 0,
    latest_sha: null,
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: `mod/codex_patch_${slug}.mod`,
  };
}

const sampleDetail: CatalogEntityDetail = {
  category: "common/technology",
  category_id: "technologies",
  object_id: "tech_lasers_2",
  name: "Blue Lasers",
  description: "Improved laser weaponry.",
  kind: "technology",
  rule: "LIOS",
  winner_layer: 0,
  winner_mod: "Vanilla",
  winner_registry_id: "vanilla",
  relpath: "common/technology/00_phys.txt",
  start_line: 10,
  end_line: 15,
  conflict_id: null,
  layer_count: 1,
  stats: { cost: 2000 },
  modifiers: [],
  raw_block: "tech_lasers_2 = { cost = 2000 }",
  timeline: [
    {
      layer_index: 0,
      mod_name: "Vanilla",
      registry_id: "vanilla",
      relpath: "common/technology/00_phys.txt",
      start_line: 10,
      end_line: 15,
    },
  ],
};

const target = { category: "common/technology", object_id: "tech_lasers_2" };

afterEach(() => {
  vi.clearAllMocks();
});

describe("EntityInspectorDrawer patch selection", () => {
  it("updates selection when the selected patch is removed and sends to the displayed patch", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);
    vi.mocked(api.sendCatalogEntityToPatch).mockResolvedValue({
      entry: { target_filename: "~zz_test.txt" },
      patch: {} as never,
    } as never);

    const onClose = vi.fn();
    const onSentToPatch = vi.fn().mockResolvedValue(undefined);

    const { rerender } = render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("bpvr-compat", "BPVR Compat")]}
        onClose={onClose}
        onSentToPatch={onSentToPatch}
      />,
    );

    const select = (await screen.findByRole("combobox")) as HTMLSelectElement;
    expect(select.value).toBe("bpvr-compat");

    rerender(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("compat-planetary-wonders", "Test Patch")]}
        onClose={onClose}
        onSentToPatch={onSentToPatch}
      />,
    );

    await waitFor(() => {
      expect(select.value).toBe("compat-planetary-wonders");
    });

    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));

    await waitFor(() => {
      expect(api.sendCatalogEntityToPatch).toHaveBeenCalledWith({
        slug: "compat-planetary-wonders",
        category: "common/technology",
        object_id: "tech_lasers_2",
        source_layer: 0,
      });
    });
  });

  it("says when an existing entry was replaced (SC-602)", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);
    vi.mocked(api.sendCatalogEntityToPatch).mockResolvedValue({
      entry: { target_filename: "~zz_test.txt" },
      patch: {} as never,
      replaced: true,
    } as never);
    const onSentToPatch = vi.fn().mockResolvedValue(undefined);
    render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("p", "P")]}
        onClose={vi.fn()}
        onSentToPatch={onSentToPatch}
      />,
    );
    await screen.findByRole("combobox");
    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));
    await waitFor(() =>
      expect(onSentToPatch).toHaveBeenCalledWith(
        expect.stringContaining('Replaced existing entry "tech_lasers_2"'),
      ),
    );
  });

  it("keeps a valid non-first selection when the patch list refreshes", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);

    const patchesInitial = [
      makePatch("first-patch", "First Patch"),
      makePatch("second-patch", "Second Patch"),
    ];

    const { rerender } = render(
      <EntityInspectorDrawer
        target={target}
        patches={patchesInitial}
        onClose={vi.fn()}
        onSentToPatch={vi.fn()}
      />,
    );

    const select = (await screen.findByRole("combobox")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "second-patch" } });
    expect(select.value).toBe("second-patch");

    rerender(
      <EntityInspectorDrawer
        target={target}
        patches={[
          makePatch("first-patch", "First Patch"),
          makePatch("second-patch", "Second Patch"),
          makePatch("third-patch", "Third Patch"),
        ]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(select.value).toBe("second-patch");
    });
  });

  it("disables Send to Patch when every patch is removed", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);

    const { rerender } = render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("only-patch", "Only Patch")]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn()}
      />,
    );

    const sendButton = await screen.findByRole("button", { name: /send to patch/i });
    expect(sendButton).not.toBeDisabled();

    rerender(
      <EntityInspectorDrawer
        target={target}
        patches={[]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(sendButton).toBeDisabled();
    });
  });

  it("keeps a newly created patch selected after the patch list refreshes", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);
    vi.mocked(api.createPatch).mockResolvedValue({
      meta: {
        slug: "fresh-patch",
        name: "Fresh Patch",
        description: "",
        supported_version: "",
        tags: [],
        created_at: "",
        updated_at: "",
      },
    } as never);
    vi.mocked(api.sendCatalogEntityToPatch).mockResolvedValue({
      entry: { target_filename: "~zz_test.txt" },
      patch: {} as never,
    } as never);

    const onSentToPatch = vi.fn().mockResolvedValue(undefined);
    const existing = makePatch("alpha-patch", "Alpha Patch");

    const { rerender } = render(
      <EntityInspectorDrawer
        target={target}
        patches={[existing]}
        onClose={vi.fn()}
        onSentToPatch={onSentToPatch}
      />,
    );

    await screen.findByRole("combobox");
    fireEvent.click(screen.getByRole("button", { name: /new patch/i }));
    fireEvent.change(screen.getByPlaceholderText(/new patch name/i), {
      target: { value: "Fresh Patch" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));

    await waitFor(() => {
      expect(api.createPatch).toHaveBeenCalledWith({ name: "Fresh Patch" });
      expect(api.sendCatalogEntityToPatch).toHaveBeenCalledWith({
        slug: "fresh-patch",
        category: "common/technology",
        object_id: "tech_lasers_2",
        source_layer: 0,
      });
    });

    // Parent refreshes patches asynchronously after onSentToPatch
    rerender(
      <EntityInspectorDrawer
        target={target}
        patches={[existing, makePatch("fresh-patch", "Fresh Patch")]}
        onClose={vi.fn()}
        onSentToPatch={onSentToPatch}
      />,
    );

    const select = (await screen.findByRole("combobox")) as HTMLSelectElement;
    await waitFor(() => {
      expect(select.value).toBe("fresh-patch");
    });
  });

  it("displays the newly created patch in the dropdown if sending fails before patches refresh", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);
    vi.mocked(api.createPatch).mockResolvedValue({
      meta: {
        slug: "fresh-patch",
        name: "Fresh Patch",
        description: "",
        supported_version: "",
        tags: [],
        created_at: "",
        updated_at: "",
      },
    } as never);
    vi.mocked(api.sendCatalogEntityToPatch)
      .mockRejectedValueOnce(new Error("Temporary failure"))
      .mockResolvedValueOnce({
        entry: { target_filename: "~zz_test.txt" },
        patch: {} as never,
      } as never);

    const existing = makePatch("alpha-patch", "Alpha Patch");
    render(
      <EntityInspectorDrawer
        target={target}
        patches={[existing]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn().mockResolvedValue(undefined)}
      />,
    );

    await screen.findByRole("combobox");
    fireEvent.click(screen.getByRole("button", { name: /new patch/i }));
    fireEvent.change(screen.getByPlaceholderText(/new patch name/i), {
      target: { value: "Fresh Patch" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));

    await screen.findByText(/failed to send entity to patch/i);

    const select = (await screen.findByRole("combobox")) as HTMLSelectElement;
    expect(select.value).toBe("fresh-patch");

    // Retrying sends to the displayed patch
    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));
    await waitFor(() => {
      expect(api.sendCatalogEntityToPatch).toHaveBeenLastCalledWith({
        slug: "fresh-patch",
        category: "common/technology",
        object_id: "tech_lasers_2",
        source_layer: 0,
      });
    });
  });
});

describe("EntityInspectorDrawer send failures (SC-603)", () => {
  it("offers every layer as a button (SC-610)", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue({
      ...sampleDetail,
      timeline: [
        ...sampleDetail.timeline,
        { ...sampleDetail.timeline[0], layer_index: 99, mod_name: "Other Layer" },
      ],
    });
    render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("p", "P")]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn().mockResolvedValue(undefined)}
      />,
    );
    const btn = await screen.findByRole("button", { name: "Other Layer" });
    expect(btn).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(btn);
    expect(btn).toHaveAttribute("aria-pressed", "true");
  });

  it.each(["MERGE", "DUPL", "REPLACE_PATH"])("disables sending with a reason for %s", async (rule) => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue({ ...sampleDetail, rule });
    render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("p", "P")]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn().mockResolvedValue(undefined)}
      />,
    );
    expect(await screen.findByRole("button", { name: /send to patch/i })).toBeDisabled();
    expect(screen.getByText(/cannot be patched one object at a time/i)).toBeInTheDocument();
  });

  it("refreshes the patch list when sending fails after creating the patch", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(sampleDetail);
    vi.mocked(api.createPatch).mockResolvedValue({ meta: { slug: "fresh" } } as never);
    vi.mocked(api.sendCatalogEntityToPatch).mockRejectedValueOnce(new Error("no"));
    const onPatchesChanged = vi.fn().mockResolvedValue(undefined);
    const onSentToPatch = vi.fn().mockResolvedValue(undefined);
    render(
      <EntityInspectorDrawer
        target={target}
        patches={[]}
        onClose={vi.fn()}
        onSentToPatch={onSentToPatch}
        onPatchesChanged={onPatchesChanged}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /new patch/i }));
    fireEvent.change(screen.getByPlaceholderText(/new patch name/i), { target: { value: "Fresh" } });
    fireEvent.click(screen.getByRole("button", { name: /send to patch/i }));
    await waitFor(() => expect(onPatchesChanged).toHaveBeenCalledTimes(1));
    expect(onSentToPatch).not.toHaveBeenCalled();
    expect(screen.getByText(/failed to send entity to patch/i)).toBeInTheDocument();
  });
});

describe("EntityInspectorDrawer inline Disable buttons", () => {
  const multiLayerDetail: CatalogEntityDetail = {
    ...sampleDetail,
    winner_layer: 2,
    winner_mod: "Beta Mod",
    winner_registry_id: "mod/ugc_202.mod",
    layer_count: 3,
    timeline: [
      {
        layer_index: 0,
        mod_name: "Vanilla",
        registry_id: "vanilla",
        relpath: "common/technology/00_phys.txt",
        start_line: 10,
        end_line: 15,
      },
      {
        layer_index: 1,
        mod_name: "Alpha Mod",
        registry_id: "mod/ugc_101.mod",
        relpath: "common/technology/01_alpha.txt",
        start_line: 1,
        end_line: 10,
      },
      {
        layer_index: 2,
        mod_name: "Beta Mod",
        registry_id: "mod/ugc_202.mod",
        relpath: "common/technology/99_beta.txt",
        start_line: 1,
        end_line: 10,
      },
    ],
  };

  it("never renders Disable on Vanilla (L0), stops propagation, locks Send to Patch while in flight, surfaces error, and closes on ok", async () => {
    vi.mocked(api.getCatalogEntity).mockResolvedValue(multiLayerDetail);
    let resolveFirst: (val: DisableModResult) => void = () => {};
    const onDisableMod = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<DisableModResult>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce({ ok: true });
    const onClose = vi.fn();

    render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("only-patch", "Only Patch")]}
        onClose={onClose}
        onSentToPatch={vi.fn()}
        enabledModIds={new Set(["vanilla", "mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const disableButtons = await screen.findAllByRole("button", { name: /^Disable$/i });
    expect(disableButtons).toHaveLength(2);
    expect(disableButtons[0]).toHaveAttribute("title", 'Disable "Alpha Mod" in active playset');
    expect(disableButtons[1]).toHaveAttribute("title", 'Disable "Beta Mod" in active playset');

    // Initial selected layer is winner (L2 - Beta Mod)
    const alphaRow = disableButtons[0].closest("div.cursor-pointer")!;
    const betaRow = disableButtons[1].closest("div.cursor-pointer")!;
    expect(betaRow).toHaveTextContent("Selected for Patch");

    // Clicking Disable on Alpha Mod must NOT switch selectedLayer away from Beta Mod
    fireEvent.click(disableButtons[0]);
    expect(onDisableMod).toHaveBeenCalledWith("mod/ugc_101.mod");
    expect(betaRow).toHaveTextContent("Selected for Patch");
    expect(alphaRow).not.toHaveTextContent("Selected for Patch");

    // Send to Patch controls and sibling Disable buttons are locked while in flight
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /send to patch/i })).toBeDisabled();
      expect(screen.getByRole("button", { name: /new patch/i })).toBeDisabled();
      expect(screen.getByRole("combobox")).toBeDisabled();
      for (const btn of disableButtons) {
        expect(btn).toBeDisabled();
      }
    });

    resolveFirst({ ok: false, error: "Could not disable Alpha Mod" });
    expect(await screen.findByText("Could not disable Alpha Mod")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();

    // Retry succeeds and closes drawer
    fireEvent.click(disableButtons[1]);
    await waitFor(() => {
      expect(onDisableMod).toHaveBeenLastCalledWith("mod/ugc_202.mod");
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("ignores a stale disable result after rerendering with a different target", async () => {
    const targetB = { category: "common/technology", object_id: "tech_shields_2" };
    vi.mocked(api.getCatalogEntity).mockImplementation(async (_cat, objId) => ({
      ...multiLayerDetail,
      object_id: objId,
      name: objId === "tech_shields_2" ? "Deflectors" : "Blue Lasers",
    }));

    let resolveDisable: (val: DisableModResult) => void = () => {};
    const onDisableMod = vi.fn(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveDisable = resolve;
        }),
    );
    const onClose = vi.fn();

    const { rerender } = render(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("only-patch", "Only Patch")]}
        onClose={onClose}
        onSentToPatch={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const disableButtons = await screen.findAllByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableButtons[0]);

    rerender(
      <EntityInspectorDrawer
        target={targetB}
        patches={[makePatch("only-patch", "Only Patch")]}
        onClose={onClose}
        onSentToPatch={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    expect(await screen.findByRole("heading", { name: "Deflectors" })).toBeInTheDocument();

    resolveDisable({ ok: true });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /^Disable$/i })[0]).not.toBeDisabled();
    });
    expect(onClose).not.toHaveBeenCalled();

    let resolveErr: (val: DisableModResult) => void = () => {};
    onDisableMod.mockImplementationOnce(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveErr = resolve;
        }),
    );
    fireEvent.click(screen.getAllByRole("button", { name: /^Disable$/i })[0]);
    rerender(
      <EntityInspectorDrawer
        target={target}
        patches={[makePatch("only-patch", "Only Patch")]}
        onClose={onClose}
        onSentToPatch={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );
    resolveErr({ ok: false, error: "Stale entity disable failure" });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /^Disable$/i })[0]).not.toBeDisabled();
    });
    expect(screen.queryByText("Stale entity disable failure")).not.toBeInTheDocument();
  });
});

describe("EntityInspectorDrawer FIOS_TRUNCATE handling", () => {
  it("derives badges from entry.status, counts distinct non-truncated layers, and blocks Send to Patch", async () => {
    const truncDetail: CatalogEntityDetail = {
      ...sampleDetail,
      category: "common/solar_system_initializers",
      category_id: "solar_system_initializers",
      object_id: "sys_sol",
      name: "Sol",
      rule: "FIOS_TRUNCATE",
      winner_layer: 1,
      winner_mod: "Winner Mod",
      winner_registry_id: "mod/win.mod",
      layer_count: 3,
      timeline: [
        {
          layer_index: 1,
          mod_name: "Winner Mod",
          registry_id: "mod/win.mod",
          relpath: "common/solar_system_initializers/00_a.txt",
          start_line: 1,
          end_line: 5,
          status: "winner",
        },
        {
          layer_index: 1,
          mod_name: "Winner Mod (Truncated Copy)",
          registry_id: "mod/win.mod",
          relpath: "common/solar_system_initializers/01_b.txt",
          start_line: 10,
          end_line: 14,
          status: "truncated",
        },
        {
          layer_index: 2,
          mod_name: "Other Mod",
          registry_id: "mod/other.mod",
          relpath: "common/solar_system_initializers/02_c.txt",
          start_line: 1,
          end_line: 5,
          status: "overridden",
        },
      ],
    };
    vi.mocked(api.getCatalogEntity).mockResolvedValue(truncDetail);

    render(
      <EntityInspectorDrawer
        target={{ category: "common/solar_system_initializers", object_id: "sys_sol" }}
        patches={[makePatch("p1", "Patch 1")]}
        onClose={vi.fn()}
        onSentToPatch={vi.fn()}
      />,
    );

    expect(await screen.findByText("2 layers")).toBeInTheDocument();
    expect(screen.getByText("Winner")).toBeInTheDocument();
    expect(screen.getByText("truncated")).toBeInTheDocument();
    expect(screen.getByText("Overridden")).toBeInTheDocument();

    const sendBtn = screen.getByRole("button", { name: /send to patch/i });
    expect(sendBtn).toBeDisabled();
    fireEvent.click(sendBtn);
    expect(api.sendCatalogEntityToPatch).not.toHaveBeenCalled();
    expect(screen.getByText(/~zz_restore\.txt/)).toBeInTheDocument();
  });
});
