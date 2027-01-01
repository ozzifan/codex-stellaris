# Steam Workshop item

Codex: Stellaris has an information-only Steam Workshop item,
[3856599731](https://steamcommunity.com/sharedfiles/filedetails/?id=3856599731).
It contains no game content: only the project README and a thumbnail, so people
browsing the Workshop can find the tool. It is uploaded with the Paradox
launcher's **Upload Mod** screen.

- `descriptor.mod`: the mod descriptor. `remote_file_id` ties the upload to the
  existing Workshop item; without it the launcher's upload does not update the
  item. `version` is rewritten by the kit builder.
- `thumbnail.png`: the Workshop thumbnail.
- `page-description.txt`: the text of the Workshop page, in Steam's formatting
  tags. Change it here first, then paste it on Steam (step 8 of the update
  steps), so the two stay the same.
- `UPDATE_STEPS.txt`: the steps included in every kit.

The **Draft release** workflow builds a ready-to-copy kit for each release and
attaches it to the workflow run as `steam-workshop-kit-<version>`. To build one
locally:

    python tools/release/build_workshop_kit.py 0.1.0-beta.10 kit-folder

After an upload, check that it really arrived: the item page should show
today's **Updated** date. The launcher can report "uploaded successfully" even
when Steam received nothing, for example when `remote_file_id` is missing or the
launcher read a different (stale) copy of the folder. Editing the Workshop
**description** sends the item back through Steam's automated checks for a
while; uploading new files with the description unchanged has not done so.

Posting to Steam is optional for any release; `docs/steam-changenotes.md`
keeps every release's note so several can be posted together.
