"""Opsætning af Følgeseddel."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig

from .const import CONF_MAPPE, CONF_NOEGLE, DOMAIN, STANDARD_MAPPE


class FoelgeseddelConfigFlow(ConfigFlow, domain=DOMAIN):
    """Simpel opsætning uden felter. OneDrive sættes op under Konfigurer."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="Følgeseddel", data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FoelgeseddelOptionsFlow()


class FoelgeseddelOptionsFlow(OptionsFlow):
    """Konfigurer: OneDrive-nøglen fra rclone og stien til Følgeseddel-mappen."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        from . import onedrive

        entry = self.config_entry
        fejl: dict[str, str] = {}
        beskrivelse = {"fejltekst": ""}
        mappe = entry.data.get(CONF_MAPPE, STANDARD_MAPPE)

        if user_input is not None:
            mappe = "/".join(p for p in str(user_input.get(CONF_MAPPE) or "").replace("\\", "/").split("/") if p.strip())
            try:
                tekst = str(user_input.get(CONF_NOEGLE) or "").strip()
                if tekst:
                    noegle = onedrive.tolk_noegle(tekst)
                elif entry.data.get(CONF_NOEGLE):
                    noegle = entry.data[CONF_NOEGLE]
                else:
                    raise onedrive.OneDriveFejl("Indsæt nøglen fra rclone")
                gemt: dict = {}
                od = onedrive.OneDrive(noegle, gemt.update)
                info = await self.hass.async_add_executor_job(od.findes, mappe)
                if info is None:
                    raise onedrive.OneDriveFejl(f"Mappen \"{mappe}\" findes ikke i din OneDrive")
                if "folder" not in info:
                    raise onedrive.OneDriveFejl(f"\"{mappe}\" er ikke en mappe")
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_NOEGLE: gemt or od.noegle, CONF_MAPPE: mappe})
                return self.async_create_entry(data={})
            except onedrive.OneDriveFejl as err:
                fejl["base"] = "onedrive"
                beskrivelse["fejltekst"] = str(err)

        status = "✓ OneDrive er forbundet." if entry.data.get(CONF_NOEGLE) else "OneDrive er ikke forbundet endnu."
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Optional(CONF_NOEGLE, default=""): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Required(CONF_MAPPE, default=mappe): str,
            }),
            errors=fejl,
            description_placeholders={"status": status, **beskrivelse},
        )
