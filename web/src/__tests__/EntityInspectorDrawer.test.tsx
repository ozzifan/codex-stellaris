import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { EntityInspectorDrawer } from "../components/EntityInspectorDrawer";
import type { CatalogEntityDetail, PatchSummary } from "../api/types";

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
