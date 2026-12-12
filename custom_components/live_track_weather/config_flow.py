"""Config flow: nothing to ask. One entry covers the whole US.

The map shows every US alert and the card decides what is on screen. The options open as a menu of pages
(Weather SSOT 9.7): each page shows and saves only its own fields, so the others are never
resubmitted, and a new source is a new page in const.OPTION_PAGES. The pages: the poll interval; the places
watched for alerts (Weather SSOT item 334): home by default, people, device trackers and zones as the user adds
them, the CAP severity from which an alert turns a place's entity on, and airport stations only for the measured
weather (item 350); fire and smoke at the places (item 351): the user's own FIRMS and AirNow keys, the fire
distance and the smoke AQI; the map's layers: the regions the fire detections and air-quality sites cover (D19,
none by default) and the smallest earthquake on the point layer (item 352); and one page for each of the user's
own accounts: the KNMI key for radar over the Netherlands (item 278; left empty, RainViewer there), the GeoNames
username (item 352 step 4b; METAR weather where NWS has no station, the sea's name on "Depth at ...") and the
MET Norway Frost client ID (item 311; Svalbard and Jan Mayen station markers, measured weather in Norway and
Svalbard). Each key or account is checked once with its own service when it is new; left empty, that part is off.
Last, weather stations worldwide from WMO WIS2 (item 378, contract D23): one switch, off by default.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (BooleanSelector, EntitySelector, EntitySelectorConfig,
                                            NumberSelector, NumberSelectorConfig, NumberSelectorMode,
                                            SelectSelector, SelectSelectorConfig, SelectSelectorMode,
                                            TextSelector, TextSelectorConfig, TextSelectorType)

from .const import (
    CONF_AIRNOW_KEY,
    CONF_ALERT_THRESHOLD,
    CONF_FIRE_KM,
    CONF_FIRMS_KEY,
    CONF_FROST_ID,
    CONF_GEONAMES_USER,
    CONF_KNMI_KEY,
    CONF_MAP_REGIONS,
    CONF_OBSERVE_AIRPORTS_ONLY,
    CONF_QUAKE_MIN_MAG,
    CONF_SCAN_INTERVAL,
    CONF_SMOKE_AQI,
    CONF_WATCH_ENTITIES,
    CONF_WATCH_HOME,
    CONF_WIS2_STATIONS,
    DEFAULT_OBSERVE_AIRPORTS_ONLY,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WATCH_HOME,
    DEFAULT_WIS2_STATIONS,
    DOMAIN,
    MAP_REGIONS,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OPTION_PAGES,
    WATCH_DOMAINS,
)
from . import decline
from .hazards import FIRE_KM_DEFAULT, SMOKE_AQI_DEFAULT
from .places import DEFAULT_THRESHOLD, THRESHOLDS

_KEYS = (CONF_KNMI_KEY, CONF_FIRMS_KEY, CONF_AIRNOW_KEY, CONF_GEONAMES_USER, CONF_FROST_ID)
_SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


async def _check_key(hass: HomeAssistant, key: str, value: str) -> str | None:
    """One request to the key's own service; an error code, or None when it works."""
    if key == CONF_KNMI_KEY:
        from .knmi_relay import async_check_key
        return await async_check_key(hass, value)
    if key == CONF_FIRMS_KEY:
        from .hazard_keys import async_check_firms
        return await async_check_firms(hass, value)
    if key == CONF_AIRNOW_KEY:
        from .hazard_keys import async_check_airnow
        return await async_check_airnow(hass, value)
    if key == CONF_GEONAMES_USER:
        from .hazard_keys import async_check_geonames
        return await async_check_geonames(hass, value)
    if key == CONF_FROST_ID:
        from .frost_coordinator import async_check_id
        return await async_check_id(hass, value)
    return None


class LiveTrackWeatherFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        # Installations in Russia and Belarus are declined (decline.py).
        if await decline.async_declined(self.hass):
            return self.async_abort(reason="area_unavailable")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Live Track Weather", data={})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LiveTrackWeatherOptions()


class LiveTrackWeatherOptions(OptionsFlow):
    """A menu of pages; each page saves only its own fields onto the options as they are."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=list(OPTION_PAGES))

    # ------------------------------------------------------------------ the pages (one per OPTION_PAGES key)

    async def async_step_polling(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("polling", user_input)

    async def async_step_places(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("places", user_input)

    async def async_step_fire_smoke(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("fire_smoke", user_input)

    async def async_step_map_layers(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("map_layers", user_input)

    async def async_step_knmi(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("knmi", user_input)

    async def async_step_geonames(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("geonames", user_input)

    async def async_step_frost(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("frost", user_input)

    async def async_step_stations(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("stations", user_input)

    # ------------------------------------------------------------------ shared

    @staticmethod
    def _field(key: str, current: dict[str, Any]) -> tuple[Any, Any]:
        """(voluptuous marker, selector) for one option, its default the value saved now."""
        if key == CONF_SCAN_INTERVAL:
            return (vol.Required(key, default=current.get(key, DEFAULT_SCAN_INTERVAL)),
                    vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)))
        if key == CONF_WATCH_HOME:
            return vol.Required(key, default=current.get(key, DEFAULT_WATCH_HOME)), BooleanSelector()
        if key == CONF_WATCH_ENTITIES:
            return (vol.Optional(key, default=current.get(key, [])),
                    EntitySelector(EntitySelectorConfig(domain=list(WATCH_DOMAINS), multiple=True)))
        if key == CONF_ALERT_THRESHOLD:
            return (vol.Required(key, default=current.get(key, DEFAULT_THRESHOLD)),
                    SelectSelector(SelectSelectorConfig(options=list(THRESHOLDS), mode=SelectSelectorMode.DROPDOWN,
                                                        translation_key=CONF_ALERT_THRESHOLD)))
        if key == CONF_OBSERVE_AIRPORTS_ONLY:
            return vol.Required(key, default=current.get(key, DEFAULT_OBSERVE_AIRPORTS_ONLY)), BooleanSelector()
        if key == CONF_WIS2_STATIONS:
            return vol.Required(key, default=current.get(key, DEFAULT_WIS2_STATIONS)), BooleanSelector()
        if key == CONF_FIRE_KM:
            return (vol.Required(key, default=current.get(key, FIRE_KM_DEFAULT)),
                    NumberSelector(NumberSelectorConfig(min=5, max=150, step=1, unit_of_measurement="km",
                                                        mode=NumberSelectorMode.BOX)))
        if key == CONF_SMOKE_AQI:
            return (vol.Required(key, default=current.get(key, SMOKE_AQI_DEFAULT)),
                    NumberSelector(NumberSelectorConfig(min=25, max=300, step=1, mode=NumberSelectorMode.BOX)))
        if key == CONF_MAP_REGIONS:
            return (vol.Optional(key, default=current.get(key, [])),
                    SelectSelector(SelectSelectorConfig(options=list(MAP_REGIONS), multiple=True,
                                                        mode=SelectSelectorMode.LIST,
                                                        translation_key=CONF_MAP_REGIONS)))
        if key == CONF_QUAKE_MIN_MAG:
            return vol.Optional(key), NumberSelector(NumberSelectorConfig(min=0, max=9, step=0.1,
                                                                          mode=NumberSelectorMode.BOX))
        if key == CONF_GEONAMES_USER:
            return vol.Optional(key), TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
        if key in _KEYS:
            return vol.Optional(key), _SECRET
        raise KeyError(key)

    @staticmethod
    def _value(key: str, user_input: dict[str, Any]) -> Any:
        """One submitted field as it is stored (the same conversions the single form made)."""
        if key == CONF_WATCH_HOME:
            return bool(user_input.get(key, DEFAULT_WATCH_HOME))
        if key == CONF_OBSERVE_AIRPORTS_ONLY:
            return bool(user_input.get(key, DEFAULT_OBSERVE_AIRPORTS_ONLY))
        if key == CONF_WIS2_STATIONS:
            return bool(user_input.get(key, DEFAULT_WIS2_STATIONS))
        if key == CONF_WATCH_ENTITIES:
            return list(user_input.get(key) or [])
        if key == CONF_ALERT_THRESHOLD:
            return user_input.get(key, DEFAULT_THRESHOLD)
        if key == CONF_FIRE_KM:
            return int(user_input.get(key, FIRE_KM_DEFAULT))
        if key == CONF_SMOKE_AQI:
            return int(user_input.get(key, SMOKE_AQI_DEFAULT))
        if key == CONF_MAP_REGIONS:
            return [r for r in MAP_REGIONS if r in (user_input.get(key) or [])]
        return user_input[key]

    async def _page(self, page: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        fields = OPTION_PAGES[page]
        current = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(current)          # every other page's options stay exactly as they are
            for key in fields:
                if key in _KEYS:
                    value = (user_input.get(key) or "").strip()
                    if not value:
                        data.pop(key, None)                    # left empty: that part is off
                    elif value != (current.get(key) or ""):    # checked only when new
                        if err := await _check_key(self.hass, key, value):
                            errors[key] = err
                        else:
                            data[key] = value
                elif key == CONF_QUAKE_MIN_MAG:
                    # item 352: empty means every quake of the day on the map's point layer
                    if isinstance(user_input.get(key), (int, float)):
                        data[key] = float(user_input[key])
                    else:
                        data.pop(key, None)
                else:
                    data[key] = self._value(key, user_input)
            if not errors:
                return self.async_create_entry(data=data)
        schema = vol.Schema(dict(self._field(key, current) for key in fields))
        source = user_input if user_input is not None else current
        suggested = {k: source.get(k, "") for k in fields if k in _KEYS}
        if CONF_QUAKE_MIN_MAG in fields and isinstance(source.get(CONF_QUAKE_MIN_MAG), (int, float)):
            suggested[CONF_QUAKE_MIN_MAG] = source[CONF_QUAKE_MIN_MAG]
        return self.async_show_form(step_id=page, errors=errors,
                                    data_schema=self.add_suggested_values_to_schema(schema, suggested))
