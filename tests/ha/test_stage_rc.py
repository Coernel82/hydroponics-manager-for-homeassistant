"""Stage RC in the Home Assistant layer: register check, release verification, control approval services.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. An approval is only a record: mock services of
every switching domain must stay uncalled after every call.
"""

import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hydroponics_manager.core.model.common import ValidationMark
from custom_components.hydroponics_manager.core.model.crops import SourceValue
from custom_components.hydroponics_manager.ha.services import _global
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

_DOMAINS = ("switch", "light", "valve", "fan", "climate", "water_heater", "input_boolean", "homeassistant", "number", "button")
_ACTIONS = ("turn_on", "turn_off", "toggle", "open_valve", "close_valve", "set_temperature", "set_value", "press")
CROP = "Lettuce"


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    calls: list[Any] = []
    for domain in _DOMAINS:
        for action in _ACTIONS:
            calls += async_mock_service(hass, domain, action)
    return calls


async def _world(call_service: Call, entry: MockConfigEntry) -> None:
    await call_service("create_circuit", {"entry_id": entry.entry_id, "name": "Main"}, response=True)
    await call_service("create_light_zone", {"entry_id": entry.entry_id, "name": "Zone A"}, response=True)


async def _request(call_service: Call, entry: MockConfigEntry, **over: Any) -> dict[str, Any]:
    data = {"entry_id": entry.entry_id, "target_kind": "circuit", "target": "Main", "crop": CROP, "person": "Anna"}
    data.update(over)
    return await call_service("request_control_approval", data, response=True)


async def test_check_registry_reports_findings_and_says_what_is_not_checked(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    result = await call_service("check_registry", {}, response=True)
    assert result["counts"]["error"] == 0
    assert set(result["counts"]) == {"error", "warning", "info"}
    assert result["values_checked"] > 100
    assert all({"severity", "path", "note"} <= set(i) and i["note"]["key"] for i in result["issues"])
    assert [n["key"] for n in result["not_checked"]] == ["registry.plausible_limits_not_set"]
    assert result["fetch_adoption"]["enabled"] is False and result["fetch_adoption"]["pinned_keys"] == 0
    assert result["summary_key"]["key"] == "registry.checker_ran"


async def test_verify_release_adopts_nothing_without_a_pinned_key(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    release = '{"schema_version": 1, "version": "x", "crops": [], "sources": [], "source_values": [], "registry_values": []}'
    result = await call_service("verify_registry_release", {"release": release, "signature": "AAAA"}, response=True)
    assert result["adoptable"] is False and result["version"] is None
    assert [r["key"] for r in result["reasons"]] == ["registry.signature_no_key"]
    missing = await call_service("verify_registry_release", {"release": release}, response=True)
    assert missing["adoptable"] is False
    with pytest.raises(ServiceValidationError):
        await call_service("verify_registry_release", {"release": release, "signature": "%%%not base64%%%"}, response=True)


async def test_targets_show_values_sources_and_evidence(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    result = await call_service("control_approval_targets", {"target_kind": "circuit", "crop": CROP}, response=True)
    by_quantity = {t["quantity"]: t for t in result["targets"]}
    assert {"ph", "ec"} <= set(by_quantity)
    ph = by_quantity["ph"]
    assert ph["registry_version"] and ph["sources"] and ph["sources"][0]["evidence_level"] and not ph["contradictory"]
    assert result["note_key"]["key"] == "registry.approval_record_only"


async def test_request_grant_revoke_list_and_log_without_switching_anything(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    await _world(call_service, greenhouse)
    entry = {"entry_id": greenhouse.entry_id}
    requested = await _request(call_service, greenhouse)
    assert requested["state"] == "requested" and requested["granted"] is False
    assert requested["registry_version"] and {t["quantity"] for t in requested["targets"]} >= {"ph", "ec"}
    approval_id = requested["approval_id"]

    granted = await call_service("grant_control_approval", {**entry, "approval_id": approval_id, "person": "Anna"}, response=True)
    assert granted["state"] == "granted" and granted["granted"] and granted["approved_by"] == "Anna"

    listed = await call_service("list_control_approvals", entry, response=True)
    (row,) = listed["approvals"]
    assert row["approval_id"] == approval_id and row["target_name"] == "Main" and row["crop_name"] == CROP
    assert [e["action"] for e in listed["log"]] == ["granted", "requested"]  # newest first
    assert all(e["by"] == "Anna" and e["at"] and e["key"].startswith("registry.approval_") for e in listed["log"])

    revoked = await call_service("revoke_control_approval", {**entry, "approval_id": approval_id, "person": "Ben"}, response=True)
    assert revoked["state"] == "revoked" and revoked["archived"] and revoked["revoked_by"] == "Ben"
    listed = await call_service("list_control_approvals", entry, response=True)
    assert [e["action"] for e in listed["log"]] == ["revoked", "granted", "requested"]  # append-only: nothing was removed
    assert listed["approvals"][0]["archived"]  # kept as history
    gone = await call_service("list_control_approvals", {**entry, "include_archived": False}, response=True)
    assert gone["approvals"] == [] and len(gone["log"]) == 3
    with pytest.raises(ServiceValidationError):
        await call_service("revoke_control_approval", {**entry, "approval_id": approval_id, "person": "Ben"}, response=True)
    assert switching == []  # an approval switches nothing


async def test_a_value_marked_contradictory_cannot_be_approved(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _world(call_service, greenhouse)
    repo = _global(hass).repository
    sv = next(v for v in repo.list(SourceValue) if v.id == "sv:lettuce_ph_cornell")
    repo.update(dataclasses.replace(sv, validation_marks=frozenset({ValidationMark.CONTRADICTORY})))
    targets = await call_service("control_approval_targets", {"target_kind": "circuit", "crop": CROP}, response=True)
    ph = next(t for t in targets["targets"] if t["quantity"] == "ph")
    assert ph["contradictory"] is True
    with pytest.raises(ServiceValidationError):
        await _request(call_service, greenhouse)
    listed = await call_service("list_control_approvals", {"entry_id": greenhouse.entry_id}, response=True)
    assert listed["approvals"] == [] and listed["log"] == []  # nothing stored, nothing logged
    ec = next(t for t in targets["targets"] if t["quantity"] == "ec")
    ok = await _request(call_service, greenhouse, registry_values=[ec["id"]])  # the other values can still be approved
    assert ok["state"] == "requested"


async def test_own_targets_a_light_zone_and_the_refusals(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _world(call_service, greenhouse)
    own = [{"quantity": "dli", "minimum": 12.0, "maximum": 14.0, "unit": "mol/m2/d"}]
    zone = await _request(call_service, greenhouse, target_kind="light_zone", target="Zone A", own_targets=own)
    assert zone["own_targets"][0]["quantity"] == "dli" and zone["registry_version"] is None
    with pytest.raises(ServiceValidationError):  # a second open approval for the same target, crop and phase
        await _request(call_service, greenhouse, target_kind="light_zone", target="Zone A", own_targets=own)
    with pytest.raises(ServiceValidationError):  # nobody decides: no Home Assistant user and no person
        await call_service(
            "request_control_approval",
            {"entry_id": greenhouse.entry_id, "target_kind": "circuit", "target": "Main", "crop": CROP},
            response=True,
        )
    with pytest.raises(ServiceValidationError):  # outside the physical range
        await _request(call_service, greenhouse, own_targets=[{"quantity": "ph", "minimum": 5.0, "maximum": 15.0, "unit": "pH"}])
    with pytest.raises(ServiceValidationError):
        await call_service("grant_control_approval", {"entry_id": greenhouse.entry_id, "approval_id": "nope", "person": "Anna"}, response=True)
