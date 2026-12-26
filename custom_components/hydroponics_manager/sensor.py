"""Platform entry point required by Home Assistant (``<domain>.sensor``); the code lives in ``ha/sensor.py``."""

from .ha.sensor import PARALLEL_UPDATES, async_setup_entry

__all__ = ["PARALLEL_UPDATES", "async_setup_entry"]
