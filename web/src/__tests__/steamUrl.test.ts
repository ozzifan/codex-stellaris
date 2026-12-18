import { describe, expect, it } from "vitest";
import {
  resolveSteamWorkshopId,
  steamClientWorkshopUrl,
  steamWebWorkshopUrl,
} from "../utils/steamUrl";

describe("steamUrl utilities", () => {
  it("resolves Workshop ID with remote_file_id -> steam.publishedfileid -> ugc_<id>.mod precedence", () => {
    expect(
      resolveSteamWorkshopId("mod/ugc_999.mod", {
        remote_file_id: "1121692237",
        steam: {
          publishedfileid: "888",
          title: "Test",
          preview_url: "",
          tags: [],
        },
      }),
    ).toBe("1121692237");

    expect(
      resolveSteamWorkshopId("mod/ugc_999.mod", {
        remote_file_id: null,
        steam: {
          publishedfileid: "22334455",
          title: "Test",
          preview_url: "",
          tags: [],
        },
      }),
    ).toBe("22334455");

    expect(resolveSteamWorkshopId("mod/ugc_1121692237.mod")).toBe("1121692237");
    expect(resolveSteamWorkshopId("ugc_1121692237.mod")).toBe("1121692237");
    expect(resolveSteamWorkshopId("mod/UGC_777888999.mod", null)).toBe("777888999");
  });

  it("returns null for local mods, codex patches, zero, negative, and malformed/injection inputs", () => {
    expect(resolveSteamWorkshopId("mod/local_mod.mod")).toBeNull();
    expect(resolveSteamWorkshopId("mod/codex_patch_alpha.mod")).toBeNull();
    expect(resolveSteamWorkshopId("0")).toBeNull();
    expect(resolveSteamWorkshopId("-5")).toBeNull();
    expect(resolveSteamWorkshopId("123;javascript:alert(1)")).toBeNull();
    expect(resolveSteamWorkshopId(null)).toBeNull();
    expect(resolveSteamWorkshopId(undefined)).toBeNull();

    expect(
      resolveSteamWorkshopId("mod/local_mod.mod", {
        remote_file_id: "0",
        steam: {
          publishedfileid: "-5",
          title: "Bad",
          preview_url: "",
          tags: [],
        },
      }),
    ).toBeNull();

    expect(
      resolveSteamWorkshopId("mod/local_mod.mod", {
        remote_file_id: "123;javascript:alert(1)",
        steam: null,
      }),
    ).toBeNull();
  });

  it("builds Steam client and Steam web Workshop URLs", () => {
    expect(steamClientWorkshopUrl("1121692237")).toBe(
      "steam://url/CommunityFilePage/1121692237",
    );
    expect(steamWebWorkshopUrl("1121692237")).toBe(
      "https://steamcommunity.com/sharedfiles/filedetails/?id=1121692237",
    );
  });
});
