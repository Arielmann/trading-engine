"""Append-only, hash-chained trial log (spec B6 rule 4).

Lives in the private ops repo and is written by the CI bot, independent of code merges.
A trial is registered BEFORE it is evaluated (write-ahead), so a crash can only overcount.
A verdict counts only if it was produced in CI and the chain is intact.
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

SEED_TRIALS = 20  # [DEFAULT] hindsight behind the chosen strategies (FORMULAS 6.3)
GENESIS = "0" * 64


class TrialLogError(RuntimeError):
    pass


def running_in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def strategy_version_hash(source: str, params: Dict[str, Any], config_values: Dict[str, Any]) -> str:
    """Hash of normalized code + parameters + config values the backtest reads.

    Comments, docstrings and formatting do not change the hash; logic does.
    """
    tree = ast.parse(source)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    normalized = ast.unparse(tree)
    blob = json.dumps({"code": normalized, "params": params, "config": config_values},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _digest(record: Dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class TrialLog:
    def __init__(self, path: Path, seed: int = SEED_TRIALS):
        self.path = Path(path)
        self.seed = seed

    # ------------------------------------------------------------ storage
    def records(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def verify(self) -> None:
        prev = GENESIS
        for i, r in enumerate(self.records()):
            if r.get("seq") != i or r.get("prev") != prev or r.get("hash") != _digest(r):
                raise TrialLogError(f"Trial log broken at record {i}: it was edited, reordered or truncated.")
            prev = r["hash"]

    def _append(self, kind: str, payload: Dict[str, Any], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
        self.verify()
        recs = self.records()
        record = {
            "seq": len(recs),
            "time": (now or dt.datetime.now(dt.timezone.utc)).isoformat(),
            "kind": kind,
            "ci": running_in_ci(),
            "payload": payload,
            "prev": recs[-1]["hash"] if recs else GENESIS,
        }
        record["hash"] = _digest(record)
        with self.path.open("a") as fh:
            fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        return record

    # ------------------------------------------------------------ trials
    def register_trial(self, family: str, version: str, details: Dict[str, Any],
                       reason: Optional[str] = None) -> int:
        """Write-ahead: call before evaluating. Returns the trial's sequence number.

        A new version after this family's holdout result was seen needs a written reason.
        """
        if self.holdout_used(family) and not (reason and reason.strip()):
            raise TrialLogError(f"{family}'s holdout result has been seen: a new version needs a written reason.")
        return self._append("trial", {"family": family, "version": version, "details": details,
                                      "reason": reason})["seq"]

    def record_verdict(self, trial_seq: int, verdict: Dict[str, Any]) -> int:
        trials = {r["seq"] for r in self.records() if r["kind"] == "trial"}
        if trial_seq not in trials:
            raise TrialLogError(f"No registered trial {trial_seq}: verdicts need a trial registered first.")
        return self._append("verdict", {"trial": trial_seq, "verdict": verdict})["seq"]

    def verdict_counts(self, verdict_seq: int) -> bool:
        """True only for a verdict produced in CI on an intact chain."""
        try:
            self.verify()
        except TrialLogError:
            return False
        recs = self.records()
        return 0 <= verdict_seq < len(recs) and recs[verdict_seq]["kind"] == "verdict" and recs[verdict_seq]["ci"]

    def trial_count(self) -> int:
        """N for the Deflated Sharpe: the seed plus every registered trial."""
        return self.seed + sum(1 for r in self.records() if r["kind"] == "trial")

    # ------------------------------------------------------------ holdout
    def holdout_used(self, family: str) -> bool:
        return any(r["kind"] == "holdout_use" and r["payload"]["family"] == family for r in self.records())

    def mark_holdout_use(self, family: str, version: str) -> None:
        if self.holdout_used(family):
            raise TrialLogError(f"{family} has already used its one look at the hidden test period.")
        self._append("holdout_use", {"family": family, "version": version})

    def frozen_holdout_start(self) -> Optional[dt.date]:
        for r in self.records():
            if r["kind"] == "freeze":
                return dt.date.fromisoformat(r["payload"]["holdout_start"])
        return None

    def freeze_holdout_start(self, start: dt.date, data_source: str) -> None:
        if self.frozen_holdout_start() is not None:
            raise TrialLogError("The hidden test period is already frozen and can never move.")
        if not running_in_ci() or data_source in {"synthetic", "fake", "fixture"}:
            raise TrialLogError("Freezing needs a CI run on real provider data.")
        self._append("freeze", {"holdout_start": start.isoformat(), "data_source": data_source})
