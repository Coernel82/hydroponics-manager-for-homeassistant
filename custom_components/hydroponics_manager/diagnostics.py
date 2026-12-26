"""Diagnostics for Hydroponics Manager. Secret-like keys are redacted; the stored records are summarised, not dumped."""

from typing import Any

from homeassistant.const import CONF_API_KEY, CONF_PASSWORD, CONF_TOKEN, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.redact import async_redact_data

from .ha.data import HydroponicsConfigEntry

#: Keys that must never appear in diagnostics (credentials of later features: InfluxDB, GitHub token, private keys).
TO_REDACT = {
    CONF_API_KEY,
    CONF_PASSWORD,
    CONF_TOKEN,
    CONF_USERNAME,
    "access_token",
    "github_token",
    "influxdb_token",
    "influxdb_url",
    "genesis_token",  # stage FIN: the GENESIS-Online API token
    "private_key",
    "secret",
    "signing_key",
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> dict[str, Any]:
    """Return the redacted entry configuration and the number of stored records per kind."""
    document = entry.runtime_data.repository.to_document()
    return {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "state": str(entry.state),
            "data": async_redact_data(entry.data, TO_REDACT),
            "options": async_redact_data(entry.options, TO_REDACT),
        },
        "entry_type": entry.runtime_data.entry_type,
        "schema_version": document["schema_version"],
        "record_counts": {kind: len(items) for kind, items in document["records"].items()},
        "unknown_record_kinds": sorted({item["kind"] for item in document["unknown"]}),
        "influxdb": _influx_state(entry),
    }


def _influx_state(entry: HydroponicsConfigEntry) -> dict[str, Any]:
    """State of the InfluxDB history source (stage W3-E): never the url, the token or a header."""
    influx = getattr(entry.runtime_data, "influx", None)
    if influx is None:
        return {"configured": False}
    return {
        "configured": True,
        "refused": influx.refused,
        "last_error": influx.last_error,
        "queries": influx.queries,
        "write": _write_state(entry),
    }


def _write_state(entry: HydroponicsConfigEntry) -> dict[str, Any]:
    """State of the optional InfluxDB writing (stage IW): counters and the last error key, nothing else. Stage Q: the values are
    computed once per clock hour and sent only where they changed (``unchanged`` counts the attempts without a change)."""
    writer = getattr(entry.runtime_data, "influx_writer", None)
    if writer is None:
        return {"configured": False}
    status = writer.status
    return {
        "configured": True,
        "enabled": writer.enabled,
        "refused": writer.refused,
        "writes": status.writes,
        "points": status.points,
        "failures": status.failures,
        "last_error": status.last_error,
        "change_only": True,
        "unchanged": status.unchanged,
        "last_skipped": status.last_skipped,
    }
