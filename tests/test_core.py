"""Load the real integration in a temporary, loopback-only HA Core instance."""

import json
from copy import deepcopy
from pathlib import Path

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components.camera import async_get_stream_source
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import frame

from custom_components.clawprint.client import Connection, Missing

from .test_client import STATUS, code

SPOOL = {
    "key": "128:0",
    "number": 1,
    "color": "161616FF",
    "occupied": True,
    "material": "PETG",
    "source": "manual",
    "active": True,
    "percent": 31,
    "grams": 310,
    "capacity": 1000,
}
UNIT = {
    "id": 128,
    "name": "AMS HT",
    "spools": [SPOOL],
    "temperature": 65.1,
    "humidity": 13,
    "drying": {"minutesLeft": 106, "temperature": 65},
}
POLICY = {
    "threshold": 20,
    "enabled": True,
    "deduct": True,
    "units": [128],
    "holds": [],
    "synced": 123456,
}
PREVIOUS = {"id": "e" * 64, "at": 123450, "type": "started"}
PRINT = STATUS | {
    "events": [PREVIOUS],
    "online": True,
    "phase": "RUNNING",
    "percent": 9,
    "units": [UNIT],
    "policy": POLICY,
    "supply": {"status": "short", "bays": [], "at": 124},
}


async def test_core(tmp_path, monkeypatch, unused_tcp_port):
    (tmp_path / "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components", target_is_directory=True
    )
    hass = core.HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    frame.async_setup(hass)
    hass.config.skip_pip = True
    data = deepcopy(PRINT)

    async def current(*args):
        return deepcopy(data)

    async def no_directory(*args):
        raise Missing

    monkeypatch.setattr(Connection, "read", no_directory)
    monkeypatch.setattr(Connection, "status", current)
    try:
        assert await bootstrap.async_from_config_dict(
            {
                "homeassistant": {
                    "name": "Test",
                    "latitude": 0,
                    "longitude": 0,
                    "elevation": 0,
                    "time_zone": "UTC",
                    "country": "US",
                    "unit_system": "metric",
                },
                "http": {"server_host": ["127.0.0.1"], "server_port": unused_tcp_port},
            },
            hass,
        )
        await hass.async_start()
        flow = await hass.config_entries.flow.async_init("clawprint", context={"source": "user"})
        assert flow["type"] == "form"
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"password": code()}
        )
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state == config_entries.ConfigEntryState.LOADED
        entities = {
            s.entity_id: s.state for s in hass.states.async_all() if "clawprint" in s.entity_id
        }
        assert entities.get("sensor.clawprint_filament") == "on", entities
        assert entities["sensor.clawprint_spool_128_0"] == "31"
        assert hass.states.get("sensor.clawprint_spool_128_0").attributes["color"] == "#161616FF"
        assert entities["binary_sensor.clawprint_shortage"] == "on"
        assert entities["sensor.clawprint_ams_128_humidity"] == "13"
        assert entities["binary_sensor.clawprint_ams_128_drying"] == "on"
        assert entities["camera.clawprint_live"] == "idle"
        assert entities["event.clawprint_print"] == "unknown"
        state = hass.states.get
        coordinator = entry.runtime_data
        data["events"].append({"id": "a" * 64, "at": 123457, "type": "filamentRunout"})
        data["units"].append({"id": 0, "name": "Upper", "spools": []})
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state("binary_sensor.clawprint_ams_0_drying").state == "off"
        event = state("event.clawprint_print")
        assert event.attributes["event_type"] == "filament_runout"
        await coordinator.async_refresh()
        assert state(event.entity_id).state == event.state
        data.update(
            online=False,
            units=[],
            events=data["events"] + [{"id": "c" * 64, "at": 123470, "type": "offlineMidPrint"}],
        )
        await coordinator.async_refresh()
        assert state(event.entity_id).attributes["event_type"] == "offline_mid_print"
        assert state("binary_sensor.clawprint_online").state == "off"
        assert state("camera.clawprint_live").state == "idle"
        assert state("sensor.clawprint_filament").state == "unavailable"
        assert state("sensor.clawprint_spool_128_0").state == "unavailable"
        # Reconnect after transport loss. Don't replay a queued action in HA.
        coordinator.async_set_update_error(RuntimeError("test outage"))
        await hass.async_block_till_done()
        data["events"].append({"id": "d" * 64, "at": 123477, "type": "resumed"})
        await coordinator.async_refresh()
        assert state(event.entity_id).attributes["event_type"] == "offline_mid_print"
        flow = await hass.config_entries.flow.async_init("clawprint", context={"source": "user"})
        duplicate = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"password": code()}
        )
        assert duplicate["type"] == "abort" and duplicate["reason"] == "already_configured"
        flow = await hass.config_entries.flow.async_init(
            "clawprint", context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        data["instance"] = "11111111-1111-4111-8111-111111111111"
        wrong = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"password": code()}
        )
        assert wrong["type"] == "abort" and wrong["reason"] == "unique_id_mismatch"
        data["instance"] = STATUS["instance"]
        flow = await hass.config_entries.flow.async_init(
            "clawprint", context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"password": code()}
        )
        assert result["type"] == "abort" and result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.state == config_entries.ConfigEntryState.LOADED
        await exercise_upgrade(hass, entry, monkeypatch)
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await hass.async_stop(force=True)


async def exercise_upgrade(hass, entry, monkeypatch):
    """Add, reorder and revoke two identical units during a real Core session."""
    a = "a2130000-5000-4000-8100-111111111111"
    b = "b2130000-5000-4000-8100-111111111111"
    registry = er.async_get(hass)
    first = "sensor.clawprint_spool_128_0"
    second = "sensor.clawprint_b2130000_spool_128_0"
    original = registry.async_get(first)
    state = hass.states.get
    data = {a: deepcopy(PRINT), b: deepcopy(PRINT)}
    data[b]["units"][0]["spools"][0]["percent"] = 78
    data[b]["units"][0]["humidity"] = 28
    directory = [{"legacy": p == a, "id": p, "label": "H2C · " + p[:6]} for p in (b, a)]
    requested = []

    async def read(_self, _session, path, limit):
        requested.append(path)
        assert path == "/ha/printers"
        return json.dumps({"instance": STATUS["instance"], "printers": directory}).encode()

    async def current(_self, _session, instance, pid):
        assert instance == STATUS["instance"]
        return deepcopy(data[pid]) | {"printerID": pid}

    monkeypatch.setattr(Connection, "read", read)
    monkeypatch.setattr(Connection, "status", current)

    async def poll():
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    await poll()
    assert entry.data["original_printer"] == a
    assert registry.async_get(first).device_id == original.device_id
    assert registry.async_get(first).unique_id == original.unique_id
    assert state(first).state == "31"
    assert state(second).state == "78"
    extra_device = registry.async_get(second).device_id
    assert extra_device and extra_device != original.device_id
    assert state("sensor.clawprint_b2130000_ams_128_humidity").state == "28"
    assert state("camera.clawprint_b2130000_live").state == "idle"
    assert state("event.clawprint_b2130000_print").state == "unknown"
    second_camera = "camera.clawprint_b2130000_live"
    old = await async_get_stream_source(hass, second_camera)
    assert old is not None
    devices = dr.async_get(hass)
    devices.async_update_device(extra_device, name_by_user="Workshop")
    directory.reverse()
    directory[1]["label"] = "Upstairs"
    data[b]["events"].append({"id": "7" * 64, "at": 123495, "type": "finished"})
    before = state("event.clawprint_print").state
    await poll()
    assert devices.async_get(extra_device).name == "Upstairs"
    assert devices.async_get(extra_device).name_by_user == "Workshop"
    assert state("event.clawprint_print").state == before
    assert state("event.clawprint_b2130000_print").attributes["event_type"] == "finished"
    assert state(first).state == "31" and state(second).state == "78"
    directory.pop(0)
    await poll()
    assert state(first).state == "unavailable"
    assert state("camera.clawprint_live").state == "unavailable"
    assert state("binary_sensor.clawprint_online").state == "unavailable"
    assert state(second).state == "78"
    directory[:] = [{"legacy": True, "id": a, "label": "Renamed"}]
    await poll()
    assert state(first).state == "31"
    assert state(second).state == "unavailable"
    assert state("camera.clawprint_b2130000_live").state == "unavailable"
    assert requested == ["/ha/printers"] * 4
    directory.append({"legacy": False, "id": b, "label": "Upstairs"})
    await poll()
    new = await async_get_stream_source(hass, second_camera)
    assert new is not None and new != old
    data[b]["framesOnly"] = True
    unit = {"id": 1, "name": "AMS Lite", "humidityLevel": 3, "canDry": False, "spools": []}
    data[b]["units"].append(unit)
    await poll()
    prefix = "sensor.clawprint_b2130000_ams_1_"
    assert state(second_camera).state == "idle"
    assert not state(second_camera).attributes["supported_features"]
    assert await async_get_stream_source(hass, second_camera) is None
    assert state(prefix + "humidity_level").state == "3"
    assert state(prefix + "humidity") is None
    assert state(prefix + "target") is None
    assert state(prefix + "remaining") is None
    assert state("binary_sensor.clawprint_b2130000_ams_1_drying") is None
    unit.update(canDry=True, humidity=31)
    await poll()
    assert state(prefix + "humidity").state == "31"
    assert state(prefix + "remaining").state == "0"
    data[b]["camera"] = False
    await poll()
    assert state(second_camera).state == "unavailable"
    assert state("camera.clawprint_live").state == "idle"
    data[b].update(camera=True, online=False)
    await poll()
    assert state(second_camera).state == "unavailable"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(first).device_id == original.device_id
    assert state(first).state == "31"
