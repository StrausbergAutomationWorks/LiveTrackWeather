"""The WIS2 layer's moving parts (contract D23), driven with fakes: the broker rotation and back-off, the download
pool's per-host rules, and the decode queue."""

import asyncio
import contextlib
import unittest

from _load import load

feed = load("wis2_feed")
wis2 = load("wis2")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeSession:
    def __init__(self, messages, stay_s, clock, fail_after=None):
        self.subscribed, self._messages, self._stay, self._clock, self._fail = [], messages, stay_s, clock, fail_after

    async def subscribe(self, topic):
        self.subscribed.append(topic)

    async def messages(self):
        for m in self._messages:
            yield m
        self._clock.t += self._stay
        if self._fail:
            raise self._fail


class Script:
    """connect(broker): each attempt takes the next plan entry: "refuse", or (messages, seconds up, error or None)."""

    def __init__(self, plan, clock):
        self.plan, self.clock, self.tried, self.sessions = list(plan), clock, [], []

    def __call__(self, broker):
        self.tried.append(broker)
        step = self.plan.pop(0) if self.plan else "refuse"

        @contextlib.asynccontextmanager
        async def cm():
            if step == "refuse":
                raise OSError("refused")
            msgs, stay, err = step
            s = FakeSession(msgs, stay, self.clock, err)
            self.sessions.append(s)
            yield s
        return cm()


async def run_feed(plan, sleeps_wanted, brokers=("a", "b", "c")):
    clock = Clock()
    got, sleeps = [], []
    script = Script(plan, clock)
    stop = asyncio.Event()

    async def sleep(s):
        sleeps.append(s)
        if len(sleeps) >= sleeps_wanted:
            stop.set()
            await asyncio.Event().wait()

    f = feed.BrokerFeed(script, lambda t, p: got.append((t, p)), brokers=brokers, topics=("t1", "t2"),
                        sleep=sleep, clock=clock)
    task = asyncio.create_task(f.run())
    await stop.wait()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    return script, got, sleeps, f


class TestBrokerFeed(unittest.IsolatedAsyncioTestCase):
    async def test_subscribes_and_delivers(self):
        script, got, _, _ = await run_feed([([("t", b"1"), ("t", b"2")], 5, None)], 1)
        self.assertEqual(script.sessions[0].subscribed, ["t1", "t2"])
        self.assertEqual(got, [("t", b"1"), ("t", b"2")])

    async def test_refused_moves_to_next_broker_and_doubles(self):
        script, _, sleeps, _ = await run_feed(["refuse"] * 9, 9)
        self.assertEqual(script.tried, ["a", "b", "c", "a", "b", "c", "a", "b", "c"])
        self.assertEqual(sleeps, [5, 10, 20, 40, 80, 160, 320, 600, 600])

    async def test_lost_retries_same_broker(self):
        script, _, sleeps, _ = await run_feed([([], 5, OSError("lost")), ([], 5, None), "refuse"], 3)
        self.assertEqual(script.tried, ["a", "a", "a"])
        self.assertEqual(sleeps, [5, 10, 20])

    async def test_steady_connection_resets_backoff(self):
        script, _, sleeps, _ = await run_feed(["refuse", "refuse", ([], 61, OSError("lost")), "refuse"], 4)
        self.assertEqual(script.tried, ["a", "b", "c", "c"])
        self.assertEqual(sleeps, [5, 10, 5, 10])

    async def test_a_bad_notice_does_not_drop_the_connection(self):
        got = []

        def handler(t, p):
            if p == b"bad":
                raise ValueError("bad")
            got.append(p)
        clock = Clock()
        script = Script([([("t", b"bad"), ("t", b"ok")], 1, None)], clock)
        done = asyncio.Event()

        async def sleep(s):
            done.set()
            await asyncio.Event().wait()
        f = feed.BrokerFeed(script, handler, brokers=("a",), topics=("t",), sleep=sleep, clock=clock)
        task = asyncio.create_task(f.run())
        await done.wait()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self.assertEqual(got, [b"ok"])

    async def test_broker_and_error_reported(self):
        _, _, _, f = await run_feed(["refuse"], 1)
        self.assertIsNone(f.broker)
        self.assertIn("refused", f.last_error)


class Fetcher:
    def __init__(self, answers, gate=None):
        self.answers, self.calls, self.active, self.max_active, self.gate = answers, [], {}, {}, gate

    async def __call__(self, href):
        host = href.split("/")[2]
        self.calls.append(href)
        self.active[host] = self.active.get(host, 0) + 1
        self.max_active["*"] = max(self.max_active.get("*", 0), sum(self.active.values()))
        self.max_active[host] = max(self.max_active.get(host, 0), self.active[host])
        await asyncio.sleep(0.01)
        if self.gate:
            await self.gate.wait()
        self.active[host] -= 1
        a = self.answers.get(href, (200, b"BUFR" + href.encode(), {}))
        if isinstance(a, Exception):
            raise a
        return a


async def drain(pool, until, timeout=2.0):
    task = asyncio.create_task(pool.run())
    try:
        async with asyncio.timeout(timeout):
            while not until():
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


class TestHostPool(unittest.IsolatedAsyncioTestCase):
    async def test_one_request_per_host_and_hosts_in_parallel(self):
        got = []
        f = Fetcher({})
        pool = feed.HostPool(f, lambda b, m: got.append(m["n"]), max_hosts=3, tick_s=0.01)
        n = 0
        for host in ("h1", "h2", "h3", "h4"):
            for _ in range(3):
                n += 1
                pool.submit(f"https://{host}/f{n}", {"n": n})
        await drain(pool, lambda: len(got) == 12)
        self.assertEqual(sorted(got), list(range(1, 13)))
        self.assertTrue(all(f.max_active[h] == 1 for h in ("h1", "h2", "h3", "h4")))
        self.assertEqual(f.max_active["*"], 3)

    async def test_429_leaves_host_alone_for_retry_after(self):
        clock = Clock()
        got = []
        f = Fetcher({"https://h1/a": (429, None, {"Retry-After": "120"})})
        pool = feed.HostPool(f, lambda b, m: got.append(m), clock=clock, tick_s=0.01)
        pool.submit("https://h1/a", {})
        pool.submit("https://h1/b", {})
        pool.submit("https://h2/c", {})
        await drain(pool, lambda: f.calls.count("https://h2/c") == 1 and "https://h1/a" in f.calls
                    and "h1" not in pool._workers)
        await asyncio.sleep(0.05)
        self.assertNotIn("https://h1/b", f.calls)
        self.assertEqual(pool.blocked_until["h1"], 1120.0)
        clock.t += 121
        await drain(pool, lambda: "https://h1/b" in f.calls)

    async def test_503_without_retry_after_waits_default(self):
        clock = Clock()
        f = Fetcher({"https://h1/a": (503, None, {})})
        pool = feed.HostPool(f, lambda b, m: None, clock=clock, tick_s=0.01)
        pool.submit("https://h1/a", {})
        await drain(pool, lambda: "h1" in pool.blocked_until)
        self.assertEqual(pool.blocked_until["h1"], 1000.0 + wis2.BLOCK_DEFAULT_S)

    async def test_old_links_dropped(self):
        clock = Clock()
        f = Fetcher({})
        pool = feed.HostPool(f, lambda b, m: None, clock=clock, tick_s=0.01, max_hosts=1)
        pool.submit("https://h1/a", {})
        clock.t += wis2.LINK_MAX_AGE_S + 1
        pool.submit("https://h1/b", {})
        await drain(pool, lambda: "https://h1/b" in f.calls)
        self.assertEqual(f.calls, ["https://h1/b"])
        self.assertEqual(pool.counts["dropped_old"], 1)

    async def test_link_aged_while_waiting_behind_its_host(self):
        clock = Clock()
        gate = asyncio.Event()
        f = Fetcher({}, gate=gate)
        pool = feed.HostPool(f, lambda b, m: None, clock=clock, tick_s=60)
        pool.submit("https://h1/a", {})
        pool.submit("https://h1/b", {})
        task = asyncio.create_task(pool.run())
        async with asyncio.timeout(2):
            while "https://h1/a" not in f.calls:
                await asyncio.sleep(0.01)
            clock.t += wis2.LINK_MAX_AGE_S + 1      # b ages while a is being fetched
            gate.set()
            while "h1" in pool._workers:
                await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self.assertEqual((f.calls, pool.counts["dropped_old"]), (["https://h1/a"], 1))

    async def test_links_of_a_blocked_host_age_out(self):
        clock = Clock()
        f = Fetcher({})
        pool = feed.HostPool(f, lambda b, m: None, clock=clock, tick_s=0.01)
        pool.blocked_until["h1"] = clock.t + 10 * wis2.LINK_MAX_AGE_S
        pool.submit("https://h1/a", {})
        clock.t += wis2.LINK_MAX_AGE_S + 1
        await drain(pool, lambda: pool.counts["dropped_old"] == 1)
        self.assertEqual((f.calls, pool.queued()), ([], 0))

    async def test_queue_cap_and_bad_link(self):
        pool = feed.HostPool(Fetcher({}), lambda b, m: None, max_queued=2)
        self.assertTrue(pool.submit("https://h/a", {}))
        self.assertTrue(pool.submit("https://h/b", {}))
        self.assertFalse(pool.submit("https://h/c", {}))
        self.assertFalse(pool.submit("not a link", {}))
        self.assertEqual((pool.counts["dropped_full"], pool.counts["bad_link"]), (1, 1))

    async def test_failures_counted_not_raised(self):
        got = []
        f = Fetcher({"https://h1/a": RuntimeError("boom"), "https://h1/b": (404, None, {})})
        pool = feed.HostPool(f, lambda b, m: got.append(b), tick_s=0.01)
        for x in "abc":
            pool.submit(f"https://h1/{x}", {})
        await drain(pool, lambda: len(got) == 1)
        self.assertEqual((pool.counts["status_0"], pool.counts["status_404"], pool.counts["status_200"]), (1, 1, 1))

    def test_retry_after(self):
        self.assertEqual(feed.retry_after({"retry-after": "30"}), 30)
        for h in ({}, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, {"Retry-After": "-5"},
                  {"Retry-After": "999999"}):
            self.assertEqual(feed.retry_after(h), wis2.BLOCK_DEFAULT_S, h)


class TestDecodeQueue(unittest.IsolatedAsyncioTestCase):
    async def test_batches_one_at_a_time(self):
        running, seen, sunk = [0], [], []

        async def decode(items):
            running[0] += 1
            seen.append((len(items), running[0]))
            await asyncio.sleep(0.01)
            running[0] -= 1
            return [len(items)], {"files": len(items)}
        q = feed.DecodeQueue(decode, lambda r, c: sunk.append(c["files"]), batch=4, linger_s=0.01)
        for i in range(10):
            q.put(b"x", {"i": i})
        task = asyncio.create_task(q.run())
        async with asyncio.timeout(2):
            while sum(sunk) < 10:
                await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self.assertEqual([n for n, _ in seen], [4, 4, 2])
        self.assertTrue(all(r == 1 for _, r in seen))

    async def test_cap_and_failed_batch(self):
        calls = []

        async def decode(items):
            calls.append(len(items))
            if len(calls) == 1:
                raise RuntimeError("bad batch")
            return [], {}
        q = feed.DecodeQueue(decode, lambda r, c: None, max_items=3, batch=2, linger_s=0.01)
        self.assertEqual([q.put(b"x", {}) for _ in range(4)], [True, True, True, False])
        task = asyncio.create_task(q.run())
        async with asyncio.timeout(2):
            while q.counts["batches"] < 1:
                await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self.assertEqual((q.counts["dropped_full"], q.counts["failed_batches"], calls), (1, 1, [2, 1]))


if __name__ == "__main__":
    unittest.main()
