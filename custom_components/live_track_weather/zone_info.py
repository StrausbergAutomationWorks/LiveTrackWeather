"""Click text for the US alerts' zones, fetched on a click (contract D12 as amended 2026-12-08, Weather SSOT
item 367).

The alerts sensor carries `zone_info_url`, a path that never changes. When a viewer clicks a zone, the card
asks `<zone_info_url>/<key>` with the viewer's own sign-in and shows the answer, `{"title", "text"}`. The text
changes far more often than the zones do, so it is never put in the attributes: Home Assistant resends the
whole state on any attribute change.

The answer is built from the last /alerts/active document the coordinator already holds: a click never sends a
request to NWS. A key that is not in `zones` now, or a sensor that is unavailable, answers 404.
"""

from __future__ import annotations

from aiohttp import web

from homeassistant.helpers.http import KEY_HASS, HomeAssistantView

from .alerts import valid_key, zone_answer
from .const import DOMAIN, ZONE_INFO_PATH
from .coordinator import WeatherCoordinator


class ZoneInfoView(HomeAssistantView):
    """`ZONE_INFO_PATH/<key>`, where a key holds one slash (`forecast/ILZ014`). Signed in only."""

    url = ZONE_INFO_PATH + "/{key:.+}"
    name = f"api:{DOMAIN}:zone_info"
    requires_auth = True

    async def get(self, request: web.Request, key: str) -> web.Response:
        if not valid_key(key):
            return web.Response(status=404)
        hass = request.app[KEY_HASS]
        for coordinator in list(hass.data.get(DOMAIN, {}).values()):
            if not isinstance(coordinator, WeatherCoordinator) or not coordinator.last_update_success:
                continue
            answer = zone_answer(coordinator.data or {}, key)
            if answer is not None:
                # The card keeps an answer for 60 s itself (D12); a browser cache on top would double that.
                return self.json(answer, headers={"Cache-Control": "no-store"})
        return web.Response(status=404)
