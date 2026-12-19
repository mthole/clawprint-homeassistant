"""Printer availability, pickup, shortage and AMS drying."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import PrinterEntity, discover

PARALLEL_UPDATES = 0


class Flag(PrinterEntity, BinarySensorEntity):
    def __init__(self, coordinator, key, name, read, *, kind=None, uid=None):
        super().__init__(coordinator, "binary_sensor", key, name, uid=uid)
        self.read = read
        self._attr_device_class = kind

    @property
    def is_on(self):
        return self.read(self.record) if self.record else None


class Online(Flag):
    @property
    def available(self):
        return self.printer.accessible


def for_unit(c, unit):
    if not unit.get("canDry", True):
        return
    yield Flag(
        c,
        f"ams_{unit['id']}_drying",
        unit["name"] + " drying",
        lambda u: u.get("drying", {}).get("minutesLeft", 0) > 0 if u.get("canDry", True) else None,
        uid=unit["id"],
        kind=BinarySensorDeviceClass.RUNNING,
    )


def shortage(d):
    status = d.get("supply", {}).get("status")
    if status not in ("short", "enough"):
        return None
    return status == "short"


def printer_entities(c):
    return [
        Online(
            c,
            "online",
            "Printer connected",
            lambda d: d["online"],
            kind=BinarySensorDeviceClass.CONNECTIVITY,
        ),
        Flag(c, "picked_up", "Print collected", lambda d: d.get("pickedUp")),
        Flag(
            c,
            "shortage",
            "Predicted filament shortage",
            shortage,
            kind=BinarySensorDeviceClass.PROBLEM,
        ),
    ]


async def async_setup_entry(hass, entry, async_add_entities):
    discover(entry, async_add_entities, printer_entities, for_unit)
