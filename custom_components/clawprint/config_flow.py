"""Connect to one server with a separately revocable read-only viewer."""

import ssl

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import Connection, InvalidResponse, Offline, Unauthorized, parse_code
from .const import DOMAIN


class ClawprintConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        return await self._connect("user", user_input)

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self._connect("reconfigure", user_input, self._get_reconfigure_entry())

    async def async_step_reauth(self, entry_data) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> ConfigFlowResult:
        return await self._connect("reauth_confirm", user_input, self._get_reauth_entry())

    async def _connect(self, step, values, entry=None) -> ConfigFlowResult:
        errors = {}
        if values is not None:
            try:
                doc = parse_code(values[CONF_PASSWORD])
                client = await self.hass.async_add_executor_job(Connection, doc)
                status = await client.installation(
                    async_get_clientsession(self.hass),
                    original=entry.data.get("original_printer") if entry else None,
                )
            except ValueError, ssl.SSLError:
                errors["base"] = "invalid_code"
            except Unauthorized:
                errors["base"] = "invalid_auth"
            except Offline:
                errors["base"] = "cannot_connect"
            except InvalidResponse:
                errors["base"] = "invalid_response"
            else:
                await self.async_set_unique_id(status["instance"])
                data = {CONF_PASSWORD: values[CONF_PASSWORD].strip()}
                original = status.get("original") or (
                    entry.data.get("original_printer") if entry else None
                )
                if original:
                    data["original_printer"] = original
                if entry is not None:
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(entry, data=data)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=status["name"], data=data)
        return self.async_show_form(
            step_id=step,
            data_schema=probatio.Schema({probatio.Required(probatio.Secret(CONF_PASSWORD)): str}),
            errors=errors,
        )
