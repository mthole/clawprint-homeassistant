"""Spool levels, print status and dryer measurements."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfMass, UnitOfTemperature, UnitOfTime

from .entity import PrinterEntity, discover

PARALLEL_UPDATES = 0


class Reading(PrinterEntity, SensorEntity):
    def __init__(
        self,
        coordinator,
        key,
        name,
        read,
        *,
        unit=None,
        kind=None,
        measurement=False,
        attrs=None,
        **kwargs,
    ):
        super().__init__(coordinator, "sensor", key, name, **kwargs)
        self.read = read
        self.attrs = attrs
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = kind
        if measurement:
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        return self.read(self.record) if self.record else None

    @property
    def extra_state_attributes(self):
        return self.attrs(self.record) if self.attrs and self.record else None


def unit_sensors(c, unit):
    uid, name = unit["id"], unit["name"]
    key = f"ams_{uid}_"
    if "humidity" in unit or "canDry" not in unit:
        yield Reading(
            c,
            key + "humidity",
            name + " humidity",
            lambda u: u.get("humidity"),
            uid=uid,
            unit=PERCENTAGE,
            kind=SensorDeviceClass.HUMIDITY,
            measurement=True,
        )
    elif "humidityLevel" in unit:
        # An ordinal level isn't a percentage and must never enter an RH graph.
        yield Reading(
            c,
            key + "humidity_level",
            name + " humidity level",
            lambda u: u.get("humidityLevel"),
            uid=uid,
        )
    if "temperature" in unit or "canDry" not in unit:
        yield Reading(
            c,
            key + "temperature",
            name + " temperature",
            lambda u: u.get("temperature"),
            uid=uid,
            unit=UnitOfTemperature.CELSIUS,
            kind=SensorDeviceClass.TEMPERATURE,
            measurement=True,
        )
    if not unit.get("canDry", True):
        return
    yield Reading(
        c,
        key + "target",
        name + " drying target",
        lambda u: u.get("drying", {}).get("temperature"),
        uid=uid,
        unit=UnitOfTemperature.CELSIUS,
        kind=SensorDeviceClass.TEMPERATURE,
    )
    yield Reading(
        c,
        key + "remaining",
        name + " drying time remaining",
        lambda u: u.get("drying", {}).get("minutesLeft", 0) if u.get("canDry", True) else None,
        uid=uid,
        unit=UnitOfTime.MINUTES,
        kind=SensorDeviceClass.DURATION,
    )


def spool_attributes(s):
    attrs = {k: s.get(k) for k in ("active", "material", "occupied", "grams", "capacity", "source")}
    attrs["color"] = "#" + s["color"].lstrip("#") if s.get("color") else None
    return attrs


def spool_sensors(c, unit, s):
    bay = s["key"]
    key = "spool_" + bay.replace(":", "_")
    name = f"{unit['name']} bay {s['number']}"
    yield Reading(
        c,
        key,
        name + " remaining",
        lambda s: s.get("percent"),
        uid=unit["id"],
        bay=bay,
        unit=PERCENTAGE,
        measurement=True,
        attrs=spool_attributes,
    )
    yield Reading(
        c,
        key + "_grams",
        name + " mass",
        lambda s: s.get("grams"),
        uid=unit["id"],
        bay=bay,
        unit=UnitOfMass.GRAMS,
        kind=SensorDeviceClass.WEIGHT,
        measurement=True,
    )


class Filament(Reading):
    """Preserve the read-only dashboard contract, including its freshness check."""

    @property
    def available(self):
        return super().available and "policy" in self.record


def printer_entities(c):
    return [
        Reading(c, "phase", "Print phase", lambda d: d.get("phase")),
        Reading(c, "progress", "Print progress", lambda d: d.get("percent"), unit=PERCENTAGE),
        Reading(
            c,
            "supply",
            "Filament check",
            lambda d: d.get("supply", {}).get("status"),
            attrs=lambda d: d.get("supply"),
        ),
        Filament(
            c,
            "filament",
            "Automatic drying",
            lambda d: "on" if d.get("policy", {}).get("enabled") else "off",
            attrs=lambda d: d.get("policy"),
        ),
    ]


async def async_setup_entry(hass, entry, async_add_entities):
    discover(entry, async_add_entities, printer_entities, unit_sensors, spool_sensors)
