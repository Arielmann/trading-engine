"""Tests for settings validation and change rules (spec B8)."""
import dataclasses
import datetime as dt
import pathlib
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: pip install tomli
    import tomli as tomllib
import unittest

from tr import config as c

ROOT = pathlib.Path(__file__).resolve().parents[1]


def examples():
    pub = tomllib.loads((ROOT / "config/engine.example.toml").read_text())
    priv = tomllib.loads((ROOT / "config/private.example.toml").read_text())
    return pub, priv


def problems(pub, priv):
    with ExpectConfigError() as ctx:
        c.validate(pub, priv)
    return ctx


class ExpectConfigError:
    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if et is not c.ConfigError:
            raise AssertionError(f"expected ConfigError, got {et}")
        self.problems = ev.problems
        return True


class Loading(unittest.TestCase):
    def test_examples_load(self):
        cfg = c.load(ROOT / "config/engine.example.toml", ROOT / "config/private.example.toml")
        self.assertEqual(cfg.drawdown_limit, 0.30)
        self.assertEqual(cfg.slippage_bps, 5.0)
        self.assertEqual(cfg.owner.name, "Owner")
        self.assertEqual(cfg.recipients[1].language, "he")
        self.assertIsNone(cfg.holdout_start)

    def test_all_problems_reported_together(self):
        pub, priv = examples()
        priv["drawdown_limit"] = 3
        priv["paper_capital"] = "lots"
        ctx = problems(pub, priv)
        self.assertEqual(len(ctx.problems), 2)

    def test_percent_typo_hint(self):
        pub, priv = examples()
        priv["drawdown_limit"] = 30
        ctx = problems(pub, priv)
        self.assertIn("write 0.3 for 30%", ctx.problems[0])

    def test_missing_zero_typo_hint(self):
        pub, priv = examples()
        priv["drawdown_limit"] = 0.03
        ctx = problems(pub, priv)
        self.assertIn("Did you mean 0.3?", ctx.problems[0])

    def test_unknown_key_suggests_spelling(self):
        pub, priv = examples()
        priv["drawdown_limt"] = 0.3
        ctx = problems(pub, priv)
        self.assertTrue(any("Did you mean 'drawdown_limit'" in p for p in ctx.problems))

    def test_personal_value_in_public_file_is_rejected(self):
        pub, priv = examples()
        pub["real_capital"] = 20000
        ctx = problems(pub, priv)
        self.assertTrue(any("must be in private.toml" in p for p in ctx.problems))

    def test_required_settings(self):
        pub, priv = examples()
        del priv["recipients"]
        ctx = problems(pub, priv)
        self.assertTrue(any("'recipients' is required" in p for p in ctx.problems))

    def test_recipient_rules(self):
        pub, priv = examples()
        priv["recipients"][1]["role"] = "owner"            # two owners
        priv["recipients"][1]["language"] = "fr"           # unsupported
        del priv["recipients"][1]["telegram_chat_id"]      # telegram without chat id
        ctx = problems(pub, priv)
        joined = " ".join(ctx.problems)
        self.assertIn("Exactly one recipient must have role 'owner'", joined)
        self.assertIn("'language' must be 'en' or 'he'", joined)
        self.assertIn("'telegram_chat_id' is required", joined)

    def test_owner_needs_email_for_alerts(self):
        pub, priv = examples()
        priv["recipients"][0]["channels"] = ["telegram"]
        ctx = problems(pub, priv)
        self.assertTrue(any("owner must have 'email'" in p for p in ctx.problems))

    def test_phase1_fixed_values(self):
        pub, priv = examples()
        pub["benchmark"] = "QQQ"
        pub["action_frequency"] = "weekly"
        ctx = problems(pub, priv)
        self.assertEqual(len(ctx.problems), 2)

    def test_calendar_override_needs_reason(self):
        pub, priv = examples()
        pub["calendar_overrides"] = [{"date": dt.date(2025, 1, 9)}]
        ctx = problems(pub, priv)
        self.assertIn("needs a 'date' and a 'reason'", ctx.problems[0])
        pub["calendar_overrides"] = [{"date": dt.date(2025, 1, 9), "reason": "Day of mourning"}]
        cfg = c.validate(pub, priv)
        self.assertEqual(cfg.calendar_overrides[0].date, dt.date(2025, 1, 9))

    def test_holdout_date_format(self):
        pub, priv = examples()
        priv["holdout_start"] = "next year"
        ctx = problems(pub, priv)
        self.assertIn("must be a date", ctx.problems[0])


class ChangeRules(unittest.TestCase):
    def setUp(self):
        pub, priv = examples()
        self.base = c.validate(pub, priv)

    def kinds(self, **changes):
        new = dataclasses.replace(self.base, **changes)
        return {ch.setting: ch.kind for ch in c.classify_changes(self.base, new)}

    def test_tightening_needs_confirmation(self):
        self.assertEqual(self.kinds(drawdown_limit=0.20), {"drawdown_limit": c.CONFIRM})

    def test_loosening_needs_cooldown(self):
        self.assertEqual(self.kinds(drawdown_limit=0.35), {"drawdown_limit": c.COOLDOWN})

    def test_simulation_changes_create_new_versions(self):
        k = self.kinds(paper_capital=60000.0, slippage_bps=8.0)
        self.assertEqual(k, {"paper_capital": c.NEW_VERSION, "slippage_bps": c.NEW_VERSION})

    def test_going_live_needs_confirmation_going_back_is_immediate(self):
        self.assertEqual(self.kinds(message_mode="live"), {"message_mode": c.CONFIRM})
        live = dataclasses.replace(self.base, message_mode="live")
        back = c.classify_changes(live, self.base)
        self.assertEqual(back[0].kind, c.IMMEDIATE)

    def test_holdout_rules(self):
        self.assertEqual(self.kinds(holdout_start=dt.date(2025, 10, 1)), {"holdout_start": c.FREEZE_COMMAND})
        frozen = dataclasses.replace(self.base, holdout_start=dt.date(2025, 10, 1))
        moved = dataclasses.replace(frozen, holdout_start=dt.date(2025, 11, 1))
        self.assertEqual(c.classify_changes(frozen, moved)[0].kind, c.FORBIDDEN)

    def test_display_settings_apply_immediately(self):
        self.assertEqual(self.kinds(real_capital=30000.0, tax_rate=0.25),
                         {"real_capital": c.IMMEDIATE, "tax_rate": c.IMMEDIATE})

    def test_no_change_no_rules(self):
        self.assertEqual(c.classify_changes(self.base, self.base), [])
