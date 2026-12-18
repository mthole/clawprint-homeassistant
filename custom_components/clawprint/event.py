"""Publish genuinely new print events, without replay after downtime."""

from time import time
from typing import ClassVar

from homeassistant.components.event import EventEntity
from homeassistant.core import callback

from .entity import PrinterEntity, discover

PARALLEL_UPDATES = 0
EVENT_TYPES = {
    "started": "started",
    "firstLayerDone": "first_layer_done",
    "paused": "paused",
    "resumed": "resumed",
    "failed": "failed",
    "canceled": "canceled",
    "finished": "finished",
    "filamentRunout": "filament_runout",
    "filamentShortage": "filament_shortage",
    "hmsWarning": "hms_warning",
    "offlineMidPrint": "offline_mid_print",
    "printingWithoutFilament": "printing_without_filament",
}


class Cursor:
    def __init__(self, events):
        self.ids = {event["id"] for event in events}
        self.last = time()

    def advance(self, events):
        current = {event["id"] for event in events}
        seen, self.ids = self.ids, current
        previous, self.last = self.last, time()
        # Rebaseline on reconnect, log rotation or a gap longer than the poll window.
        if (
            previous is None
            or self.last - previous > 60
            or (seen and not seen.intersection(current))
        ):
            return []
        new = []
        for event in events:
            if event["id"] not in seen and event["type"] in EVENT_TYPES:
                new.append(event)
                seen.add(event["id"])
        return new


class PrinterEvents(PrinterEntity, EventEntity):
    _attr_event_types: ClassVar[list[str]] = list(EVENT_TYPES.values())

    def __init__(self, c):
        super().__init__(c, "event", "print", "Print")
        self.cursor = Cursor(c.data["events"])

    @property
    def available(self):
        return self.printer.accessible

    @callback
    def _handle_coordinator_update(self):
        if not self.available:
            self.cursor.last = None
        else:
            events = self.cursor.advance(self.printer.data["events"])
            for event in events:
                self._trigger_event(EVENT_TYPES[event["type"]], {"reported_at": event["at"]})
                self.async_write_ha_state()
            if events:
                return
        self.async_write_ha_state()


async def async_setup_entry(hass, entry, async_add_entities):
    discover(entry, async_add_entities, lambda c: [PrinterEvents(c)])
