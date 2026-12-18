"""Claude Code tools for setup data safety and moving setups between scenes. Loaded by mcp_server.py."""


def register(mcp, call):
    @mcp.tool()
    def data_status() -> dict:
        """Health of the setups stored in this scene: ok / empty / repaired / recovered / newer, what was repaired,
        read-only state, and the backups kept in the scene. Check it when setups look missing."""
        return call("data_status")

    @mcp.tool()
    def restore_data_backup(index: int = -1) -> dict:
        """Replace the setups with a backup kept in the scene (index from data_status; -1 = newest).
        The current setups are backed up first. Ask the user before calling."""
        return call("restore_data_backup", index=index)

    @mcp.tool()
    def import_setups_from_max(path: str) -> dict:
        """Add the setups saved in another .max file under a folder 'Imported - <file>' (no objects are merged)."""
        return call("import_setups_from_max", path=path)

    @mcp.tool()
    def list_xref_setups() -> list:
        """Setups carried by the XRef Scenes of this file."""
        return call("list_xref_setups")

    @mcp.tool()
    def import_xref_setups(index: int | None = None) -> dict:
        """Copy the setups of one XRef Scene (index from list_xref_setups; omit for all) into this scene."""
        return call("import_xref_setups", index=index)

    @mcp.tool()
    def export_setups(names: list[str], path: str) -> dict:
        """Save setups (a folder means every setup inside it) to a preset .json file to share with the team.
        Inherited values are baked in and each setup remembers its folder."""
        return call("export_setups", names=names, path=path)

    @mcp.tool()
    def import_setups(path: str, folder: str | None = None) -> dict:
        """Add the setups of a preset .json file; their folders are recreated (below `folder` if given)."""
        return call("import_setups", path=path, folder=folder)
