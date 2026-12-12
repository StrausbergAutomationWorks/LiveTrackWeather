"""The WIS2 station layer (06_MAP_CONTRACT_WEATHER.md D23): Home Assistant's side of it.

Only with the option `wis2_stations` on. Then: one MQTT connection to a WMO Global Broker (wis2_feed.BrokerFeed
over aiomqtt, TLS with Home Assistant's own client context), the linked files fetched by wis2_feed.HostPool with
Home Assistant's HTTP session, decoded by wis2_feed.DecodeQueue in the executor, held in a wis2.StationStore. Every
BUILD_S the point file is rebuilt in the executor, in the unit system Home Assistant uses at that moment, and served
by firemap_coordinator.PointsView under the layer "wis2_stations". The held stations are written to
.storage/saw_wis2_stations every SAVE_S (wis2.save_plan), by Home Assistant's final write at shutdown, and at
once when the entry unloads, so a restart does not empty the map. WMO's register (OSCAR/Surface) is
fetched by this install when its copy in .storage/saw_oscar_stations is missing or a month old; a failed fetch
keeps the last good copy and is tried again the next day.

Off: no connection, no download, no register fetch, and the publisher is unavailable (D19 rule 8).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
import aiomqtt

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util.ssl import client_context
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from . import firemap, wis2, wmo_stations
from .const import CONF_WIS2_STATIONS, DOMAIN, MAP_POINTS_PATH, USER_AGENT
from .firemap_coordinator import _files
from .wis2_feed import BrokerFeed, DecodeQueue, HostPool

_LOGGER = logging.getLogger(__name__)
FETCH_TIMEOUT = 30          # one linked file
FETCH_MAX_BYTES = 5_000_000 # a station file is kilobytes; a bulletin tens of them
OSCAR_TIMEOUT = 300         # the register's fixed-station search answers tens of MB
OSCAR_CHECK_S = 3600        # how often the register's age is looked at


def wanted(entry: ConfigEntry) -> bool:
    return bool(entry.options.get(CONF_WIS2_STATIONS, False))


class _Session:
    """aiomqtt's client as wis2_feed.BrokerFeed wants it."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def subscribe(self, topic: str) -> None:
        await self._client.subscribe(topic, qos=0)

    async def messages(self):
        async for m in self._client.messages:
            payload = m.payload
            if isinstance(payload, str):
                payload = payload.encode("utf-8")
            elif not isinstance(payload, (bytes, bytearray)):
                continue
            yield m.topic.value, bytes(payload)


class Wis2Stations(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_{wis2.LAYER}",
                         update_interval=timedelta(seconds=wis2.BUILD_S))
        self.entry = entry
        self._session = async_get_clientsession(hass)
        self.store = wis2.StationStore()
        self.index: dict[str, Any] | None = None
        self._oscar_doc: Any = None
        self._oscar_failed_at = 0.0
        self._save_due: float | None = None
        self._loaded = False
        self._stations_store: Store[dict[str, Any]] = Store(hass, 1, wis2.STATIONS_STORE_KEY)
        self._oscar_store: Store[dict[str, Any]] = Store(hass, 1, wis2.OSCAR_STORE_KEY)
        self.counts: Counter = Counter()
        self.feed = BrokerFeed(self._connect, self._on_message)
        self.pool = HostPool(self._fetch, self._deliver)
        self.decoder = DecodeQueue(self._decode_batch, self._sink)

    # ------------------------------------------------------------------ start

    async def async_start(self) -> None:
        """Read back what .storage holds, start the feed, the pool, the decoder and the register's check, then build
        the first file at once (the held stations, after a restart)."""
        held = await self._stations_store.async_load()
        self.store = wis2.StationStore.from_json(held, time.time())
        self._loaded = True
        self.entry.async_on_unload(self._async_write_now)
        self._oscar_doc = await self._oscar_store.async_load()
        if isinstance(self._oscar_doc, dict) and isinstance(self._oscar_doc.get("index"), dict):
            self.index = self._oscar_doc["index"]
        for name, coro in (("feed", self.feed.run()), ("downloads", self.pool.run()),
                           ("decoder", self.decoder.run()), ("register", self._register_loop())):
            self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN} wis2 {name}")
        await self.async_refresh()

    # ------------------------------------------------------------------ the feed

    @contextlib.asynccontextmanager
    async def _connect(self, broker: str):
        client = aiomqtt.Client(broker, wis2.PORT, username=wis2.USERNAME, password=wis2.PASSWORD,
                                identifier=f"ltw-{secrets.token_hex(6)}", protocol=aiomqtt.ProtocolVersion.V5,
                                tls_context=client_context(), keepalive=60, timeout=30,
                                max_queued_incoming_messages=20000)
        async with client:
            yield _Session(client)

    @callback
    def _on_message(self, topic: str, payload: bytes) -> None:
        try:
            body = json.loads(payload)
        except ValueError:
            self.counts["bad_notice"] += 1
            return
        n = wis2.parse_notification(topic, body)
        if n is None:
            self.counts["not_taken"] += 1
            return
        self.counts["notices"] += 1
        meta = {"centre": n["centre"], "point": n["point"]}
        if n["data"] is not None:
            self.decoder.put(n["data"], meta)
        else:
            self.pool.submit(n["href"], meta)

    async def _fetch(self, href: str) -> tuple[int, bytes | None, dict[str, str]]:
        try:
            async with self._session.get(href, headers={"User-Agent": USER_AGENT},
                                         timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT)) as resp:
                if resp.status != 200:
                    return resp.status, None, dict(resp.headers)
                # read whole, chunk by chunk (StreamReader.read(n) may hand back less than the body), and give up on a
                # file past the cap
                chunks, size = [], 0
                async for chunk in resp.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > FETCH_MAX_BYTES:
                        return 0, None, {}
                    chunks.append(chunk)
                return 200, b"".join(chunks), dict(resp.headers)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return 0, None, {}

    @callback
    def _deliver(self, body: bytes, meta: dict[str, Any]) -> None:
        self.decoder.put(body, meta)

    async def _decode_batch(self, items: list) -> tuple[list, dict]:
        return await self.hass.async_add_executor_job(wis2.decode_batch, items)

    @callback
    def _sink(self, results: list, counts: dict) -> None:
        now = time.time()
        self.counts.update(counts)
        for records, meta in results:
            self.counts["kept"] += self.store.add(records, meta, now)

    # ------------------------------------------------------------------ WMO's register

    async def _register_loop(self) -> None:
        while True:
            now = time.time()
            if wis2.oscar_due(self._oscar_doc, now) and now - self._oscar_failed_at >= wis2.OSCAR_RETRY_S:
                await self._fetch_register(now)
            await asyncio.sleep(OSCAR_CHECK_S)

    async def _fetch_register(self, now: float) -> None:
        pages = []
        for url in wmo_stations.oscar_urls():
            try:
                async with self._session.get(url, headers={"User-Agent": USER_AGENT},
                                             timeout=aiohttp.ClientTimeout(total=OSCAR_TIMEOUT)) as resp:
                    if resp.status != 200:
                        raise ValueError(f"HTTP {resp.status}")
                    raw = await resp.read()
                pages.append(await self.hass.async_add_executor_job(json.loads, raw))
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                self._oscar_failed_at = now
                _LOGGER.warning("WMO's station register did not answer (%s); stations without a position of their "
                                "own wait for it, tried again tomorrow", type(err).__name__)
                return
        index = await self.hass.async_add_executor_job(wmo_stations.build_index, pages)
        if not index.get("wigos"):
            self._oscar_failed_at = now
            _LOGGER.warning("WMO's station register listed no stations; tried again tomorrow")
            return
        self._oscar_doc = {"fetched": now, "index": index}
        self.index = index
        await self._oscar_store.async_save(self._oscar_doc)
        _LOGGER.info("WMO's station register: %d stations", len(index["wigos"]))

    async def _async_write_now(self) -> None:
        """At unload (a reload, or the switch turned off): write the held stations at once, which also drops a
        pending delayed write, so a later write of this instance cannot replace what the next one wrote."""
        if self._loaded:
            await self._stations_store.async_save(self.store.to_json())

    # ------------------------------------------------------------------ the point file

    def _system(self) -> str:
        return wis2.US if self.hass.config.units is US_CUSTOMARY_SYSTEM else wis2.METRIC

    async def _async_update_data(self) -> dict[str, Any]:
        now = time.time()
        self.store.expire(now)
        system = self._system()
        reports = self.store.snapshot()
        points, columns, placed = await self.hass.async_add_executor_job(wis2.build, reports, self.index, system)
        meta = {"source": "WMO WIS2", "units": system, "stations": placed["stations"]}
        digest, gz = await self.hass.async_add_executor_job(firemap.point_file, points, columns, meta)
        files = _files(self.hass)
        prev = files.get(wis2.LAYER)
        files[wis2.LAYER] = (digest, gz)
        if prev and prev[0] != digest:
            files[f"{wis2.LAYER}:prev"] = prev
        # The document is built here, in the event loop, where the store changes (Store encodes it in the loop too:
        # serialize_in_event_loop defaults to True). Written at the planned time, or by the final write at shutdown.
        doc = self.store.to_json()
        delay, self._save_due = wis2.save_plan(self.hass.loop.time(), self._save_due)
        self._stations_store.async_delay_save(lambda: doc, delay)
        return {"count": len(points), "url": f"{MAP_POINTS_PATH}/{wis2.LAYER}/{digest}",
                "styles": wis2.styles(system), "placed": placed,
                "updated": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ! PERMANENT from first install (contract D23): sensor.live_track_weather_wis2_stations, unique id <entry>_wis2_stations.
WIS2_SENSOR_KEY = "wis2_stations"
WIS2_SENSOR_NAME = "Weather stations (WMO WIS2)"
WIS2_ENTITY_ID = f"sensor.{DOMAIN}_{WIS2_SENSOR_KEY}"


class Wis2StationsSensor(SensorEntity):
    """The D19 publisher of the station dots. Always created; unavailable while the option is off, so it draws
    nothing then. The state is the number of dots, recorded."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "stations"
    _attr_icon = "mdi:thermometer-lines"
    _attr_attribution = wis2.ATTRIBUTION
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"points_url", "point_styles", "updated", "broker", "reason", "placed"})

    def __init__(self, coordinator: Wis2Stations | None, entry: ConfigEntry, device_info: Any) -> None:
        self.coordinator = coordinator
        self.entity_id = WIS2_ENTITY_ID
        self._attr_unique_id = f"{entry.entry_id}_{WIS2_SENSOR_KEY}"
        self._attr_name = WIS2_SENSOR_NAME
        self._attr_device_info = device_info

    async def async_added_to_hass(self) -> None:
        if self.coordinator is not None:
            self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.coordinator is not None

    @property
    def native_value(self) -> int | None:
        return ((self.coordinator.data or {}).get("count")) if self.coordinator else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        if c is None:
            return {}
        d = c.data or {}
        attrs = {"points_url": d.get("url"), "point_styles": d.get("styles") or wis2.styles(c._system()),
                 "point_order": wis2.POINT_ORDER, "layer_default": "off", "updated": d.get("updated"),
                 "broker": c.feed.broker, "placed": d.get("placed")}
        if c.feed.broker is None and c.feed.last_error:
            attrs["reason"] = c.feed.last_error
        return attrs
