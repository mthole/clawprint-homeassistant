"""One device per printer. Keep bay identifiers stable across restarts."""

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ClawprintCoordinator
from .const import DOMAIN


class PrinterEntity(CoordinatorEntity[ClawprintCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator, platform, key, name, *, uid=None, bay=None):
        super().__init__(coordinator)
        self.uid = uid
        self.bay = bay
        self._attr_unique_id = f"{coordinator.instance}_{key}"
        self._attr_name = name
        self.entity_id = f"{platform}.clawprint_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.instance)},
            name=coordinator.data["name"],
            manufacturer="Clawprint",
            model="Printer server",
        )

    @property
    def record(self):
        data = self.coordinator.data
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
        return super().available and self.coordinator.data["online"] and bool(self.record)


def discover(entry, add, unit_factory, spool_factory=None):
    """Discover a new AMS even when the printer was offline at setup."""
    coordinator = entry.runtime_data
    known = set()

    @callback
    def refresh():
        if not coordinator.last_update_success:
            return
        new = []
        for unit in coordinator.data["units"]:
            uid = unit["id"]
            if uid not in known:
                new.extend(unit_factory(coordinator, unit))
                known.add(uid)
            if spool_factory:
                for spool in unit["spools"]:
                    if spool["key"] not in known:
                        new.extend(spool_factory(coordinator, unit, spool))
                        known.add(spool["key"])
        if new:
            add(new)

    refresh()
    entry.async_on_unload(coordinator.async_add_listener(refresh))
