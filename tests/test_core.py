"""Load the real integration in a temporary, loopback-only HA Core instance."""

from copy import deepcopy
from pathlib import Path

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import frame

from custom_components.clawprint.client import Connection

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
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await hass.async_stop(force=True)
