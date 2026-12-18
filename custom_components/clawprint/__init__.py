"""Read-only local Home Assistant support for Clawprint."""

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import Connection, InvalidResponse, Offline, Unauthorized, parse_code
from .const import DOMAIN, INTERVAL

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT, Platform.CAMERA]


class ClawprintCoordinator(DataUpdateCoordinator[dict]):
    """One request per server for printer, AMS, balances and history."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: Connection):
        super().__init__(
            hass,
            logging.getLogger(__name__),
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=INTERVAL),
        )
        self.client = client
        self.session = async_get_clientsession(hass)
        self.instance = entry.unique_id

    async def _async_update_data(self):
        try:
            return await self.client.status(self.session, self.instance)
        except Unauthorized:
            raise ConfigEntryAuthFailed("Generate a new Home Assistant viewer code") from None
        except InvalidResponse:
            raise UpdateFailed("Unexpected Clawprint server or status format") from None
        except Offline:
            raise UpdateFailed("Could not reach the verified Clawprint endpoint") from None


type ClawprintEntry = ConfigEntry[ClawprintCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ClawprintEntry) -> bool:
    client = await hass.async_add_executor_job(Connection, parse_code(entry.data[CONF_PASSWORD]))
    coordinator = ClawprintCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ClawprintEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
