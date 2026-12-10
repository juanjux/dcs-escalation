---
name: update-pydcs
description: Update the dcs-retribution/pydcs dependency to a new DCS World version (vanilla, no mods) from a fresh pydcs_export.lua export, then bump the pinned pydcs commit in Escalation and fix anything the update breaks. Use when a maintainer says "update pydcs", "new DCS version/patch", "bump pydcs", "pydcs export", or "support DCS 2.9.x". Not for adding/updating modded units (that is the mod-support workflow) or terrain/beacon updates.
---

# Update pydcs to a new DCS version

Start with Escalation's pin in `requirements.txt`. If a suitable update is already
merged into `dcs-retribution/pydcs`, verify its hash on `retribution` and review
the changes since the old pin. Use a separate checkout at that hash, skip the export
and upstream PR, and go straight to Phase 4. A new vanilla export is only needed
when preparing new upstream data. Use [mod-support](../mod-support/SKILL.md) for mods.

Read [reference.md](reference.md) for file maps, commands, past examples and gotchas.

## Hard rules

1. **Vanilla only.** pydcs must never contain modded units or weapons. If the mod
   check or the leak guard fails, stop and get a clean export. Never "clean up" a modded
   export by hand.
2. **Do not touch the DCS install or launch DCS** unless the human explicitly asks you
   to. If they do, back up any file before editing it.
3. Follow `CLAUDE.md` for internal PRs. Get explicit authorization for any upstream PR.

4. **Pin only merged commits.** `requirements.txt` must point at a commit that exists on
   `dcs-retribution/pydcs` (normally the PR merge commit), never at a fork or unmerged branch.
5. **Do not modify generated files by hand.** `dcs/planes.py`, `weapons_data.py`, etc.
   come from the export verbatim. If the export is wrong, fix `tools/pydcs_export.lua`
   and re-export; do not patch its output.
6. **Do not change mod data in this workflow.** In `pydcs_extensions/` only mechanical fixes
   (renamed pydcs names) are allowed. Re-exporting or updating a mod belongs to the
   mod-support workflow.

## Phase 0: Preflight

Determine and confirm these with the human when they can't be found:

| Thing | Default / how to find |
|---|---|
| Escalation repo | the repo containing this skill |
| pydcs repo | sibling `../pydcs` (must have `dcs/planes.py` and `tools/pydcs_export.lua`) |
| DCS install | Check Steam library folders and standalone installations if a fresh export is needed. |
| DCS version | `"version"` in `<DCS install>/autoupdate.cfg` |
| Export dir | `~/pydcs_exports` or the supplied `--export-dir` |
| Python | Activate the project environment or use its absolute interpreter path. |

- Use a fresh Escalation worktree based on `origin/master`. Verify remote URLs first.
  Keep any separate pydcs changes on a branch based on `dcs-retribution/pydcs`
  `retribution`. Preserve existing edits in both repos.

- Compare the DCS version with the last one supported (`git -C ../pydcs log --oneline -10`,
  the `[Engine]` lines in `changelog.md`). Check the actual commit delta even when the DCS version matches.

## Phase 1: Export only when necessary

If a matching clean export is already available, proceed to Phase 2.

1. Run the mods check and show the output:
   ```
   python .claude/skills/update-pydcs/scripts/check_mods.py
   ```
   Exit 0 = clean. Exit 1 = unit mods installed: the human must move those folders out of
   `Saved Games/DCS/Mods` (e.g. to `Saved Games/DCS/Mods_disabled`). Exit 2 = the human
   confirms the listed mods add no units.
2. If `~/pydcs_exports` already holds an export, check whether it's from the current DCS
   version (check_export.py prints its age). If unsure, ask the human to clear the folder.
3. Give the human these instructions **verbatim, filling in paths**, then **stop and wait**
   until they say the export is done:

   > 1. Open `<DCS install>\MissionEditor\modules\me_mission.lua` and add this as the last line
   >    (DCS updates overwrite this file, so it needs re-adding after every update):
   >    `base.dofile("<absolute path to pydcs>\\tools\\pydcs_export.lua")`  (escape backslashes)
   > 2. Launch DCS. Loading stops at about 10%. That's expected: the export is running.
   >    Wait until `~\pydcs_exports\countries.py` appears and file sizes stop changing,
   >    usually 1-5 minutes. If nothing happens after about 5 min, check
   >    `Saved Games\DCS\Logs\dcs.log`.
   > 3. Close DCS and **remove the line you added**. Otherwise DCS stalls at 10% on every launch.
   > 4. Move your mods back into `Saved Games\DCS\Mods` if you moved any.

## Phase 2: Validate the export

```
python .claude/skills/update-pydcs/scripts/check_export.py \
    --pydcs ../pydcs --escalation . --dcs-dir "<DCS install>"
```

- `RESULT: FAIL` → stop. Show the errors to the human. A mod leak means re-export with mods removed.
- Read every section and keep the output: it's your work list for Phases 3–4 and the final report.
- Warnings about a stale or identical export → confirm with the human before continuing.
- "Removed unit ids" or "Class renames" are rare and important. Point them out explicitly.

## Phase 3: Update pydcs

```
cd ../pydcs
git switch -c dcs-<version>          # e.g. dcs-2.9.32.30490
cp ~/pydcs_exports/{planes,helicopters,vehicles,ships,statics,countries,weapons_data,weapon_settings_data}.py dcs/
git diff --stat
```

- The diff should touch only those 8 files. With `core.autocrlf=true` CRLF from the
  export is normalised. If every line shows as changed, see reference.md.
- Spot-check the diff: new units from the report appear and nothing from
  `pydcs_extensions` appears. A large drop in deletions or a file that shrank a lot
  means a broken export. Stop and ask.
- Run the same checks as pydcs CI from the pydcs root, using an isolated environment:
  ```
  python -m mypy dcs
  python -m flake8 .      # pip install flake8 into that venv if missing
  python -m pytest
  ```
  If a check fails because of hand-written pydcs code (e.g. `dcs/weapon_settings.py`,
  `dcs/unittype.py`) expecting something the export changed, make the **minimal** fix in
  that hand-written file and call it out. Never edit the generated files.
- Commit: `update dcs to <version>` (matches the repo history).
- **CHECKPOINT:** show the diff stat and check results. Ask the human whether to push to their
  fork and open a PR to `dcs-retribution/pydcs` on the `retribution` branch. Do not continue
  to the pin bump until that PR is merged. You may do the rest of Phase 4 against the local
  pydcs meanwhile.

## Phase 4: Update Escalation

```
# In the Escalation worktree, with an isolated virtual environment active
python -m pip install ../pydcs
python -c "import dcs; print(dcs.__file__)"
```

When using a merged update, review the diff of generated files in place of
the export report. Run `check_export.py` against the old checkout with the
new checkout's `dcs` directory as `--export-dir`. This is a replay, so the
file timestamps reflect checkout time. Record the two commit hashes.

1. **Fix references to renamed/removed pydcs names** using the check_export report:
   - "Renamed weapons" (same clsid, new name): replace `Weapons.<old>` with `Weapons.<new>`
     wherever the report lists hits, mostly `pydcs_extensions/*`. This is mechanical and
     allowed (rule 6). Rerun check_export afterwards: the references section should be empty.
   - "Removed" weapons/units/classes still referenced: do **not** guess a replacement.
     List them for the human with file:line.
2. **New units** ("New units with no resources/units yaml"): list them in the report and in
   the local inventory. Don't write unit yaml, icons or faction entries unless the human asks. That's separate
   new-unit work. Exception: a new variant of an existing aircraft (e.g. `F-14BU`) may
   only need an icon alias in `qt_ui/uiconstants.py`. Propose it and don't do it silently.
3. **Changelog:** add under the top version's `## Features/Improvements`:
   `* **[Engine]** Support for DCS <version>` plus, if any, `including <new flyable modules>`.
   If a previous `[Engine] Support for DCS` line exists for the same unreleased version,
   update it in place instead of adding another.
4. **Checks** (same as Escalation CI):
   ```
   python -c "import pydcs_extensions, game"
   python -m pytest tests
   python -m mypy game
   python -m mypy tests
   python -m black --check .
   ```
5. **After the pydcs PR is merged:** take the merge commit hash from
   `dcs-retribution/pydcs` `retribution`, set it in `requirements.txt`
   (`pydcs @ git+https://github.com/dcs-retribution/pydcs@<hash>`), run
   `python -m pip install -r requirements.txt`, rerun the step 4 checks, commit
   `update dcs to <version>`.
6. Open the internal Escalation PR against `master` per `CLAUDE.md`. Credit the
   upstream change, summarize validation and note any remaining catalog gaps.
   Keep extensive inventories in the local report. Leave merging to the maintainer.

## Phase 5: Final report

Finish with this, filled in:

```
## pydcs update: DCS <version>
- Export: <path>, <age>, mods check: <clean/...>, leak guard: OK
- pydcs: branch <name>, commit <sha>, checks: mypy ✓/✗ flake8 ✓/✗ pytest ✓/✗, PR: <link or "awaiting approval">
- Escalation: branch <name>, pin: <hash or "pending pydcs merge">, checks: ...
- New units: <list>  → need yaml/icons/factions (follow-up)
- Renamed weapons fixed: <n> refs in <files>
- Needs a human: <removed names still referenced, check failures, anything ambiguous>
- Out of scope / not done: mods (mod-support workflow), beacons/airports (terrain workflow)
```

Never report a check as passing unless you ran it and saw it pass.
