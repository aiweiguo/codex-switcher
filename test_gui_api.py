#!/usr/bin/env python3
"""GUI API subcommand tests: isolated temp HOME/CODEX_HOME/plist, no real Keychain/launchd."""
import contextlib
import io
import json
import os
import plistlib
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["CODEX_SWITCHER_HOME"] = tempfile.mkdtemp()
os.environ["CODEX_HOME"] = tempfile.mkdtemp()
os.environ["CODEX_SWITCHER_DISABLE_NOTIFY"] = "1"
import codex_switcher as cs


class MemKC:
    def __init__(self):
        self.d = {}

    def set(self, n, b):
        self.d[n] = b

    def get(self, n):
        return self.d.get(n)

    def delete(self, n):
        existed = n in self.d
        self.d.pop(n, None)
        return existed


def auth_bytes(token, acct, mode="chatgpt"):
    d = {
        "tokens": {
            "access_token": token,
            "account_id": acct,
            "refresh_token": "refresh-" + token,
            "id_token": "idtok-" + token,
        }
    }
    if mode is not None:
        d["auth_mode"] = mode
    return json.dumps(d).encode()


def make_entry(remaining=80.0, resets_in=3600, observed_ago=0, now=None, **kw):
    now = now if now is not None else time.time()
    e = {
        "remaining_percent": remaining,
        "resets_at": now + resets_in,
        "five_observed_at": now - observed_ago,
        "quota_observed_at": now - observed_ago,
        "five_window_minutes": 300,
        "quota_pending_refresh": False,
        "weekly_remaining_percent": 65.0,
        "weekly_resets_at": now + 86400,
        "weekly_observed_at": now - observed_ago,
        "weekly_window_minutes": 10080,
        "weekly_pending_refresh": False,
    }
    e.update(kw)
    return e


class TestGuiApi(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.home = root / "switcher-home"
        self.codex_home = root / "codex-home"
        self.plist_path = root / "LaunchAgents" / "com.aiweko.codex-switcher.plist"
        self.home.mkdir()
        self.codex_home.mkdir()

        self._orig_env = {
            "CODEX_SWITCHER_LAUNCHD_PLIST": os.environ.get("CODEX_SWITCHER_LAUNCHD_PLIST"),
            "CODEX_SWITCHER_SKIP_LAUNCHCTL": os.environ.get("CODEX_SWITCHER_SKIP_LAUNCHCTL"),
        }
        os.environ["CODEX_SWITCHER_LAUNCHD_PLIST"] = str(self.plist_path)
        os.environ["CODEX_SWITCHER_SKIP_LAUNCHCTL"] = "1"
        self.addCleanup(self._restore_env)

        cs.HOME_DIR = self.home
        cs.CODEX_HOME = self.codex_home
        cs.AUTH = self.codex_home / "auth.json"
        cs.STATE = self.home / "state.json"
        cs.CONFIG = self.home / "config.json"
        cs.LOCK_FILE = self.home / ".lock"
        cs.PENDING = self.home / "pending.json"
        cs.LAST_ERROR = self.home / "last_error.json"
        self.now = time.time()

    def _restore_env(self):
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _run_main(self, argv, stdin_text=None, kc=None):
        out = io.StringIO()
        err = io.StringIO()
        kc_obj = kc if kc is not None else MemKC()
        with mock.patch.object(cs, "Keychain", return_value=kc_obj), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin_text or "")), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                cs.main(argv)
                code = 0
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def test_ui_state_empty(self):
        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["accounts"], [])
        self.assertIsNone(data["state_error"])
        self.assertIsNone(data["config_error"])
        self.assertEqual(data["menu_bar"]["status_kind"], "empty")
        self.assertEqual(data["menu_bar"]["title"], "Codex --")
        self.assertFalse(data["auth_status"]["exists"])
        self.assertEqual(data["auth_status"]["leftover_tmp_files"], [])

    def test_ui_state_healthy_and_no_secret_leak(self):
        secret_tok = "SUPER_SECRET_ACCESS_TOKEN_XYZ_98765"
        cs.AUTH.write_bytes(auth_bytes(secret_tok, "id-main", mode="chatgpt"))
        cs.STATE.write_text(json.dumps({
            "current": "主力号",
            "current_confirmed": True,
            "current_since": self.now - 300,
            "accounts": {
                "主力号": make_entry(remaining=72.0, resets_in=7500, now=self.now,
                                     plan="plus", account_id="id-main"),
                "备用号": make_entry(remaining=4.0, resets_in=300, now=self.now,
                                     plan="business", account_id="id-backup"),
                "未知号": make_entry(remaining=90.0, resets_in=-120, observed_ago=3600,
                                     now=self.now, account_id="id-unk"),
            },
        }))
        cs.CONFIG.write_text(json.dumps({"threshold_percent": 5, "ignite_enabled": False}))
        # Add leftover tmp file to ensure auth_status detects it
        (self.codex_home / ".auth.ab12cd.tmp").write_bytes(b"leftover")

        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        # Strict secret non-leakage check (allow non-secret *_expires_at / *_expired metadata keys)
        self.assertNotIn(secret_tok, out)
        self.assertNotIn('"access_token"', out)
        self.assertNotIn("refresh_token", out)
        self.assertNotIn("id_token", out)

        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["current_confirmed"])
        self.assertTrue(data["auth_status"]["exists"])
        self.assertTrue(data["auth_status"]["valid"])
        self.assertEqual(data["auth_status"]["auth_mode"], "chatgpt")
        self.assertEqual(data["auth_status"]["account_id"], "id-main")
        self.assertTrue(data["auth_status"]["matches_current_ledger"])
        self.assertEqual(data["auth_status"]["leftover_tmp_files"], [".auth.ab12cd.tmp"])

        self.assertEqual(data["menu_bar"]["status_kind"], "ok")
        self.assertEqual(data["menu_bar"]["title"], "⚡主力号 72%")
        self.assertEqual(data["menu_bar"]["color"], "green")

        # Current account must be sorted first
        self.assertEqual(data["accounts"][0]["name"], "主力号")
        by_name = {a["name"]: a for a in data["accounts"]}
        self.assertEqual(by_name["主力号"]["five_color"], "green")
        self.assertEqual(by_name["主力号"]["plan"], "plus")
        self.assertIn("h", by_name["主力号"]["five_reset_text"])
        self.assertEqual(by_name["备用号"]["five_color"], "red")
        self.assertIsNone(by_name["未知号"]["effective_five"])
        self.assertEqual(by_name["未知号"]["five_color"], "gray")
        self.assertIn("待刷新", by_name["未知号"]["five_reset_text"])

    def test_ui_state_unconfirmed_and_pending(self):
        cs.STATE.write_text(json.dumps({
            "current": "主力号",
            "current_confirmed": False,
            "accounts": {"主力号": make_entry(account_id="id-main")},
        }))
        code, out, _ = self._run_main(["ui-state"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertFalse(data["current_confirmed"])
        self.assertEqual(data["menu_bar"]["status_kind"], "unconfirmed")
        self.assertEqual(data["menu_bar"]["color"], "orange")

        cs.PENDING.write_text(json.dumps({
            "version": 1, "phase": "switch", "from": "主力号", "to": "备用号",
            "had_auth": True, "started_at": self.now,
            "original_sha256": "abc", "target_sha256": "def",
        }))
        code, out, _ = self._run_main(["ui-state"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["menu_bar"]["status_kind"], "pending")
        self.assertEqual(data["menu_bar"]["color"], "red")
        self.assertEqual(data["pending"]["phase"], "switch")
        self.assertNotIn("original_sha256", data["pending"])

    def test_ui_state_corrupt_files_do_not_crash(self):
        cs.STATE.write_text("{corrupt json")
        cs.CONFIG.write_text(json.dumps({"ignite_enabled": "false"}))
        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertIsNotNone(data["state_error"])
        self.assertIsNotNone(data["config_error"])
        self.assertEqual(data["menu_bar"]["status_kind"], "error")
        self.assertEqual(data["menu_bar"]["color"], "red")

    def test_update_config_validation_and_preserve_unknown(self):
        cs.CONFIG.write_text(json.dumps({"custom_keep": 42, "threshold_percent": 5}))
        code, out, err = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"threshold_percent": 12, "ignite_enabled": True}),
        )
        self.assertEqual(code, 0, err)
        saved = json.loads(cs.CONFIG.read_text())
        self.assertEqual(saved["custom_keep"], 42)
        self.assertEqual(saved["threshold_percent"], 12)
        self.assertTrue(saved["ignite_enabled"])

        # Reject string "false" without overwriting file
        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"ignite_enabled": "false"}),
        )
        self.assertEqual(code, 2)
        saved2 = json.loads(cs.CONFIG.read_text())
        self.assertTrue(saved2["ignite_enabled"])

        # Reject when pending exists
        cs.PENDING.write_text(json.dumps({"phase": "switch"}))
        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"threshold_percent": 8}),
        )
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(cs.CONFIG.read_text())["threshold_percent"], 12)
        cs.PENDING.unlink()

        # Reject corrupt config without overwriting
        cs.CONFIG.write_text("{bad")
        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"threshold_percent": 8}),
        )
        self.assertEqual(code, 2)
        self.assertEqual(cs.CONFIG.read_text(), "{bad")

    def test_set_plan_and_remove(self):
        kc = MemKC()
        kc.set("a", auth_bytes("A", "id-a"))
        kc.set("b", auth_bytes("B", "id-b"))
        cs.STATE.write_text(json.dumps({
            "current": "a",
            "current_confirmed": True,
            "accounts": {
                "a": make_entry(account_id="id-a"),
                "b": make_entry(account_id="id-b"),
            },
        }))

        code, out, err = self._run_main(["set-plan", "b", "--plan", "Business"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["plan"], "business")
        self.assertEqual(json.loads(cs.STATE.read_text())["accounts"]["b"]["plan"], "business")

        # Cannot remove current without --force
        code, _, _ = self._run_main(["remove", "a"], kc=kc)
        self.assertEqual(code, 2)
        self.assertIn("a", json.loads(cs.STATE.read_text())["accounts"])
        self.assertIsNotNone(kc.get("a"))

        # Removing non-current succeeds and deletes from Keychain + ledger
        code, out, err = self._run_main(["remove", "b"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertIsNone(kc.get("b"))
        self.assertNotIn("b", json.loads(cs.STATE.read_text())["accounts"])

        # Removing current with --force resets current
        code, out, err = self._run_main(["remove", "a", "--force"], kc=kc)
        self.assertEqual(code, 0, err)
        st_after = json.loads(cs.STATE.read_text())
        self.assertIsNone(st_after["current"])
        self.assertFalse(st_after["current_confirmed"])
        self.assertIsNone(kc.get("a"))

    def test_clean_tmp_ignores_auth_and_symlinks(self):
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        tmp1 = self.codex_home / ".auth.12345.tmp"
        tmp1.write_bytes(b"secret-leftover")
        target = self.home / "keep.txt"
        target.write_text("keep")
        sym = self.codex_home / ".auth.symlink.tmp"
        sym.symlink_to(target)

        code, out, err = self._run_main(["clean-tmp"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["removed"], [".auth.12345.tmp"])
        self.assertFalse(tmp1.exists())
        self.assertTrue(cs.AUTH.exists())
        self.assertTrue(sym.is_symlink())
        self.assertTrue(target.exists())

    def test_clear_error_and_logs(self):
        cs.LAST_ERROR.write_text(json.dumps({
            "stage": "watch", "code": "net_err", "message": "oops", "at": self.now,
        }))
        code, out, err = self._run_main(["clear-error"])
        self.assertEqual(code, 0, err)
        self.assertFalse(cs.LAST_ERROR.exists())

        cs.PENDING.write_text(json.dumps({"phase": "switch"}))
        code, out, _ = self._run_main(["clear-error"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])
        cs.PENDING.unlink()

        log_file = self.home / "watch.log"
        log_file.write_text("\n".join(f"line-{i}" for i in range(10)) + "\n")
        code, out, err = self._run_main(["logs", "--lines", "3"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["exists"])
        self.assertEqual(data["lines"], ["line-7", "line-8", "line-9"])

    def test_launchd_install_status_uninstall(self):
        fake_script = self.home / "codex_switcher.py"
        fake_script.write_text("#!/usr/bin/env python3\n")

        code, out, err = self._run_main(["launchd", "status"])
        self.assertEqual(code, 0, err)
        self.assertFalse(json.loads(out)["launchd"]["installed"])

        code, out, err = self._run_main(
            ["launchd", "install", "--interval", "180", "--script", str(fake_script)]
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(self.plist_path.exists())
        plist_data = plistlib.loads(self.plist_path.read_bytes())
        self.assertEqual(plist_data["Label"], cs.SERVICE)
        self.assertEqual(plist_data["StartInterval"], 180)
        self.assertEqual(plist_data["ProgramArguments"][1], str(fake_script))
        self.assertTrue(json.loads(out)["launchd"]["installed"])

        # Invalid interval rejected
        code, _, _ = self._run_main(
            ["launchd", "install", "--interval", "10", "--script", str(fake_script)]
        )
        self.assertEqual(code, 2)

        code, out, err = self._run_main(["launchd", "uninstall"])
        self.assertEqual(code, 0, err)
        self.assertFalse(self.plist_path.exists())
        self.assertFalse(json.loads(out)["launchd"]["installed"])

    def test_single_window_free_account_and_plan_detection(self):
        raw = auth_bytes("FREE-TOK", "id-free")
        payload = {
            "plan_type": "free",
            "account_id": "id-free",
            "rate_limit": {
                "primary_window": {
                    "used_percent": 0,
                    "limit_window_seconds": 2592000,
                    "reset_at": self.now + 86400 * 25,
                },
                "secondary_window": None,
            },
        }
        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(payload).encode()

        with mock.patch.object(cs.urllib.request, "urlopen", return_value=FakeResp()):
            oq = cs.fetch_online_quota(raw)
        self.assertEqual(oq["plan_type"], "free")
        self.assertIsNone(oq["five"])
        self.assertEqual(oq["week"]["window_minutes"], 43200)

        e_free = {}
        self.assertTrue(cs.apply_quota(e_free, oq, expected_account_id="id-free",
                                       now=self.now, direct_attribution=True))
        self.assertEqual(e_free["plan"], "free")

        st = {
            "current": "主号",
            "current_confirmed": True,
            "accounts": {
                "主号": e_free,
                "001": make_entry(remaining=0.0, resets_in=1800, now=self.now,
                                  plan="plus", account_id="id-001"),
                "002": make_entry(remaining=20.0, resets_in=3600, now=self.now,
                                  plan="plus", account_id="id-002"),
            },
        }
        # Plus (20%) must beat Free single-window (100%)
        self.assertEqual(cs.pick_best(st, exclude="001", now=self.now, threshold=5), "002")
        # When all Plus accounts are exhausted, default NEVER downgrades to Free
        st["accounts"]["002"]["remaining_percent"] = 3.0
        self.assertIsNone(cs.pick_best(st, exclude="001", now=self.now, threshold=5))
        # Only when allow_free_fallback=True does Free single-window act as fallback
        self.assertEqual(
            cs.pick_best(st, exclude="001", now=self.now, threshold=5, allow_free_fallback=True),
            "主号",
        )

        cs.AUTH.write_bytes(raw)
        cs.STATE.write_text(json.dumps(st))
        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["menu_bar"]["color"], "green")
        self.assertEqual(data["menu_bar"]["title"], "⚡主号 100%")
        by_name = {a["name"]: a for a in data["accounts"]}
        self.assertTrue(by_name["主号"]["is_single_window"])
        self.assertEqual(by_name["主号"]["primary_label"], "30天")
        self.assertEqual(by_name["主号"]["primary_percent"], 100.0)
        self.assertEqual(by_name["主号"]["primary_color"], "green")

    def test_smart_sort_pool_summary_and_switch_best(self):
        kc = MemKC()
        kc.set("cur", auth_bytes("C", "id-c"))
        kc.set("plus_hi", auth_bytes("PH", "id-ph"))
        kc.set("plus_lo", auth_bytes("PL", "id-pl"))
        kc.set("ex_late", auth_bytes("EL", "id-el"))
        kc.set("ex_soon", auth_bytes("ES", "id-es"))
        kc.set("unk", auth_bytes("U", "id-u"))
        cs.AUTH.write_bytes(auth_bytes("C", "id-c"))
        cs.STATE.write_text(json.dumps({
            "current": "cur",
            "current_confirmed": True,
            "current_since": self.now - 600,
            "accounts": {
                "cur": make_entry(remaining=2.0, resets_in=2400, now=self.now, plan="plus", account_id="id-c"),
                "unk": {"plan": "plus", "account_id": "id-u"},
                "ex_late": make_entry(remaining=0.0, resets_in=7200, now=self.now, plan="plus", account_id="id-el"),
                "plus_lo": make_entry(remaining=30.0, resets_in=3600, now=self.now, plan="plus", account_id="id-pl"),
                "ex_soon": make_entry(remaining=0.0, resets_in=1200, now=self.now, plan="plus", account_id="id-es"),
                "plus_hi": make_entry(remaining=85.0, resets_in=3600, now=self.now, plan="plus", account_id="id-ph"),
            },
        }))

        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        names = [a["name"] for a in data["accounts"]]
        # current first -> available desc -> exhausted soonest first -> unknown last
        self.assertEqual(names, ["cur", "plus_hi", "plus_lo", "ex_soon", "ex_late", "unk"])
        ps = data["pool_summary"]
        self.assertEqual(ps["total_count"], 6)
        self.assertEqual(ps["available_count"], 2)
        self.assertEqual(ps["exhausted_count"], 3)
        self.assertEqual(ps["unknown_count"], 1)
        self.assertEqual(ps["best_candidate"], "plus_hi")
        self.assertEqual(ps["soonest_reset_account"], "ex_soon")

        code, out, err = self._run_main(["switch-best"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["switched_to"], "plus_hi")
        self.assertEqual(json.loads(cs.STATE.read_text())["current"], "plus_hi")

        # When remaining available account is also exhausted, switch-best fails cleanly
        st = json.loads(cs.STATE.read_text())
        st["accounts"]["plus_lo"]["remaining_percent"] = 1.0
        cs.STATE.write_text(json.dumps(st))
        code, _, err = self._run_main(["switch-best"], kc=kc)
        self.assertEqual(code, 2)
        self.assertIn("没有高于切换阈值", err)

    def test_new_config_fields_strict_validation(self):
        code, out, err = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"notify_on_events": False, "codex_app_name": "Codex Beta"}),
        )
        self.assertEqual(code, 0, err)
        cfg = json.loads(out)["config"]
        self.assertFalse(cfg["notify_on_events"])
        self.assertEqual(cfg["codex_app_name"], "Codex Beta")

        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"notify_on_events": "false"}),
        )
        self.assertEqual(code, 2)
        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"codex_app_name": 123}),
        )
        self.assertEqual(code, 2)
        code, out, err = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"pre_reset_notify_minutes": 10}),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["config"]["pre_reset_notify_minutes"], 10)
        code, _, _ = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"pre_reset_notify_minutes": 99}),
        )
        self.assertEqual(code, 2)

    def test_set_account_meta_and_rotation_protection(self):
        kc = MemKC()
        kc.set("main", auth_bytes("M", "id-m"))
        kc.set("protected", auth_bytes("P", "id-p"))
        kc.set("backup", auth_bytes("B", "id-b"))
        cs.AUTH.write_bytes(auth_bytes("M", "id-m"))
        cs.STATE.write_text(json.dumps({
            "current": "main",
            "current_confirmed": True,
            "current_since": self.now - 300,
            "accounts": {
                "main": make_entry(remaining=2.0, now=self.now, plan="plus", account_id="id-m"),
                "protected": make_entry(remaining=95.0, now=self.now, plan="plus", account_id="id-p"),
                "backup": make_entry(remaining=40.0, now=self.now, plan="plus", account_id="id-b"),
            },
        }))

        code, out, err = self._run_main(
            ["set-account-meta", "protected", "--plan", "pro",
             "--group", "个人", "--note", "主用仅手动", "--auto-switch", "off"],
            kc=kc,
        )
        self.assertEqual(code, 0, err)
        meta = json.loads(out)
        self.assertEqual(meta["plan"], "pro")
        self.assertEqual(meta["group"], "个人")
        self.assertEqual(meta["note"], "主用仅手动")
        self.assertFalse(meta["auto_switch_enabled"])

        # pick_best & switch-best must skip protected account
        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        ui = json.loads(out)
        self.assertEqual(ui["pool_summary"]["available_count"], 2)
        self.assertEqual(ui["pool_summary"]["rotatable_available_count"], 1)
        self.assertEqual(ui["pool_summary"]["best_candidate"], "backup")

        code, out, err = self._run_main(["switch-best"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["switched_to"], "backup")

    def test_jwt_exp_metadata_and_no_secret_leak(self):
        import base64
        exp_ts = int(self.now) + 3600
        hdr = base64.urlsafe_b64encode(b'{"alg":"RS256"}').decode().rstrip("=")
        pld = base64.urlsafe_b64encode(
            json.dumps({"exp": exp_ts, "sub": "secret-sub"}).encode()
        ).decode().rstrip("=")
        jwt_tok = f"{hdr}.{pld}.SUPER_SECRET_SIG_XYZ"
        cs.AUTH.write_bytes(auth_bytes(jwt_tok, "id-jwt-123456"))

        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        self.assertNotIn(jwt_tok, out)
        self.assertNotIn("SUPER_SECRET_SIG_XYZ", out)
        self.assertNotIn("secret-sub", out)
        data = json.loads(out)
        self.assertEqual(data["auth_status"]["access_token_expires_at"], float(exp_ts))
        self.assertFalse(data["auth_status"]["access_token_expired"])

    def test_history_burn_rate_and_export_diag_sanitized(self):
        secret_tok = "SECRET_JWT_FOR_HIST_TEST_999"
        kc = MemKC()
        kc.set("a", auth_bytes(secret_tok, "acct-abcdef123456"))
        kc.set("b", auth_bytes("B", "acct-zzzzzz987654"))
        cs.AUTH.write_bytes(auth_bytes(secret_tok, "acct-abcdef123456"))
        cs.STATE.write_text(json.dumps({
            "current": "a",
            "current_confirmed": True,
            "current_since": self.now - 3600,
            "accounts": {
                "a": make_entry(remaining=50.0, now=self.now, plan="plus", account_id="acct-abcdef123456"),
                "b": make_entry(remaining=90.0, now=self.now, plan="plus", account_id="acct-zzzzzz987654"),
            },
        }))
        # Seed two historical watch snapshots showing 20% drop over 1 hour
        cs._append_history({"ts": self.now - 3600, "kind": "watch", "current": "a",
                            "accounts": {"a": {"p": 70.0, "w": 80.0}, "b": {"p": 90.0, "w": 90.0}}})
        cs._append_history({"ts": self.now - 60, "kind": "watch", "current": "a",
                            "accounts": {"a": {"p": 50.0, "w": 75.0}, "b": {"p": 90.0, "w": 90.0}}})

        code, _, err = self._run_main(["switch", "b"], kc=kc)
        self.assertEqual(code, 0, err)

        hist_raw = (self.home / "history.jsonl").read_text()
        self.assertNotIn(secret_tok, hist_raw)
        self.assertNotIn("acct-abcdef123456", hist_raw)

        code, out, err = self._run_main(["history", "--hours", "24"], kc=kc)
        self.assertEqual(code, 0, err)
        h = json.loads(out)
        self.assertTrue(h["ok"])
        self.assertEqual(h["stats"]["switches_24h"], 1)
        self.assertIn("a", h["stats"]["burn_rates"])
        self.assertGreater(h["stats"]["burn_rates"]["a"]["pct_per_hour"], 15.0)

        code, out, err = self._run_main(["export-diag"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertNotIn(secret_tok, out)
        self.assertNotIn("acct-abcdef123456", out)
        diag = json.loads(out)
        self.assertTrue(diag["ok"])
        self.assertEqual(diag["auth_status"]["account_id"], "acct…7654")
        self.assertEqual(len(diag["recent_events"]), 1)

    def test_manual_hold_low_account_and_auto_switch_toggle(self):
        kc = MemKC()
        kc.set("main", auth_bytes("M", "id-m"))
        kc.set("low", auth_bytes("L", "id-l"))
        kc.set("healthy", auth_bytes("H", "id-h"))
        cs.AUTH.write_bytes(auth_bytes("M", "id-m"))
        cs.STATE.write_text(json.dumps({
            "current": "main",
            "current_confirmed": True,
            "current_since": self.now - 300,
            "accounts": {
                "main": make_entry(remaining=100.0, now=self.now, plan="plus", account_id="id-m"),
                "low": make_entry(remaining=0.0, resets_in=600, now=self.now, plan="plus", account_id="id-l"),
                "healthy": make_entry(remaining=80.0, resets_in=3600, now=self.now, plan="plus", account_id="id-h"),
            },
        }))
        cs.CONFIG.write_text(json.dumps({
            "threshold_percent": 5, "online_quota": True,
            "notify_on_events": False, "auto_switch_enabled": True,
        }))

        # Manual switch to already-exhausted account sets manual_hold_low_account
        code, _, err = self._run_main(["switch", "low"], kc=kc)
        self.assertEqual(code, 0, err)
        st_disk = json.loads(cs.STATE.read_text())
        self.assertEqual(st_disk["current"], "low")
        self.assertEqual(st_disk["manual_hold_low_account"], "low")

        # watch must NOT yank back to healthy while manual hold is active
        def fake_oq(raw):
            tok, acct = cs.auth_tokens(raw)
            used = 100.0 if acct == "id-l" else 20.0
            return {
                "five": {"remaining_percent": 100.0 - used, "window_minutes": 300, "resets_at": self.now + 600},
                "week": {"remaining_percent": 50.0, "window_minutes": 10080, "resets_at": self.now + 86400},
                "observed_at": self.now,
                "account_id": acct,
                "plan_type": "plus",
            }
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq):
            code, out, err = self._run_main(["watch"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertIn("手动切入的低额账号", out)
        self.assertEqual(json.loads(cs.STATE.read_text())["current"], "low")

        # When account recovers above threshold, manual hold clears automatically
        def fake_oq_recovered(raw):
            tok, acct = cs.auth_tokens(raw)
            return {
                "five": {"remaining_percent": 90.0, "window_minutes": 300, "resets_at": self.now + 18000},
                "week": {"remaining_percent": 50.0, "window_minutes": 10080, "resets_at": self.now + 86400},
                "observed_at": self.now,
                "account_id": acct,
                "plan_type": "plus",
            }
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq_recovered):
            code, _, err = self._run_main(["watch", "--force-online"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertIsNone(json.loads(cs.STATE.read_text()).get("manual_hold_low_account"))

        # Global auto_switch_enabled=False blocks auto-switch cleanly
        cs.CONFIG.write_text(json.dumps({
            "threshold_percent": 5, "online_quota": True,
            "notify_on_events": False, "auto_switch_enabled": False,
        }))
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq):
            code, out, err = self._run_main(["watch", "--force-online"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertIn("自动切号已关闭", out)
        self.assertEqual(json.loads(cs.STATE.read_text())["current"], "low")

    def test_available_models_cache_parsing(self):
        cache = self.codex_home / "models_cache.json"
        cache.write_text(json.dumps({"models": [
            {"slug": "internal-only", "display_name": "Internal", "supported_in_api": False, "priority": 0},
            {"slug": "gpt-6.3-mini", "display_name": "GPT-6.3 Mini", "supported_in_api": True, "priority": 2},
            {"slug": "gpt-6.3-astra", "display_name": "GPT-6.3 Astra", "supported_in_api": True, "priority": 1},
            {"slug": "gpt-6.3-astra", "display_name": "Dup", "supported_in_api": True, "priority": 3},
        ]}))
        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        models = json.loads(out)["available_models"]
        self.assertEqual([m["slug"] for m in models], ["gpt-6.3-astra", "gpt-6.3-mini"])

        # Corrupt cache degrades cleanly to []
        cache.write_text("{not-json")
        code, out, err = self._run_main(["ui-state"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["available_models"], [])

    def test_best_candidate_improves_current_flag(self):
        kc = MemKC()
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "001", "current_confirmed": True,
            "accounts": {
                "001": make_entry(remaining=100.0, now=self.now, plan="plus", account_id="id-a"),
                "002": make_entry(remaining=100.0, now=self.now, plan="plus", account_id="id-b"),
            }
        }))
        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        ps = json.loads(out)["pool_summary"]
        self.assertEqual(ps["best_candidate"], "002")
        self.assertFalse(ps["best_candidate_improves_current"])

        # Low current -> True
        st = json.loads(cs.STATE.read_text())
        st["accounts"]["001"]["remaining_percent"] = 3.0
        cs.STATE.write_text(json.dumps(st))
        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["pool_summary"]["best_candidate_improves_current"])

        # Unknown current -> True
        st["accounts"]["001"]["remaining_percent"] = None
        cs.STATE.write_text(json.dumps(st))
        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["pool_summary"]["best_candidate_improves_current"])

    def test_reset_ignite_and_config_change_clears_backoff(self):
        kc = MemKC()
        cs.STATE.write_text(json.dumps({
            "current": "001", "current_confirmed": True,
            "accounts": {
                "001": {**make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-a"),
                        "ignite_failures": 2, "ignite_next_retry_at": self.now + 900, "ignite_attempt_for": self.now - 10},
                "002": {**make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-b"),
                        "ignite_failures": 1, "ignite_next_retry_at": self.now + 600, "ignite_attempt_for": self.now - 20},
            }
        }))
        cs.LAST_ERROR.write_text(json.dumps({
            "stage": "ignite", "code": "http_400", "message": "bad model", "at": self.now}))

        # Single account reset-ignite
        code, out, err = self._run_main(["reset-ignite", "001"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["cleared"], ["001"])
        st = json.loads(cs.STATE.read_text())
        self.assertEqual(st["accounts"]["001"]["ignite_failures"], 0)
        self.assertIsNone(st["accounts"]["001"]["ignite_next_retry_at"])
        self.assertEqual(st["accounts"]["002"]["ignite_failures"], 1)
        self.assertIsNone(cs.read_last_error())

        # Changing ignite_model clears remaining backoff automatically
        cs.CONFIG.write_text(json.dumps({"ignite_enabled": True, "ignite_model": "GPT-6.3 Astra"}))
        cs.LAST_ERROR.write_text(json.dumps({
            "stage": "ignite", "code": "http_400", "message": "bad model", "at": self.now}))
        code, out, err = self._run_main(
            ["update-config", "--json-stdin"],
            stdin_text=json.dumps({"ignite_model": "gpt-6.3-astra"}),
            kc=kc,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out).get("ignite_backoff_cleared"), ["002"])
        st2 = json.loads(cs.STATE.read_text())
        self.assertEqual(st2["accounts"]["002"]["ignite_failures"], 0)
        self.assertIsNone(st2["accounts"]["002"]["ignite_next_retry_at"])
        self.assertIsNone(cs.read_last_error())

    def test_online_quota_401_marks_auth_invalid_and_recovers(self):
        import io as _io
        import urllib.error as _ue
        kc = MemKC()
        kc.set("a", auth_bytes("A", "id-a"))
        kc.set("b", auth_bytes("B", "id-b"))
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "a", "current_confirmed": True, "current_since": self.now - 3600,
            "accounts": {
                "a": make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-a"),
                "b": make_entry(remaining=90.0, now=self.now, plan="plus", account_id="id-b"),
            }
        }))
        cs.CONFIG.write_text(json.dumps({"online_quota": True, "cli_quota": False, "notify_on_events": False}))
        created_errs = []
        def fake_oq(raw):
            _, acct = cs.auth_tokens(raw)
            if acct == "id-b":
                err_obj = _ue.HTTPError("https://example.com", 401, "Unauthorized", None, _io.BytesIO(b""))
                created_errs.append(err_obj)
                raise err_obj
            return {"five": {"remaining_percent": 80.0, "window_minutes": 300, "resets_at": self.now + 3600},
                    "week": None, "observed_at": self.now, "account_id": acct, "plan_type": "plus", "source": "online"}
        try:
            with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq):
                code, _, err = self._run_main(["watch"], kc=kc)
        finally:
            for eo in created_errs:
                eo.close()
        self.assertEqual(code, 0, err)
        st = json.loads(cs.STATE.read_text())
        self.assertIsNotNone(st["accounts"]["b"].get("auth_invalid_at"))
        self.assertEqual(st["accounts"]["a"].get("quota_source"), "online")

        # Recovered 200 clears auth_invalid_at
        def fake_oq_ok(raw):
            _, acct = cs.auth_tokens(raw)
            return {"five": {"remaining_percent": 90.0, "window_minutes": 300, "resets_at": self.now + 3600},
                    "week": None, "observed_at": self.now, "account_id": acct, "plan_type": "plus", "source": "online"}
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq_ok):
            code, _, err = self._run_main(["watch", "--force-online"], kc=kc)
        self.assertEqual(code, 0, err)
        st2 = json.loads(cs.STATE.read_text())
        self.assertIsNone(st2["accounts"]["b"].get("auth_invalid_at"))

    def test_watch_log_trim_and_clear_command(self):
        lp = self.home / "watch.log"
        lp.write_text("\n".join(f"line-{i}" for i in range(2800)) + "\n", encoding="utf-8")
        cs._trim_watch_log(max_lines=2000, max_bytes=1_048_576)
        kept = lp.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(kept), 2000)
        self.assertEqual(kept[-1], "line-2799")

        code, out, err = self._run_main(["logs", "--clear"])
        self.assertEqual(code, 0, err)
        resp = json.loads(out)
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["cleared"])
        self.assertEqual(lp.read_text(encoding="utf-8"), "")

    def test_should_run_online_quota_rules(self):
        cfg = {**cs.DEFAULTS, "online_quota": True, "online_quota_interval_seconds": 300}
        now = self.now
        # Within cooldown and no pending/expired accounts -> skip
        st = {
            "last_online_quota_at": now - 60,
            "accounts": {
                "a": make_entry(remaining=50.0, now=now, plan="plus", account_id="id-a"),
            },
        }
        self.assertFalse(cs._should_run_online_quota(st, cfg, now=now, force=False))
        self.assertTrue(cs._should_run_online_quota(st, cfg, now=now, force=True))
        # Cooldown elapsed -> run
        st["last_online_quota_at"] = now - 301
        self.assertTrue(cs._should_run_online_quota(st, cfg, now=now, force=False))
        # Pending refresh after ignite overrides cooldown -> run
        st["last_online_quota_at"] = now - 10
        st["accounts"]["a"]["quota_pending_refresh"] = True
        self.assertTrue(cs._should_run_online_quota(st, cfg, now=now, force=False))
        # Past reset not observed since reset overrides cooldown -> run
        st["accounts"]["a"]["quota_pending_refresh"] = False
        st["accounts"]["a"]["resets_at"] = now - 30
        st["accounts"]["a"]["five_observed_at"] = now - 3600
        self.assertTrue(cs._should_run_online_quota(st, cfg, now=now, force=False))

    def test_watch_respects_online_quota_cooldown_and_force_online(self):
        kc = MemKC()
        kc.set("a", auth_bytes("A", "id-a"))
        kc.set("b", auth_bytes("B", "id-b"))
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "a", "current_confirmed": True, "current_since": self.now - 3600,
            "last_online_quota_at": self.now - 30,
            "accounts": {
                "a": make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-a"),
                "b": make_entry(remaining=90.0, now=self.now, plan="plus", account_id="id-b"),
            }
        }))
        cs.CONFIG.write_text(json.dumps({
            "online_quota": True, "online_quota_interval_seconds": 300,
            "cli_quota": False, "notify_on_events": False,
        }))
        with mock.patch.object(cs, "fetch_online_quota") as foq:
            code, out, err = self._run_main(["watch"], kc=kc)
            self.assertEqual(code, 0, err)
            foq.assert_not_called()
            self.assertIn("冷却中", out)

            foq.return_value = {
                "five": {"remaining_percent": 77.0, "window_minutes": 300, "resets_at": self.now + 3600},
                "week": None, "observed_at": self.now, "account_id": "id-a", "plan_type": "plus", "source": "online",
            }
            code, _, err = self._run_main(["watch", "--force-online"], kc=kc)
            self.assertEqual(code, 0, err)
            self.assertGreaterEqual(foq.call_count, 1)

    def test_refresh_current_no_keychain_and_lock_busy_silent(self):
        cs.AUTH.write_bytes(auth_bytes("hdr.pld.sig", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "a", "current_confirmed": True, "current_since": self.now - 3600,
            "accounts": {
                "a": make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-a"),
            }
        }))
        cs.CONFIG.write_text(json.dumps({
            "cli_quota": True, "threshold_percent": 5, "auto_switch_enabled": True,
        }))
        fake_cq = {
            "five": {"remaining_percent": 3.0, "window_minutes": 300, "resets_at": self.now + 3600},
            "week": {"remaining_percent": 60.0, "window_minutes": 10080, "resets_at": self.now + 86400},
            "observed_at": self.now, "account_id": "id-a", "plan_type": "plus", "source": "codex-cli",
        }
        with mock.patch.object(cs, "Keychain", side_effect=AssertionError("must not access Keychain")), \
                mock.patch.object(cs, "fetch_cli_quota", return_value=fake_cq):
            code, out, err = self._run_main(["refresh-current"])
        self.assertEqual(code, 0, err)
        resp = json.loads(out)
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["updated"])
        self.assertEqual(resp["source"], "codex-cli")
        self.assertAlmostEqual(resp["remaining_percent"], 3.0)
        self.assertTrue(resp["needs_auto_switch"])

        # Lock busy returns ok=true skipped=lock_busy and writes no last_error
        cs.LAST_ERROR.unlink(missing_ok=True)
        with mock.patch.object(cs, "process_lock", side_effect=cs.LockBusyError("busy")):
            code, out, err = self._run_main(["refresh-current"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["skipped"], "lock_busy")
        self.assertIsNone(cs.read_last_error())

    def test_pinned_and_backup_sort_order(self):
        kc = MemKC()
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "cur", "current_confirmed": True,
            "accounts": {
                "cur": make_entry(remaining=50.0, now=self.now, plan="plus", account_id="id-a"),
                "free_main": {
                    "remaining_percent": None, "resets_at": None, "five_observed_at": None,
                    "weekly_remaining_percent": 100.0, "weekly_resets_at": self.now + 86400 * 30,
                    "weekly_observed_at": self.now, "weekly_window_minutes": 43200,
                    "quota_pending_refresh": False, "plan": "free", "auto_switch_enabled": False,
                    "account_id": "id-f",
                },
                "plus_ok": make_entry(remaining=70.0, now=self.now, plan="plus", account_id="id-p1"),
                "plus_pin": make_entry(remaining=20.0, now=self.now, plan="plus", account_id="id-p2"),
            }
        }))
        code, out, err = self._run_main(["set-account-meta", "plus_pin", "--pinned", "on"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["pinned"])

        code, out, err = self._run_main(["ui-state"], kc=kc)
        self.assertEqual(code, 0, err)
        names = [a["name"] for a in json.loads(out)["accounts"]]
        # current -> pinned -> rotatable plus -> manual/free
        self.assertEqual(names, ["cur", "plus_pin", "plus_ok", "free_main"])

    def test_export_and_import_profile_sanitized_and_no_ghost(self):
        secret = "SUPER_SECRET_PROFILE_TOK"
        kc = MemKC()
        kc.set("a", auth_bytes(secret, "acct-secret-123456"))
        cs.STATE.write_text(json.dumps({
            "current": "a", "current_confirmed": True,
            "accounts": {
                "a": {**make_entry(remaining=80.0, now=self.now, plan="plus", account_id="acct-secret-123456"),
                      "group": "主力", "note": "日常用", "pinned": True, "auto_switch_enabled": False},
            }
        }))
        cs.CONFIG.write_text(json.dumps({"threshold_percent": 9, "rotation_strategy": "weekly_first"}))

        code, out, err = self._run_main(["export-profile"], kc=kc)
        self.assertEqual(code, 0, err)
        self.assertNotIn(secret, out)
        self.assertNotIn("acct-secret-123456", out)
        prof = json.loads(out)
        self.assertTrue(prof["ok"])
        self.assertEqual(prof["config"]["threshold_percent"], 9)
        self.assertEqual(prof["accounts_meta"]["a"]["group"], "主力")
        self.assertTrue(prof["accounts_meta"]["a"]["pinned"])

        # Modify local state/config and add ghost entry to backup
        cs.CONFIG.write_text(json.dumps({"threshold_percent": 5}))
        prof["accounts_meta"]["ghost"] = {"plan": "pro", "group": "不存在"}
        code, out, err = self._run_main(["import-profile", "--json-stdin"], stdin_text=json.dumps(prof), kc=kc)
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertTrue(res["ok"])
        self.assertTrue(res["config_updated"])
        self.assertEqual(res["updated_accounts"], ["a"])
        self.assertEqual(res["skipped_accounts"], ["ghost"])
        self.assertEqual(json.loads(cs.CONFIG.read_text())["threshold_percent"], 9)
        self.assertNotIn("ghost", json.loads(cs.STATE.read_text())["accounts"])

    def test_granular_notify_toggles(self):
        kc = MemKC()
        kc.set("a", auth_bytes("A", "id-a"))
        kc.set("b", auth_bytes("B", "id-b"))
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        cs.STATE.write_text(json.dumps({
            "current": "a", "current_confirmed": True, "current_since": self.now - 3600,
            "accounts": {
                "a": make_entry(remaining=2.0, now=self.now, plan="plus", account_id="id-a"),
                "b": make_entry(remaining=80.0, now=self.now, plan="plus", account_id="id-b"),
            }
        }))
        # Switch muted, recovery/exhausted enabled -> no switch notification
        cs.CONFIG.write_text(json.dumps({
            "threshold_percent": 5, "online_quota": True, "cli_quota": False,
            "notify_on_events": True, "notify_on_switch": False,
            "notify_on_exhausted": True, "notify_on_recovery": True,
        }))
        def fake_oq(raw):
            _, acct = cs.auth_tokens(raw)
            rem = 2.0 if acct == "id-a" else 80.0
            return {"five": {"remaining_percent": rem, "window_minutes": 300, "resets_at": self.now + 3600},
                    "week": None, "observed_at": self.now, "account_id": acct, "plan_type": "plus", "source": "online"}
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq), \
                mock.patch.object(cs, "notify") as n_mock:
            code, _, err = self._run_main(["watch", "--force-online"], kc=kc)
            self.assertEqual(code, 0, err)
            n_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
