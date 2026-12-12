"""The WIS2 station layer's moving parts (06_MAP_CONTRACT_WEATHER.md D23), in plain asyncio so the tests can drive
them with fakes; wis2_coordinator.py gives them the MQTT client, the HTTP session and the executor.

* BrokerFeed: one MQTT connection to a WMO Global Broker at a time, subscribed to the core topics. A connection that
  cannot be made moves on to the next broker; a lost one is tried again on the same broker first. Between attempts
  it waits BACKOFF_MIN_S, doubling to BACKOFF_MAX_S; the wait starts again from the minimum once a connection has
  stayed up a minute.
* HostPool: the files a notice only links to. Several hosts at once (max_hosts), one request per host at a time; a
  host answering 429 or 503 is left alone for its Retry-After (BLOCK_DEFAULT_S when absent); a link not fetched
  within LINK_MAX_AGE_S is dropped; at most max_queued links wait.
* DecodeQueue: files waiting to be decoded, decoded in batches, one batch at a time (bufr_obs keeps one decoder).

No Home Assistant imports.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter, deque
from typing import Any, AsyncContextManager, Awaitable, Callable
from urllib.parse import urlparse

from .wis2 import (BACKOFF_MAX_S, BACKOFF_MIN_S, BLOCK_DEFAULT_S, BROKERS, LINK_MAX_AGE_S, TOPICS)

_LOGGER = logging.getLogger(__name__)

STEADY_S = 60   # a connection up this long resets the back-off


class BrokerFeed:
    """connect(broker) -> an async context manager giving a session with `await subscribe(topic)` and
    `messages()`, an async iterator of (topic, payload bytes). on_message(topic, payload) is called for each."""

    def __init__(self, connect: Callable[[str], AsyncContextManager[Any]], on_message: Callable[[str, bytes], None],
                 *, brokers: tuple[str, ...] = BROKERS, topics: tuple[str, ...] = TOPICS,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._connect, self._on_message = connect, on_message
        self.brokers, self.topics = brokers, topics
        self._sleep, self._clock = sleep, clock
        self.broker: str | None = None      # the broker connected now, if any
        self.last_error: str | None = None
        self.attempts: Counter = Counter()

    async def run(self) -> None:
        i, delay = 0, BACKOFF_MIN_S
        while True:
            broker = self.brokers[i]
            self.attempts[broker] += 1
            up_at = None
            try:
                async with self._connect(broker) as session:
                    up_at = self._clock()
                    for topic in self.topics:
                        await session.subscribe(topic)
                    self.broker, self.last_error = broker, None
                    async for topic, payload in session.messages():
                        try:
                            self._on_message(topic, payload)
                        except Exception:   # noqa: BLE001 - one bad notice must not drop the connection
                            _LOGGER.debug("a WIS2 notice on %s could not be handled", topic, exc_info=True)
                self.last_error = "the broker closed the connection"
            except asyncio.CancelledError:
                self.broker = None
                raise
            except Exception as err:   # noqa: BLE001 - any failure is a reason to reconnect
                self.last_error = f"{type(err).__name__}: {err}"[:200]
            self.broker = None
            if up_at is None:
                i = (i + 1) % len(self.brokers)     # could not connect: try the next broker
            elif self._clock() - up_at >= STEADY_S:
                delay = BACKOFF_MIN_S               # it stayed up: start the back-off again
            _LOGGER.debug("WIS2 broker %s: %s; next attempt %s in %d s", broker, self.last_error,
                          self.brokers[i], delay)
            await self._sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX_S)


class HostPool:
    """fetch(href) -> (status, body or None, headers); deliver(body, meta) gets each file fetched."""

    def __init__(self, fetch: Callable[[str], Awaitable[tuple[int, bytes | None, dict[str, str]]]],
                 deliver: Callable[[bytes, dict[str, Any]], None], *, max_hosts: int = 8, max_queued: int = 5000,
                 max_age_s: float = LINK_MAX_AGE_S, clock: Callable[[], float] = time.monotonic,
                 tick_s: float = 5.0) -> None:
        self._fetch, self._deliver = fetch, deliver
        self.max_hosts, self.max_queued, self.max_age_s = max_hosts, max_queued, max_age_s
        self._clock, self._tick_s = clock, tick_s
        self._queues: dict[str, deque] = {}
        self._workers: dict[str, asyncio.Task] = {}
        self.blocked_until: dict[str, float] = {}
        self.counts: Counter = Counter()
        self._wake = asyncio.Event()

    def queued(self) -> int:
        return sum(len(q) for q in self._queues.values())

    def submit(self, href: str, meta: dict[str, Any]) -> bool:
        host = urlparse(href).netloc
        if not host:
            self.counts["bad_link"] += 1
            return False
        if self.queued() >= self.max_queued:
            self.counts["dropped_full"] += 1
            return False
        self._queues.setdefault(host, deque()).append((self._clock(), href, meta))
        self.counts["queued"] += 1
        self._wake.set()
        return True

    def _purge(self) -> None:
        now = self._clock()
        for host in list(self._queues):
            q = self._queues[host]
            while q and now - q[0][0] > self.max_age_s:
                q.popleft()
                self.counts["dropped_old"] += 1
            if not q and host not in self._workers:
                del self._queues[host]

    def _start_workers(self) -> None:
        now = self._clock()
        for host, q in list(self._queues.items()):
            if len(self._workers) >= self.max_hosts:
                return
            if q and host not in self._workers and self.blocked_until.get(host, 0) <= now:
                self._workers[host] = asyncio.create_task(self._work(host))

    async def _work(self, host: str) -> None:
        try:
            q = self._queues[host]
            while q:
                queued_at, href, meta = q.popleft()
                if self._clock() - queued_at > self.max_age_s:
                    self.counts["dropped_old"] += 1
                    continue
                try:
                    status, body, headers = await self._fetch(href)
                except asyncio.CancelledError:
                    raise
                except Exception:   # noqa: BLE001 - a failed request is counted, never raised
                    status, body, headers = 0, None, {}
                self.counts[f"status_{status}"] += 1
                if status == 200 and body:
                    self._deliver(body, meta)
                elif status in (429, 503):
                    self.blocked_until[host] = self._clock() + retry_after(headers)
                    return
        finally:
            self._workers.pop(host, None)
            self._wake.set()

    async def run(self) -> None:
        try:
            while True:
                self._purge()
                self._start_workers()
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), self._tick_s)
                except TimeoutError:
                    pass
        finally:
            for task in list(self._workers.values()):
                task.cancel()


def retry_after(headers: dict[str, str]) -> float:
    """Seconds from a Retry-After header given in seconds; BLOCK_DEFAULT_S when absent or not a number."""
    value = next((v for k, v in (headers or {}).items() if k.lower() == "retry-after"), None)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return BLOCK_DEFAULT_S
    return seconds if 0 <= seconds <= 86400 else BLOCK_DEFAULT_S


class DecodeQueue:
    """decode_batch(items) -> (results, counts), awaited one batch at a time; sink(results, counts) gets them."""

    def __init__(self, decode_batch: Callable[[list], Awaitable[tuple[list, dict]]],
                 sink: Callable[[list, dict], None], *, max_items: int = 5000, batch: int = 200,
                 linger_s: float = 2.0) -> None:
        self._decode, self._sink = decode_batch, sink
        self.max_items, self.batch, self.linger_s = max_items, batch, linger_s
        self._items: deque = deque()
        self._ready = asyncio.Event()
        self.counts: Counter = Counter()

    def put(self, data: bytes, meta: dict[str, Any]) -> bool:
        if len(self._items) >= self.max_items:
            self.counts["dropped_full"] += 1
            return False
        self._items.append((data, meta))
        self._ready.set()
        return True

    async def run(self) -> None:
        while True:
            await self._ready.wait()
            if len(self._items) < self.batch:
                await asyncio.sleep(self.linger_s)      # let a burst gather
            items = [self._items.popleft() for _ in range(min(self.batch, len(self._items)))]
            if not self._items:
                self._ready.clear()
            if not items:
                continue
            try:
                results, counts = await self._decode(items)
            except asyncio.CancelledError:
                raise
            except Exception:   # noqa: BLE001 - a failed batch loses only itself
                _LOGGER.debug("a WIS2 decode batch failed", exc_info=True)
                self.counts["failed_batches"] += 1
                continue
            self.counts["batches"] += 1
            self._sink(results, counts)
