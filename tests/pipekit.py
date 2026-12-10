"""A complete fake world for pipeline tests: market, messengers, heartbeat, clock."""
import copy
import datetime as dt
import tempfile
from pathlib import Path

from datakit import CAL
from tr import config as cfgmod
from tr import pipeline, synthetic as syn
from tr.data.model import History
from tr.delivery import AmbiguousDelivery, AuthError
from tr.roster import Expected
from tr.state import StateStore
from tr.strategies import specs as S

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: pip install tomli
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.timezone.utc
OWNER_ID = "123456789"


class CrashHere(BaseException):
    """Simulates the process dying: not an Exception, so nothing in the run can catch it."""


class CrashyStore(StateStore):
    crash_when = None

    def commit(self, expected_version, writes=None, appends=None):
        if self.crash_when and self.crash_when(writes or {}, appends or {}):
            self.crash_when = None
            raise CrashHere()
        return super().commit(expected_version, writes, appends)


def example_config():
    pub = tomllib.loads((ROOT / "config/engine.example.toml").read_text())
    priv = tomllib.loads((ROOT / "config/private.example.toml").read_text())
    return cfgmod.validate(pub, priv)


class Rig:
    def __init__(self, seed=1, tmp=None):
        self.tmp = tmp or tempfile.TemporaryDirectory()
        self.truth = syn.generate(seed, start=dt.date(2018, 1, 2), years=6)
        self.primary = copy.deepcopy(self.truth)
        self.visible_until = None
        self.second_down = False
        self.fetch_crash_after = None
        self.fetches = 0
        self.sent, self.heartbeats, self.alerts, self.sleeps = [], [], [], []
        self.fail = {}     # (recipient, channel) -> list of one-shot behaviours
        self.down = set()  # (recipient, channel) pairs that always fail with a network error
        self.cfg = example_config()
        self.store = CrashyStore(Path(self.tmp.name) / "state")
        self.ctx = self.make_ctx(self.store)

    def make_ctx(self, store):
        return pipeline.Context(self.cfg, CAL, store, self.fetch, self.fetch_second, self.send,
                                lambda s, d: self.heartbeats.append((s, d)), self.alerts.append,
                                sleep=self.sleeps.append)

    # ---- the outside world
    def fetch(self, ticker, start, end):
        self.fetches += 1
        if self.fetch_crash_after is not None and self.fetches > self.fetch_crash_after:
            raise CrashHere()
        cut = min(end, self.visible_until) if self.visible_until else end
        h = self.primary[ticker]
        return History(ticker, [b for b in h.bars if start <= b.date <= cut],
                       {d: v for d, v in h.dividends.items() if start <= d <= cut},
                       {d: v for d, v in h.splits.items() if start <= d <= cut})

    def fetch_second(self, ticker, start, end):
        if self.second_down:
            raise ConnectionError("second source unreachable")
        h = self.truth[ticker]
        return History(ticker, [b for b in h.bars if start <= b.date <= end],
                       {d: v for d, v in h.dividends.items() if start <= d <= end})

    def send(self, recipient, channel, payload):
        queue = self.fail.get((recipient.name, channel), [])
        behaviour = queue.pop(0) if queue else None
        if (recipient.name, channel) in self.down or behaviour == "net":
            raise ConnectionError("down")
        if behaviour == "auth":
            raise AuthError()
        if behaviour == "ambiguous":
            raise AmbiguousDelivery()
        if behaviour == "crash":
            raise CrashHere()
        self.sent.append((recipient.name, channel, payload))

    # ---- driving
    def bootstrap(self, start=dt.date(2022, 3, 7)):
        prior = {t: h.up_to(CAL.previous_session(start)) for t, h in self.truth.items()}
        values = pipeline._cfg_values(self.cfg)
        starts = {f: pipeline.FamilyStart(S.version(f, values), Expected(0.20, -0.08), True, "pass")
                  for f in ("S1", "S2", "S3")}
        pipeline.bootstrap(self.store, self.cfg, CAL, prior, starts, start)

    @staticmethod
    def at(date, hour=3, minute=0):
        return dt.datetime(date.year, date.month, date.day, hour, minute, tzinfo=UTC)

    def run(self, date, hour=3, minute=0, **kw):
        return pipeline.run_daily(self.ctx, self.at(date, hour, minute), **kw)

    def advance(self, first, last):
        out, d = [], first
        while d <= last:
            out.append(self.run(d))
            d += dt.timedelta(days=1)
        return out

    # ---- looking
    def kinds(self, name=None, channel=None):
        return [p["kind"] for n, c, p in self.sent
                if (name is None or n == name) and (channel is None or c == channel)]

    def roster(self):
        from tr.roster import Roster
        return Roster.from_dict(self.store.read("roster.json"))

    def rec(self, exec_session):
        return self.store.read(f"recommendations/{exec_session.isoformat()}.json")
