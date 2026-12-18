"""Claude Code tools for the background batch render. Loaded by mcp_server.py."""


def register(mcp, call):
    @mcp.tool()
    def check_render_queue(setups: list[str]) -> list:
        """Before rendering: per setup the output file and issues (missing camera, files shared between
        setups, files that already exist). Does not change the scene."""
        return call("ui_batch_preflight", ids=setups)

    @mcp.tool()
    def start_batch_render(setups: list[str], skip_existing: bool = False) -> dict:
        """Render setups/folders in the background, unattended (no dialogs; files that several setups would
        share get the setup name appended). Returns at once; follow it with batch_render_status. Ask first."""
        return call("ui_batch_start", ids=setups, skip_existing=skip_existing)

    @mcp.tool()
    def batch_render_status() -> dict:
        """Progress of the batch render: state, done/total, current setup, per-setup results."""
        return call("ui_batch_status")

    @mcp.tool()
    def cancel_batch_render(now: bool = False) -> dict:
        """Stop the batch after the current setup (now=True also tries to abort the current frame)."""
        return call("ui_batch_cancel", now=now)
