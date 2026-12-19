"""One device per printer. Keep bay identifiers stable across restarts."""

from dataclasses import dataclass

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ClawprintCoordinator
from .client import PRIMARY
from .const import DOMAIN


@dataclass(frozen=True)
class Printer:
    """A stable view of exactly one authorized row in the installation poll."""

    coordinator: ClawprintCoordinator
    key: str

    @property
    def data(self):
        return self.coordinator.data.get(self.key, {})

    @property
    def accessible(self):
        return self.coordinator.last_update_success and bool(self.data)

    @property
    def printer_id(self):
        return self.data.get("printerID")

    @property
    def namespace(self):
        # The installation UUID remains a permanent alias of the legacy printer.
        # Preserve the HA device, registry entries, history and user renames.
        base = self.coordinator.instance
        return base if self.key == PRIMARY else f"{base}_{self.key}"


class PrinterEntity(CoordinatorEntity[ClawprintCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator, platform, key, name, *, uid=None, bay=None):
        self.printer = coordinator
        super().__init__(self.printer.coordinator)
        self.uid = uid
        self.bay = bay
        self._attr_unique_id = f"{self.printer.namespace}_{key}"
        self._attr_name = name
        suffix = "" if self.printer.key == PRIMARY else self.printer.key[:8] + "_"
        self.entity_id = f"{platform}.clawprint_{suffix}{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.printer.namespace)},
            name=coordinator.data["name"],
            manufacturer="Clawprint",
            model="Printer server",
        )

    @property
    def record(self):
        data = self.printer.data
        if not data:
            return {}
        if self.uid is None:
            return data
        for unit in data["units"]:
            if self.uid == unit["id"]:
                if self.bay is None:
                    return unit
                return next((s for s in unit["spools"] if s["key"] == self.bay), {})
        return {}

    @property
    def available(self):
        return self.printer.accessible and self.printer.data["online"] and bool(self.record)


def discover(entry, add, printer_factory, unit_factory=None, spool_factory=None):
    """Add new devices and AMS bays without resetting other entities' state."""
    coordinator = entry.runtime_data
    known = set()
    labels = {}

    @callback
    def refresh():
        if not coordinator.last_update_success:
            return
        new = []
        for key, data in coordinator.data.items():
            printer = Printer(coordinator, key)
            if labels.get(key) != data["name"]:
                devices = dr.async_get(coordinator.hass)
                device = devices.async_get_device(identifiers={(DOMAIN, printer.namespace)})
                if device is not None and device.name != data["name"]:
                    devices.async_update_device(device.id, name=data["name"])
                labels[key] = data["name"]
            if (key,) not in known:
                new.extend(printer_factory(printer))
                known.add((key,))
            if unit_factory is None:
                continue
            for unit in data["units"]:
                uid = unit["id"]
                # A later report can reveal additional sensors or a dryer.
                signature = (key, uid, frozenset(unit), unit.get("canDry"))
                if signature not in known:
                    for entity in unit_factory(printer, unit):
                        if entity.unique_id not in known:
                            new.append(entity)
                            known.add(entity.unique_id)
                    known.add(signature)
                if spool_factory:
                    for spool in unit["spools"]:
                        slot = (key, uid, spool["key"])
                        if slot not in known:
                            new.extend(spool_factory(printer, unit, spool))
                            known.add(slot)
        if new:
            add(new)

    refresh()
    entry.async_on_unload(coordinator.async_add_listener(refresh))
