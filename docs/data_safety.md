# Setup data safety, Merge and XRef

Fixes from the stress test of 2026-12-18 (bug 3, bug 5, the Merge/XRef gap).

## Where the data lives

| Copy | Written | Read |
|---|---|---|
| Root node attribute `SceneManagerData.sm_json` | every change | on file open (master copy) |
| Hidden helper `SceneManager_Data_<id>` (Point, hidden, frozen, not renderable), same attribute | `#filePreSave` | Merge, XRef, `import_setups_from_max`, fallback when the root copy is unreadable |
| Root node attribute `SceneManagerBackup.sm_backups` (last 5) | before any repair, recovery, restore or overwrite of outside changes | `data_status`, `restore_data_backup` |
| `~/.scene_manager/backups/<scene>_<time>.json` | same as above | by hand |

A scene with no setups gets no helper; deleting every setup removes it at the next save.

## What load does

| Found in `sm_json` | State | Result |
|---|---|---|
| nothing | `empty` | empty tree |
| valid | `ok` | loaded |
| readable but damaged (duplicate ids, folder loops, parents missing or not folders, unknown active setup, unreadable module entries) | `repaired` | repaired, nothing dropped except unreadable entries; original kept as backup |
| unreadable (truncated, not JSON, not an object) | `recovered` | raw text kept as backup; the helper's copy from the last save is used if readable, else an empty tree |
| schema newer than this tool | `newer` | loaded read-only: every edit is refused, so fields the tool does not know are never lost. `unlock_data` overrides |

`save` checks the data is JSON before touching the scene, reads it back after writing, and keeps a backup when
`sm_json` was changed by something else since we read it. A failed save reloads the stored state, so memory
never drifts from the scene.

## Tree edits

`set_order` checks the whole new structure first (each parent is an existing folder, no item inside itself, no
id twice) and changes nothing if one check fails. `move` stores the folder id even when given a name.
`descendants` is safe on a damaged tree.

## Input validation

- `core/validate.py`: every `set_values` (panel, app, Claude, library) checks each value against its Prop:
  number type and min/max, whole numbers, enum options (case-insensitive), bool words, colours 0-255, table
  cells per column, to-do items, JSON safety. Angles in degrees with a 360° range are wrapped (-120 -> 240).
  Cross checks: Frames end >= start and frame list syntax; Sun date and clock time. Unknown props are refused.
  All problems come back in one message and nothing is stored.
- `bridge/validation.py`: every bridge request is checked before it runs: unknown and missing arguments
  (message lists what the command takes) and argument types by name (`name`, `id` text; `names`, `ids` lists,
  a single name is wrapped; numbers finite; bools).
- `set_sun`, `set_environment`, `set_dome`, `set_env_overrides` validate before the scene changes.

## Merge, XRef, import

| Action | Result |
|---|---|
| File > Merge (helper included in the merge list) | setups added under "Merged - <source file>", ids renewed, helper deleted |
| `import_setups_from_max(path)` | merges only the helper of that file, same result under "Imported - <file>" |
| `list_xref_setups` / `import_xref_setups(index)` | reads the helper inside an XRef Scene, copies under "XRef - <file>" |

Source files must have been saved once with this version (older files have no helper; use Export/Import).

## To check in 3ds Max

- `<XRefScene>.tree.children` exposes custom attributes of xref'd nodes.
- Merging a Save As copy of the same scene shows a duplicate-name prompt for the helper (same id).
- `getMAXFileObjectNames` lists the hidden helper.
