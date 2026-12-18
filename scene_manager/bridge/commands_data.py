"""Bridge commands for data safety and moving setups between scenes (Merge, XRef, .max files)."""
from ..core import storage, transfer
from ..core.manager import get_manager
from .commands import log


def data_status():
    """What loading the scene's setups found: state ok | empty | repaired | recovered | newer, a message,
    what was repaired, whether the data is read-only, and the backups kept in the scene (newest last)."""
    st = get_manager().data_status()
    st["last_import"] = list(transfer.LAST_IMPORT)
    return st


def restore_data_backup(index=-1):
    """Replace the setups with a backup kept in the scene (index from data_status, -1 = newest).
    The current setups are backed up first, so this can be reversed the same way."""
    out = get_manager().restore_backup(index)
    log("Restored setups from the backup of %s" % out["restored"])
    return out


def unlock_data():
    """Allow edits of setups saved by a newer Scene Manager (they are read-only otherwise). A backup is kept."""
    storage.unlock()
    get_manager()._notify()
    log("Unlocked setups saved by a newer version")
    return data_status()


def import_setups_from_max(path):
    """Add the setups saved in another .max file (in a folder 'Imported - <file>'), without merging its objects."""
    out = transfer.import_max_file(get_manager(), path)
    log("Imported setups from %s" % path)
    return {"imported": out}


def list_xref_setups():
    """Setups found in the XRef Scenes of this file: [{index, file, setups}]."""
    return transfer.xref_sources()


def import_xref_setups(index=None):
    """Copy the setups of XRef Scene `index` (1-based, from list_xref_setups; omit for all) into this scene."""
    out = transfer.import_xref(get_manager(), index)
    log("Imported setups from XRef Scene %s" % ("(all)" if index is None else index))
    return {"imported": out}


def export_setups(names, path):
    """Write setups (a folder exports every setup inside it) to a preset .json file, with inherited values
    baked in and the folder each one was in, so a team can share them."""
    n = get_manager().export_items(names, path)
    log("Exported %d setups to %s" % (n, path))
    return {"exported": n, "path": path}


def import_setups(path, folder=None):
    """Add the setups of a preset .json file. Their folders are recreated (below `folder` when given);
    a name already used there gets a number."""
    mgr = get_manager()
    parent = None
    if folder:  # an existing folder (id, name or path), else created like capture_setup does
        f = mgr.get(folder)
        parent = f["id"] if f is not None else mgr.ensure_folder_path(folder)
    added = mgr.import_items(path, parent=parent)
    log("Imported %d setups from %s" % (len(added), path))
    return {"imported": [mgr.path(i) for i in added]}


COMMANDS = {f.__name__: f for f in (data_status, restore_data_backup, unlock_data, import_setups_from_max,
                                    list_xref_setups, import_xref_setups, export_setups, import_setups)}
