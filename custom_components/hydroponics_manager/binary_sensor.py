"""Platform entry point required by Home Assistant (``<domain>.binary_sensor``); the code lives in ``ha/binary_sensor.py``."""

from .ha.binary_sensor import PARALLEL_UPDATES, SCAN_INTERVAL, async_setup_entry

__all__ = ["PARALLEL_UPDATES", "SCAN_INTERVAL", "async_setup_entry"]
