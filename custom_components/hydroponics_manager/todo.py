"""Platform entry point required by Home Assistant (``<domain>.todo``); the code lives in ``ha/todo.py``."""

from .ha.todo import PARALLEL_UPDATES, SCAN_INTERVAL, async_setup_entry

__all__ = ["PARALLEL_UPDATES", "SCAN_INTERVAL", "async_setup_entry"]
