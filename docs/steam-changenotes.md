# Steam Workshop Change Notes

Short change notes for the **Codex: Stellaris** Steam Workshop page, in Steam's
formatting tags (`[b]`, `[list]`, `[*]`). Each one is a plain-language summary of
the matching section of [`CHANGELOG.md`](../CHANGELOG.md).

- **Oldest first, newest at the bottom.** To see what you haven't posted yet,
  compare the newest note on Steam with the end of this file. Everything below
  it is still to post.
- **Not every release goes on Steam.** Every release gets a note here anyway,
  so several can be posted together later. To post a batch, put the notes one
  after another in the Workshop item's change notes box, oldest first.
- **To post:** update the Workshop item with the kit the **Draft release**
  workflow builds (see [`workshop/README.md`](../workshop/README.md)), then on
  the item's **Change Notes** tab edit the newest entry and paste the text
  inside the grey box (not the version heading above it).
- **Who writes them:** the pull request that bumps the version renames
  `## [Unreleased]` below to the new version, exactly as it does in the
  CHANGELOG, and makes the note match. The **Draft release** workflow refuses
  to run until this file has a section for that version.

Keep each note short, and write it for players: what they will notice, not how it
was built. Leave out file names, API routes and HTTP codes. Use plain ASCII only
(`...` not `…`, `'` not `’`): Steam may drop a change note with other
characters, and the release check refuses them.

## [0.1.0-beta.1]

```text
[b]0.1.0-beta.1: first release on the Workshop[/b]
[list]
[*]Named playsets with sections, undo and side-by-side comparison, synced with the Paradox launcher (backed up first).
[*]Conflict inspector: see which mod wins each file and each game object, and why.
[*]Patch Builder for making your own compatibility patch.
[*]Validate: a health score for your modlist, plus a read-only "what if" preview.
[*]Catalog and a pop-out tech tree.
[/list]
```

## [0.1.0-beta.2]

```text
[b]0.1.0-beta.2[/b]
[list]
[*]Right-click a mod in a playset to open it in Steam or a browser, copy its Workshop ID, enable or disable it, move it, or remove it.
[*]New [b]Add Mod[/b] button to add installed mods straight into a playset.
[*]Workshop mods you subscribe to now appear without opening the Paradox launcher first, and mods you unsubscribe from are tidied up.
[*]Fixed the Workshop sync notice reappearing on every reload.
[/list]
```

## [0.1.0-beta.3]

```text
[b]0.1.0-beta.3[/b]
[list]
[*][b]Accept conflicts you're happy with.[/b] Accepted conflicts are hidden from the list and come back on their own if the winning mod changes. You can accept them one at a time, by selection, or everything matching a filter, and Undo straight away.
[*]Filter conflicts by winning mod, overridden mod or category, search by mod name or file path, and choose 25, 50 or 100 per page.
[*][b]Flip Order...[/b] previews swapping two conflicting mods: what else would change, and any dependency problems. It takes an Undo snapshot before applying.
[*][b]Ignore[/b] Validate findings you don't care about. They come back if the cause changes.
[*]A mod can now only appear once per playset.
[*]Workshop sync now backs up a mod's launcher entry before changing or removing it.
[/list]
```

## [0.1.0-beta.4]

```text
[b]0.1.0-beta.4[/b]
[list]
[*][b]Side-by-side playset compare and builder.[/b] Compare any two playsets or snapshots in two panes, drag or stage mods from the left into the right, reorder, enable or disable, and undo. Then create and load the result as a new playset in one step.
[*]Missing mods can be staged in one click, and [b]Align[/b] fixes a mod's order relative to its neighbours. Codex patches always stay last.
[*]Saving a playset now rejects malformed entries instead of storing them.
[*]Fixed the mod list sometimes showing the previous mods right after indexing finished.
[/list]
```

## [0.1.0-beta.5]

```text
[b]0.1.0-beta.5[/b]
[list]
[*][b]Disable mods straight from Validate, Conflicts and Catalog.[/b] Eligible findings and mod layers now have an inline [b]Disable[/b] button with Undo.
[*][b]Back button when jumping between tabs.[/b] Jumping from Load Order, Validate, Mod Inspector or the Catalog shows a [b]Back to ...[/b] button in the top bar, and Conflicts returns automatically once you clear the filtered items.
[*][b]Stale patch tracking.[/b] Patch Builder flags entries whose source mod or folder rule has changed, and lets you re-save them under the current rule. Validate also reports them for patches enabled in the active playset.
[*][b]Script Documentation Check.[/b] Validate can now check active mod scripts against Stellaris's generated script docs to flag unknown or wrong-kind effects and triggers, including names not defined in the active playset.
[*]Custom entries in Patch Builder now pick the folder's load rule automatically by default (you can still override it manually).
[*]Fixed hidden conflicts between individual ship components, ship sections, special projects, ship designs, ship behaviors, message types, scripted localisation and ambient objects. The first start after updating takes longer while the index rebuilds.
[*]Updated folder rules for event chains (last file wins) and start screen messages (duplicates allowed), and improved error.log file path matching.
[*]Fixed false Script Documentation Check errors for policy options, "Open in Steam" closing the Codex browser tab, Validate ignore expiry/counts, stale index after redeploy/Re-index, and several UI race conditions.
[/list]
```

## [0.1.0-beta.6]

```text
[b]0.1.0-beta.6[/b]
[list]
[*][b]Resume a campaign.[/b] The new [b]Resume[/b] button lists your recent campaigns and shows how each one's mods differ from your current playset. [b]Restore & Launch[/b] brings the mods back and continues the save, without overwriting your existing playsets.
[*][b]Simple and Advanced mode.[/b] Simple mode hides the conflict and patch tools, so Codex works as a plain mod manager. Codex starts in Advanced if you already have patches, otherwise in Simple. Switch at any time in the top bar.
[*][b]"Always load after" links and mod notes.[/b] Link a mod to the mods it must load after, and Codex keeps that order when you save, apply to Paradox or deploy a patch. You can also keep notes on each mod.
[*][b]Load order tips from Steam.[/b] Codex reads load order advice in Workshop descriptions and suggests links that you can accept or reject. Nothing moves until you accept.
[*]Government authority conflicts now show the correct winner: the last mod wins, not the first. If you have patch entries for authorities, use [b]Re-save with current rule[/b] in Patch Builder, then deploy the patch again.
[*]Custom patch entries with your own file name can no longer skip the check for folders that need a full-file override. Delete any such entry you already have and add it again as a full-file override.
[*]Fixed an issue where a missing or temporarily unreadable save games folder could clear saved campaign-to-playset links when applying a playset or resuming a campaign.
[/list]
```

## [0.1.0-beta.7]

```text
[b]0.1.0-beta.7[/b]
[list]
[*][b]Auto-disable patches when source mods are missing.[/b] When you disable, remove or unsubscribe from a mod that one of your Codex patches tracks, Codex turns that patch off in your active playset without deleting files or affecting other playsets. It warns you if a combo patch still has other active mods, lets you turn the patch back on manually, and Undo brings back both the mod and the patch.
[*]Patch Builder now groups patches by status (Not Deployed, Unpublished Changes, Deployed not in playset, Deployed), sorts each group alphabetically, counts undeployed patches in the pending badge, and keeps cards in place after Deploy/Undeploy until you reopen the tab or switch playsets.
[*]Apply to Paradox now remembers which launcher playset belongs to which Codex playset. Renaming a playset carries over, and playsets with the same name no longer overwrite each other. If the launcher already has a playset with that name, Codex asks before replacing its mods.
[*]Codex now keeps its data in one folder per user, unless you start it from its own folder as before. It shows the folder at every start and tells you if it finds other Codex data it is not using.
[*]Conflicts where the winning mod lists the other mods as dependencies are now marked [b]Expected[/b]. Filter on them and accept them all at once, with Undo.
[*]Mods that list their supported game version with a wildcard, such as v4.*, are no longer marked as an invalid version.
[*]Patches that replace a whole file now deploy exactly the content you chose. Earlier versions could write some event, defines and localisation files incorrectly. If you have such patches, deploy them again.
[/list]
```

## [0.1.0-beta.8]

```text
[b]0.1.0-beta.8[/b]
[list]
[*][b]Codex now has a Windows installer.[/b] Download the Setup file from the GitHub releases page and run it. You no longer need Python, Git or administrator rights. Codex gets a Start menu entry and an icon near the clock, with Open, View Log and Quit.
[*]Already running Codex with Python? You can keep doing that. The installed app keeps its own data, so your existing playsets don't show up in it by themselves. The README explains how to copy them over.
[*]The notice about Codex data in another folder is no longer red and now has a [b]Don't show again[/b] button.
[*]Mods that add their own random name lists no longer cause false "Vanilla wins" warnings. The first start after updating takes longer while the index rebuilds.
[/list]
```

## [0.1.0-beta.9]

```text
[b]0.1.0-beta.9[/b]
[list]
[*]New power button in the top bar: [b]Restart Codex[/b] or [b]Shut Down Codex[/b] without closing a window or using the tray icon.
[*]Disabled-mod triage: click a card to open the mod's details, and turn mods back on with [b]Enable[/b] or [b]Enable Selected[/b], with Undo.
[*]Workshop mods you have unsubscribed from no longer stay stuck as "Mod files missing on disk".
[*]Planet class changes from different mods are now told apart correctly. The first start after updating takes longer while the index rebuilds, and you may need to accept a few planet class conflicts again.
[*]Fewer false alarms in Script Docs and Script Impact.
[*]Many smaller fixes.
[/list]
```

## [0.1.0-beta.10]

```text
[b]0.1.0-beta.10[/b]
[list]
[*]Codex now makes a first backup of your launcher files, mod list files and playsets the first time it starts.
[*]New [b]Backups[/b] window in the power menu: [b]Back up now[/b], see your backups, or choose where they go.
[*]Deleted playsets go to a recycle bin instead of being lost.
[*]Codex now keeps a small snapshot of each Stellaris version you run, listed in the Backups window.
[*]New [b]Error Log[/b] tab in Validate (Advanced mode): see which game errors are new since your last run and which mod caused them. You can pin a log to compare against later.
[*]The power menu now shows which Codex version you are running, links to GitHub and has a [b]Check for updates[/b] button. Copies run from source can update in one click.
[*]Mods that replace a vanilla star system file and drop some of its systems are now flagged, and Patch Builder no longer makes patches there that would lose systems.
[*]More English translation files are found, and a few more game files are checked. The first start after updating takes longer while the index rebuilds, and a few accepted conflicts or ignored warnings may show up once more.
[*]Fixed: Codex no longer fails to start when the Paradox launcher's database file is damaged. It tells you about the file instead.
[*]Many smaller fixes.
[/list]
```

## [0.1.0-beta.11]

```text
[b]0.1.0-beta.11[/b]
[list]
[*][b]Finalize a playset before a long campaign.[/b] Codex keeps its own copy of every enabled Workshop mod and deployed Codex patch, and locks the load order, so a Workshop update can't change your game halfway through. You can unlock it again at any time.
[*]Pick between the live version and a saved copy for each mod, and manage the copies on the new [b]Frozen Mods[/b] tab in the Backups window. Codex warns you when Stellaris has updated since you finalized.
[*]New [b]Game Update[/b] tab in Validate: compare two Stellaris versions and see which of your mods touch game files that changed, or find mods that use script that changed in the 4.x updates
[*][b]Fork Locally...[/b] makes your own editable copy of a Workshop mod, puts it in the same place in your load order, and tells you when the original is updated.
[*]Patch Builder can now add a whole file from any mod, including images and other non-text files.
[*]The Launch menu now starts the game directly by default. [b]Launch via Steam[/b] is now called [b]Update Launcher[/b].
[*]Fixed: resuming a campaign now loads straight into your save instead of stopping at the main menu.
[*]Fixed: updating Codex from the power menu no longer hangs when the download stalls, and gives clearer advice when an update can't finish.
[*]Many smaller fixes.
[/list]
```

## [1.0.0-rc.1]

```text
[b]1.0.0-rc.1: release candidate for 1.0[/b]
[list]
[*][b]Check a save before you remove a mod.[/b] [b]Check against save[/b] in Load Order and the Mod Inspector shows which of your mods' content appears in a save game. It only reads the save. Some things can't be checked, so no matches doesn't prove a mod is safe to remove.
[*][b]See what changed in the mods you patched.[/b] Patch Builder can remember the original text behind each patch entry ([b]Pin Sources[/b]) and show you what the mod's author has changed since ([b]View Upstream Diff[/b]).
[*]Patch Builder can also track patch mods you made outside Codex and warn you when the mods they are based on change.
[*]Un-finalizing a playset can now switch every frozen mod back to its installed version in one step. [b]Set All to Live[/b] in Load Order does the same later, and Undo brings the frozen versions back.
[*]Clearer mod warnings: mods made for a much older Stellaris version stand out, small version differences stay quiet, and notices from a mod's author are shown with the text they came from.
[*]Mods that Steam gives no details for now say [b]No Workshop details[/b] instead of "Delisted", because they may only be unlisted or hidden.
[*]Fixed: load order tips from Steam no longer read "bottom to top" lists the wrong way round, and more ways of writing a tip are recognised.
[/list]
```
