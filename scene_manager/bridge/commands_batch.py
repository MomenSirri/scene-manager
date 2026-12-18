"""Batch render as a background job (merged into bridge/commands.py COMMANDS).

ui_batch_start returns at once; the job renders one setup per Qt event-loop turn, so the app can
poll ui_batch_status and press Cancel (ui_batch_cancel) between renders."""
from ..core.manager import get_manager
from ..render import batch


def ui_batch_preflight(ids):
    """Checks before rendering: missing cameras, shared or existing output files."""
    mgr = get_manager()
    return [{"id": e.setup["id"], "path": mgr.path(e.setup), "output": e.output, "issues": e.issues}
            for e in batch.preflight(mgr, ids)]


def ui_batch_start(ids, skip_existing=False):
    """Start rendering setups/folders in order. skip_existing: leave out setups whose files all exist."""
    return batch.start(get_manager(), ids, skip_existing=bool(skip_existing))


def ui_batch_status():
    """state idle|running|done|cancelled, total, done, current, results [{setup, status}], elapsed."""
    return batch.status()


def ui_batch_cancel(now=False):
    """Stop after the current setup. now=True also tries to abort the frame that is rendering."""
    return batch.cancel(bool(now))


COMMANDS = {f.__name__: f for f in (ui_batch_preflight, ui_batch_start, ui_batch_status, ui_batch_cancel)}
