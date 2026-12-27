#!/usr/bin/env python3
"""mock 自测：临时 HOME/模拟凭证/mock Keychain，不碰真实账号/网络/LaunchAgent。"""
import contextlib, io, json, os, socket, ssl, subprocess, sys, tempfile, time, types, unittest, urllib.error
from pathlib import Path
from unittest import mock

os.environ["CODEX_SWITCHER_HOME"] = tempfile.mkdtemp()
os.environ["CODEX_HOME"] = tempfile.mkdtemp()
os.environ["CODEX_SWITCHER_DISABLE_NOTIFY"] = "1"
import codex_switcher as cs

class MemKC:
    def __init__(self): self.d = {}
    def set(self, n, b): self.d[n] = b
    def get(self, n): return self.d.get(n)
    def delete(self, n):
        existed = n in self.d
        self.d.pop(n, None)
        return existed

def auth_bytes(token, acct, mode="chatgpt"):
    d = {"tokens": {"access_token": token, "account_id": acct,
                    "refresh_token": "r-" + token}}
    if mode is not None:
        d["auth_mode"] = mode
    return json.dumps(d).encode()

def entry(remaining=80.0, resets_in=3600, observed_ago=0, now=None, **kw):
    now = now or time.time()
    e = {"remaining_percent": remaining, "resets_at": now + resets_in,
         "five_observed_at": now - observed_ago,
         "quota_observed_at": now - observed_ago,
         "five_window_minutes": 300, "quota_pending_refresh": False}
    e.update(kw)
    return e

class T(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.home = root / "switcher-home"
        self.codex_home = root / "codex-home"
        self.home.mkdir(); self.codex_home.mkdir()
        cs.HOME_DIR = self.home
        cs.CODEX_HOME = self.codex_home
        cs.AUTH = self.codex_home / "auth.json"
        cs.STATE = self.home / "state.json"
        cs.CONFIG = self.home / "config.json"
        cs.LOCK_FILE = self.home / ".lock"
        cs.PENDING = self.home / "pending.json"
        cs.LAST_ERROR = self.home / "last_error.json"
        self.now = time.time()

    # ---------- helpers ----------
    def kc_ab(self, current_since=None):
        kc = MemKC()
        kc.set("a", auth_bytes("A", "id-a"))
        kc.set("b", auth_bytes("B", "id-b"))
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        st = {"current": "a", "current_confirmed": True,
              "current_since": current_since if current_since is not None else self.now - 600,
              "accounts": {"a": entry(account_id="id-a"),
                           "b": entry(account_id="id-b")}}
        return kc, st

    def write_state(self, st):
        cs.STATE.write_text(json.dumps(st))

    def disk_state(self):
        return json.loads(cs.STATE.read_text())

    def assert_no_pending(self):
        self.assertFalse(cs.PENDING.exists(), "pending 应已清理")

    # ---------- 额度解析 ----------
    def test_parse(self):
        line = {"timestamp": self.now, "payload": {"rate_limits": {"limit_id": "codex",
            "primary": {"used_percent": 96.0, "window_minutes": 300, "resets_at": 9999999999},
            "secondary": {"used_percent": 30.0, "window_minutes": 10080, "resets_at": 9999999999}}}}
        q = cs.parse_rate_limits(line, event_time=self.now)
        self.assertEqual(q["five"]["remaining_percent"], 4.0)
        self.assertEqual(q["week"]["remaining_percent"], 70.0)
        bad = {"payload": {"rate_limits": {"limit_id": "codex_spark",
            "primary": {"used_percent": 0, "window_minutes": 300}}}}
        self.assertIsNone(cs.parse_rate_limits(bad, event_time=self.now))
        self.assertIsNone(cs.parse_rate_limits({"x": 1}, event_time=self.now))
        # resets_in_seconds 以事件时间为基准，不以当前时间为基准
        q2 = cs.parse_rate_limits({"rate_limits": {"primary":
            {"used_percent": 10, "window_minutes": 300, "resets_in_seconds": 3600}}},
            event_time=self.now - 1000)
        self.assertEqual(q2["five"]["resets_at"], self.now - 1000 + 3600)
        # 类型不明的 used_percent 丢弃该窗口
        q3 = cs.parse_rate_limits({"rate_limits": {"primary":
            {"used_percent": "10", "window_minutes": 300}}}, event_time=self.now)
        self.assertIsNone(q3)

    def _session_dir(self, lines):
        d = Path(self._tmp.name) / "sessions" / "2026/12/23"
        d.mkdir(parents=True, exist_ok=True)
        (d / "rollout-abc.jsonl").write_text(
            "\n".join(json.dumps(x) for x in lines) + "\n")
        return Path(self._tmp.name) / "sessions"

    def _quota_line(self, ts, used=10, acct=None, resets_in=3600):
        payload = {"rate_limits": {"limit_id": "codex", "primary":
                   {"used_percent": used, "window_minutes": 300,
                    "resets_at": (ts or self.now) + resets_in}}}
        if acct:
            payload["account_id"] = acct
        line = {"type": "event_msg", "payload": payload}
        if ts is not None:
            line["timestamp"] = ts
        return line

    def test_session_file_requires_event_time_and_attribution(self):
        since = self.now - 600
        # 无事件时间：丢弃（mtime 不作观测时间）
        root = self._session_dir([self._quota_line(None, used=10, acct="id-a")])
        self.assertIsNone(cs.latest_session_quota(
            root, expected_account_id="id-a", current_since=since))
        # 旧样本（事件早于 current_since）+ 别的账号样本：都丢弃，
        # 只剩本次登录确认之后、无 account_id 的样本可归属
        root = self._session_dir([
            self._quota_line(since - 100, used=1, acct="id-a"),        # 旧样本
            self._quota_line(self.now - 10, used=10),                  # 可归属
            self._quota_line(self.now - 5, used=99, acct="id-other"),  # 别的号
        ])
        q = cs.latest_session_quota(root, expected_account_id="id-a",
                                    current_since=since)
        self.assertEqual(q["five"]["remaining_percent"], 90.0)
        self.assertEqual(q["observed_at"], self.now - 10)
        # 只有旧样本/别的号样本时无可归属样本
        root = self._session_dir([
            self._quota_line(since - 100, used=1, acct="id-a"),
            self._quota_line(self.now - 5, used=99, acct="id-other")])
        self.assertIsNone(cs.latest_session_quota(
            root, expected_account_id="id-a", current_since=since))

    def test_apply_quota_attribution_rules(self):
        since = self.now - 600
        base = {"five": {"remaining_percent": 50.0, "resets_at": self.now + 3600,
                         "window_minutes": 300}, "week": None,
                "observed_at": self.now, "account_id": None}
        e = {}
        # 无归属字段 + 身份未核实：不更新
        self.assertFalse(cs.apply_quota(e, dict(base), expected_account_id="id-a",
                                        current_since=since, now=self.now))
        self.assertEqual(e, {})
        # 无归属字段 + 身份已核实 + 事件在确认之后：可归属当前号
        self.assertTrue(cs.apply_quota(e, dict(base), expected_account_id="id-a",
                                       current_since=since, now=self.now,
                                       identity_verified=True))
        self.assertEqual(e["remaining_percent"], 50.0)
        self.assertEqual(e["five_observed_at"], self.now)
        # account_id 不匹配：丢弃
        e2 = {}
        self.assertFalse(cs.apply_quota(
            e2, {**base, "account_id": "id-other"}, expected_account_id="id-a",
            current_since=since, now=self.now, identity_verified=True))
        # 旧样本（事件早于 current_since）：即使 account_id 匹配也丢弃
        self.assertFalse(cs.apply_quota(
            e2, {**base, "account_id": "id-a", "observed_at": since - 1},
            expected_account_id="id-a", current_since=since, now=self.now,
            identity_verified=True))
        # 无事件时间：丢弃
        self.assertFalse(cs.apply_quota(
            e2, {**base, "observed_at": None}, expected_account_id="id-a",
            current_since=since, now=self.now, identity_verified=True))
        # 在线直达归属（用该号凭证取得）：可更新非当前号
        self.assertTrue(cs.apply_quota(
            e2, {**base, "account_id": "id-b"}, expected_account_id="id-b",
            now=self.now, direct_attribution=True))

    def test_pick_and_effective_unknown_not_100(self):
        now = self.now
        st = {"accounts": {
            "a": entry(2, now=now),
            "b": entry(50, now=now),
            "c": entry(1, resets_in=-10, observed_ago=3600, now=now),  # 已过重置
            "d": {"remaining_percent": 100, "resets_at": now + 3600},  # 缺观测
            "e": entry(90, now=now, quota_pending_refresh=True)}}      # 待刷新
        self.assertIsNone(cs.effective_remaining(st["accounts"]["c"], now))
        self.assertIsNone(cs.effective_remaining(st["accounts"]["d"], now))
        self.assertIsNone(cs.effective_remaining(st["accounts"]["e"], now))
        self.assertEqual(cs.pick_best(st, exclude="a", now=now), "b")
        # 无重置时间的旧样本过期未知；周窗口过期未知
        old = {"remaining_percent": 80, "resets_at": None,
               "five_observed_at": now - 100000}
        self.assertIsNone(cs.effective_remaining(old, now))
        wk = {"weekly_remaining_percent": 80, "weekly_resets_at": now - 10,
              "weekly_observed_at": now - 100000, "weekly_window_minutes": 10080}
        self.assertIsNone(cs.effective_weekly(wk, now))

    # ---------- 切换事务 ----------
    def test_switch_and_rollback(self):
        kc, st = self.kc_ab()
        cs.AUTH.write_bytes(auth_bytes("A2", "id-a"))  # 最新凭证
        cs.switch_to(kc, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assertEqual(kc.get("__backup__"), auth_bytes("A2", "id-a"))
        self.assertEqual(kc.get("a"), auth_bytes("A2", "id-a"))  # 回存最新
        self.assertEqual(st["current"], "b")
        self.assertTrue(st["current_confirmed"])
        self.assertGreaterEqual(st["current_since"], self.now)
        self.assert_no_pending()
        disk = self.disk_state()
        self.assertEqual(disk["current"], "b")
        self.assertTrue(disk["current_confirmed"])
        # 坏快照不切换，登录文件与台账不变
        kc.set("bad", b"not json")
        with self.assertRaises(Exception):
            cs.switch_to(kc, st, "bad")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assert_no_pending()

    def test_same_name_switch_noop_updates_credential(self):
        since = self.now - 600
        kc, st = self.kc_ab(current_since=since)
        cs.AUTH.write_bytes(auth_bytes("A2", "id-a"))
        before = cs.AUTH.read_bytes()
        cs.switch_to(kc, st, "a")  # 同名重复切换：无操作但回存最新
        self.assertEqual(cs.AUTH.read_bytes(), before)
        self.assertEqual(kc.get("a"), before)
        self.assertEqual(st["current"], "a")
        self.assertEqual(st["current_since"], since)  # 登录期间不重置
        self.assertTrue(st["current_confirmed"])
        self.assert_no_pending()
        self.assertEqual(self.disk_state()["current"], "a")

    def test_no_auth_rollback_not_history(self):
        # 原本无 auth.json，切换失败只清理本次写入，不恢复历史备份
        kc, st = self.kc_ab()
        kc.set("__backup__", auth_bytes("OLD", "id-old"))
        cs.AUTH.unlink()
        st["current"] = None; st["current_confirmed"] = False
        orig = cs.write_auth
        def boom(raw):
            cs.AUTH.write_bytes(raw); raise OSError("disk")
        with mock.patch.object(cs, "write_auth", boom):
            with self.assertRaises(OSError):
                cs.switch_to(kc, st, "b")
        self.assertFalse(cs.AUTH.exists())
        self.assert_no_pending()
        self.assertIsNone(st["current"])

    def test_state_save_fail_rolls_back_auth(self):
        kc, st = self.kc_ab()
        with mock.patch.object(cs, "save_state", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                cs.cmd_switch(kc, st, types.SimpleNamespace(name="b"))
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        self.assertEqual(st["current"], "a")
        self.assert_no_pending()
        err = cs.read_last_error()
        self.assertEqual(err["stage"], "switch")

    def test_ledger_commit_and_restore_both_fail_manual(self):
        # 台账提交与登录恢复同时失败：pending 残留、需人工恢复、停后续写入
        kc, st = self.kc_ab()
        orig = cs.write_auth; calls = []
        def flaky(raw):
            calls.append(raw)
            if len(calls) == 1:
                return orig(raw)          # 写入目标成功
            raise OSError("restore fail")  # 恢复原件失败
        with mock.patch.object(cs, "save_state", side_effect=OSError("full")), \
             mock.patch.object(cs, "write_auth", flaky):
            with self.assertRaises(cs.ManualRecoveryError) as cm:
                cs.switch_to(kc, st, "b")
        self.assertIn("需人工恢复", str(cm.exception))
        self.assertTrue(cs.PENDING.exists())
        pending = json.loads(cs.PENDING.read_text())
        self.assertNotIn("access_token", json.dumps(pending))  # pending 无凭证
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assertEqual(cs.read_last_error()["code"], "manual_recovery")
        # 后续写入全部停止
        with self.assertRaises(cs.ManualRecoveryError):
            cs.switch_to(kc, st, "a")
        with self.assertRaises(cs.ManualRecoveryError):
            cs.cmd_watch(kc, st, None)
        # 人工核对当前登录确为 b 后 recover 解除
        cs.cmd_recover(kc, st, types.SimpleNamespace(
            name="b", register=False, force_rebind=False, clear_no_login=False))
        self.assert_no_pending()
        self.assertEqual(self.disk_state()["current"], "b")
        self.assertTrue(self.disk_state()["current_confirmed"])

    def test_pending_clear_fail_after_commit_manual_no_rollback(self):
        kc, st = self.kc_ab()
        with mock.patch.object(cs, "_clear_pending", side_effect=OSError("x")):
            with self.assertRaises(cs.ManualRecoveryError):
                cs.switch_to(kc, st, "b")
        # 已提交的登录/台账不回滚，pending 保留待人工确认解除
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assertEqual(self.disk_state()["current"], "b")
        self.assertTrue(cs.PENDING.exists())
        cs.cmd_recover(kc, st, types.SimpleNamespace(
            name="b", register=False, force_rebind=False, clear_no_login=False))
        self.assert_no_pending()

    def test_external_rewrite_after_write_manual(self):
        kc, st = self.kc_ab()
        external = auth_bytes("C", "id-c")
        def external_write(raw):
            cs.AUTH.write_bytes(external)  # 模拟外部改写覆盖本次写入
        with mock.patch.object(cs, "write_auth", external_write):
            with self.assertRaises(cs.ManualRecoveryError):
                cs.switch_to(kc, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), external)  # 不覆盖外部文件
        self.assertTrue(cs.PENDING.exists())
        # recover --register 登记外部登录后解除
        cs.cmd_recover(kc, st, types.SimpleNamespace(
            name="c", register=True, force_rebind=False, clear_no_login=False))
        self.assert_no_pending()
        self.assertEqual(kc.get("c"), external)
        self.assertEqual(self.disk_state()["current"], "c")

    def test_external_rewrite_before_write_manual(self):
        kc, st = self.kc_ab()
        external = auth_bytes("C", "id-c")
        class SneakyKC(MemKC):
            def set(self, n, b):
                super().set(n, b)
                if n == "__backup__":
                    cs.AUTH.write_bytes(external)  # 备份后外部改写
        sk = SneakyKC(); sk.d = dict(kc.d)
        with self.assertRaises(cs.ManualRecoveryError):
            cs.switch_to(sk, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), external)
        self.assertTrue(cs.PENDING.exists())

    def test_pending_residue_blocks_writes_until_recover(self):
        # 进程中断模拟：pending 残留
        kc, st = self.kc_ab()
        self.write_state(st)
        cs._write_pending("switch", "a", "b", True,
                          auth_bytes("A", "id-a"), auth_bytes("B", "id-b"))
        for fn in (lambda: cs.switch_to(kc, st, "b"),
                   lambda: cs.cmd_watch(kc, st, None),
                   lambda: cs.cmd_add(kc, st, types.SimpleNamespace(
                       name="a", plan="", force_rebind=False)),
                   lambda: cs.cmd_ignite(kc, st, types.SimpleNamespace(
                       name="b", force=True))):
            with self.assertRaises(cs.ManualRecoveryError):
                fn()
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        # recover 名字与实际登录不符：拒绝且 pending 保留
        with self.assertRaises(cs.IdentityError):
            cs.cmd_recover(kc, st, types.SimpleNamespace(
                name="b", register=False, force_rebind=False, clear_no_login=False))
        self.assertTrue(cs.PENDING.exists())
        cs.cmd_recover(kc, st, types.SimpleNamespace(
            name="a", register=False, force_rebind=False, clear_no_login=False))
        self.assert_no_pending()
        self.assertTrue(self.disk_state()["current_confirmed"])

    def test_switch_reloads_state_inside_lock(self):
        # 调用方内存台账已过期（current=b），磁盘台账 current=a；
        # 锁内重读后按磁盘身份核实并成功切换
        kc, st_disk = self.kc_ab()
        self.write_state(st_disk)
        stale = {"current": "b", "current_confirmed": True,
                 "accounts": {"a": {}, "b": {}}}
        cs.cmd_switch(kc, stale, types.SimpleNamespace(name="b"))
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assertEqual(self.disk_state()["current"], "b")

    def test_two_processes_lock_interleave(self):
        kc, st = self.kc_ab()
        self.write_state(st)
        ready = Path(self._tmp.name) / "lock-ready"
        script = (
            "import os,sys,time,pathlib;"
            f"sys.path.insert(0,{str(Path(cs.__file__).parent)!r});"
            "import codex_switcher as cs;"
            "ctx=cs.process_lock();ctx.__enter__();"
            f"pathlib.Path({str(ready)!r}).write_text('1');"
            "time.sleep(1.2);ctx.__exit__(None,None,None)")
        env = {**os.environ, "CODEX_SWITCHER_HOME": str(self.home),
               "CODEX_HOME": str(self.codex_home)}
        proc = subprocess.Popen([sys.executable, "-c", script], env=env)
        try:
            for _ in range(100):
                if ready.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(ready.exists(), "子进程未拿到锁")
            with self.assertRaises(cs.LockBusyError):
                cs.cmd_switch(kc, st, types.SimpleNamespace(name="b"))
            self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        finally:
            proc.wait(timeout=10)
        cs.cmd_switch(kc, st, types.SimpleNamespace(name="b"))
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))

    def test_identity_guard(self):
        kc, st = self.kc_ab()
        cs.AUTH.write_bytes(auth_bytes("C", "id-c"))  # 工具外换了号
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "b")
        self.assertEqual(kc.get("a"), auth_bytes("A", "id-a"))  # 快照未污染
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("C", "id-c"))
        self.assert_no_pending()
        self.assertFalse(self.disk_state()["current_confirmed"])  # 标未确认
        # watch 同样守卫：标未确认、不刷额度、不自动切、写 last_error
        st2 = {"current": "a", "current_confirmed": True,
               "current_since": self.now - 600,
               "accounts": {"a": entry(1, now=self.now),
                            "b": entry(90, now=self.now)}}
        cs.cmd_watch(kc, st2, None)
        self.assertEqual(st2["current"], "a")
        self.assertFalse(self.disk_state()["current_confirmed"])
        self.assertEqual(cs.read_last_error()["code"], "identity_unconfirmed")

    def test_credential_mode_guard(self):
        kc, st = self.kc_ab()
        # 目标快照 API Key 模式：拒绝
        kc.set("api", json.dumps({"auth_mode": "apikey",
                                  "OPENAI_API_KEY": "sk-x",
                                  "tokens": {"access_token": "T",
                                             "account_id": "id-api"}}).encode())
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "api")
        # 目标快照缺 access_token：拒绝
        kc.set("notoken", json.dumps({"auth_mode": "chatgpt",
                                      "tokens": {"account_id": "id-n"}}).encode())
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "notoken")
        # 现有登录 auth_mode 不明确：拒绝
        cs.AUTH.write_bytes(auth_bytes("A", "id-a", mode="oauth"))
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "b")
        # auth_mode=file 类可接受；无 auth_mode 但 tokens 完整也可接受
        cs.AUTH.write_bytes(auth_bytes("A", "id-a", mode="file"))
        kc.set("a", auth_bytes("A", "id-a", mode="file"))
        st["current_confirmed"] = True
        cs.switch_to(kc, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assert_no_pending()

    def test_identity_unknown_forbidden(self):
        kc, st = self.kc_ab()
        cs.AUTH.write_bytes(b'{"tokens":{"access_token":"X"}}')  # 无 account_id
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "b")
        kc.set("noid", b'{"tokens":{"access_token":"N"}}')
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        st["current_confirmed"] = True
        with self.assertRaises(cs.IdentityError):
            cs.switch_to(kc, st, "noid")

    def test_backup_verify_fail_stops(self):
        kc, st = self.kc_ab()
        class CorruptKC(MemKC):
            def set(self, n, b):
                self.d[n] = b"corrupted" if n == "__backup__" else b
        ck = CorruptKC(); ck.d = dict(kc.d)
        with self.assertRaises(cs.KeychainVerifyError):
            cs.switch_to(ck, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        self.assert_no_pending()  # 登录文件未动，pending 已清理

    def test_rollback_only_this_backup(self):
        kc, st = self.kc_ab()
        kc.set("__backup__", auth_bytes("OLD", "id-old"))
        orig = cs.write_auth; calls = []
        def flaky(raw):
            calls.append(raw)
            if len(calls) == 1:
                cs.AUTH.write_bytes(raw); raise OSError("boom")
            return orig(raw)
        with mock.patch.object(cs, "write_auth", flaky):
            with self.assertRaises(OSError):
                cs.switch_to(kc, st, "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        self.assert_no_pending()

    def test_process_lock_blocks_write(self):
        kc, st = self.kc_ab()
        with cs.process_lock():
            with self.assertRaises(cs.LockBusyError):
                cs.cmd_switch(kc, st, types.SimpleNamespace(name="b"))
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))

    def test_write_auth_temp_cleanup_and_exclusive(self):
        kc, st = self.kc_ab()
        before = set(cs.CODEX_HOME.iterdir())
        with mock.patch.object(cs.os, "replace", side_effect=OSError("x")):
            with self.assertRaises(OSError):
                cs.write_auth(auth_bytes("B", "id-b"))
        self.assertEqual(set(cs.CODEX_HOME.iterdir()), before)
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        # 临时文件权限 0600：拦截 mkstemp 记录 mode 由 fchmod 保证，
        # 这里验证写入后 auth.json 为 0600
        cs.write_auth(auth_bytes("B", "id-b"))
        self.assertEqual(oct(cs.AUTH.stat().st_mode & 0o777), "0o600")

    # ---------- 登记 / 重绑 ----------
    def test_add_and_rebind_requires_force_and_clears_quota(self):
        kc = MemKC()
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        st = {"current": None, "accounts": {}}
        cs.cmd_add(kc, st, types.SimpleNamespace(
            name="a", plan="plus", force_rebind=False))
        self.assertEqual(kc.get("a"), auth_bytes("A", "id-a"))
        self.assertTrue(self.disk_state()["current_confirmed"])
        self.assert_no_pending()
        # 给 a 写上额度窗口记录，再换登录为 B 试图重绑同名
        disk = self.disk_state()
        disk["accounts"]["a"].update(entry(42, now=self.now,
                                           weekly_remaining_percent=33.0,
                                           weekly_resets_at=self.now + 86400,
                                           weekly_observed_at=self.now))
        self.write_state(disk)
        cs.AUTH.write_bytes(auth_bytes("B", "id-b"))
        st2 = self.disk_state()
        with self.assertRaises(cs.IdentityError):
            cs.cmd_add(kc, st2, types.SimpleNamespace(
                name="a", plan="", force_rebind=False))
        self.assertEqual(kc.get("a"), auth_bytes("A", "id-a"))  # 未覆盖
        self.assertEqual(self.disk_state()["accounts"]["a"]["remaining_percent"], 42)
        # 显式确认重绑：快照更新、旧额度窗口与套餐清空
        cs.cmd_add(kc, st2, types.SimpleNamespace(
            name="a", plan="", force_rebind=True))
        self.assertEqual(kc.get("a"), auth_bytes("B", "id-b"))
        e = self.disk_state()["accounts"]["a"]
        self.assertIsNone(e["remaining_percent"])
        self.assertIsNone(e["resets_at"])
        self.assertIsNone(e["weekly_remaining_percent"])
        self.assertIsNone(e["five_observed_at"])
        self.assertNotIn("plan", e)
        self.assertEqual(e["account_id"], "id-b")
        self.assert_no_pending()

    def test_add_state_save_fail_rolls_back_snapshot(self):
        kc = MemKC()
        cs.AUTH.write_bytes(auth_bytes("B", "id-b"))
        st = {"current": None, "accounts": {}}
        with mock.patch.object(cs, "save_state", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                cs.cmd_add(kc, st, types.SimpleNamespace(
                    name="b", plan="", force_rebind=False))
        self.assertIsNone(kc.get("b"))  # 新快照已回滚删除
        self.assert_no_pending()

    # ---------- Keychain 错误区分 ----------
    def test_keychain_error_kinds_no_stderr_leak(self):
        kc = cs.Keychain(backend="cli")
        secret = "SECRET-STDERR-TOKEN"
        def run_result(rc, out=""):
            return types.SimpleNamespace(returncode=rc, stdout=out, stderr=secret)
        with mock.patch.object(cs.subprocess, "run", return_value=run_result(44)):
            self.assertIsNone(kc.get("a"))  # 条目缺失
            self.assertFalse(kc.delete("a"))
        with mock.patch.object(cs.subprocess, "run", return_value=run_result(1)):
            with self.assertRaises(cs.KeychainAccessError) as cm:
                kc.get("a")
            self.assertEqual(cm.exception.code, "kc_get_1")
            self.assertNotIn(secret, str(cm.exception))
            with self.assertRaises(cs.KeychainAccessError) as cm2:
                kc.set("a", b"x")
            self.assertNotIn(secret, str(cm2.exception))
        with mock.patch.object(cs.subprocess, "run",
                               return_value=run_result(0, "!!!not-b64!!!")):
            with self.assertRaises(cs.KeychainDecodeError) as cm3:
                kc.get("a")
            self.assertEqual(cm3.exception.code, "kc_get_decode")
        # 逐字节回读校验保留
        mem = MemKC()
        cs.verified_set(mem, "a", b"raw-bytes")
        self.assertEqual(mem.get("a"), b"raw-bytes")
        class Corrupt(MemKC):
            def set(self, n, b): self.d[n] = b"other"
        with self.assertRaises(cs.KeychainVerifyError):
            cs.verified_set(Corrupt(), "a", b"raw-bytes")

    def test_native_keychain_large_payload_and_errors(self):
        store = {}
        raw_data_store = {}
        calls = []

        class FakeBackend:
            def set(self, service, name, secret_bytes):
                calls.append(("set", service, name, len(secret_bytes)))
                mode = raw_data_store.get("__mode__")
                if mode == "fail_set":
                    raise cs.KeychainAccessError("set", "kc_set_-25308")
                if (service, name) in store:
                    calls.append(("update", service, name))
                else:
                    calls.append(("add", service, name))
                store[(service, name)] = secret_bytes

            def get(self, service, name):
                mode = raw_data_store.get("__mode__")
                if mode == "fail_get":
                    raise cs.KeychainAccessError("get", "kc_get_-25308")
                if mode == "bad_b64":
                    raise cs.KeychainDecodeError("get", "kc_get_decode")
                return store.get((service, name))

            def delete(self, service, name):
                mode = raw_data_store.get("__mode__")
                if mode == "fail_delete":
                    raise cs.KeychainAccessError("delete", "kc_delete_-25308")
                return store.pop((service, name), None) is not None

        fake = FakeBackend()
        kc = cs.Keychain(backend="native", service="com.aiweko.test-svc")
        big1 = b'{"tokens":{"access_token":"' + b"A" * 6000 + b'","account_id":"id-1"}}'
        big2 = b'{"tokens":{"access_token":"' + b"B" * 8000 + b'","account_id":"id-1"}}'
        with mock.patch.object(cs, "_get_native_kc_backend", return_value=fake):
            self.assertIsNone(kc.get("主力号"))
            self.assertFalse(kc.delete("主力号"))
            cs.verified_set(kc, "主力号", big1)
            self.assertEqual(kc.get("主力号"), big1)
            # Duplicate updates in place
            cs.verified_set(kc, "主力号", big2)
            self.assertEqual(kc.get("主力号"), big2)
            self.assertIn(("update", "com.aiweko.test-svc", "主力号"), calls)
            self.assertTrue(kc.delete("主力号"))
            self.assertIsNone(kc.get("主力号"))

            raw_data_store["__mode__"] = "fail_set"
            with self.assertRaises(cs.KeychainAccessError) as cm:
                kc.set("主力号", b"x")
            self.assertEqual(cm.exception.code, "kc_set_-25308")
            raw_data_store["__mode__"] = "fail_get"
            with self.assertRaises(cs.KeychainAccessError) as cm2:
                kc.get("主力号")
            self.assertEqual(cm2.exception.code, "kc_get_-25308")
            raw_data_store["__mode__"] = "bad_b64"
            with self.assertRaises(cs.KeychainDecodeError) as cm3:
                kc.get("主力号")
            self.assertEqual(cm3.exception.code, "kc_get_decode")
            raw_data_store["__mode__"] = "fail_delete"
            with self.assertRaises(cs.KeychainAccessError) as cm4:
                kc.delete("主力号")
            self.assertEqual(cm4.exception.code, "kc_delete_-25308")

        # Directly verify _NativeKeychainBackend OSStatus branching with fake Sec/CF calls
        backend = object.__new__(cs._NativeKeychainBackend)
        backend._dict_key_cb = 1
        backend._dict_val_cb = 1
        backend._bool_true = 1
        backend._k_class = 1
        backend._v_generic = 2
        backend._k_service = 3
        backend._k_account = 4
        backend._k_value_data = 5
        backend._k_return_data = 6
        released = []
        cf_map = {}
        next_ref = [100]
        def alloc(val):
            ref = next_ref[0]; next_ref[0] += 1
            cf_map[ref] = val
            return ref
        class FakeCF:
            def CFStringCreateWithBytes(self, _a, b, _n, _e, _x): return alloc(b.decode("utf-8"))
            def CFDataCreate(self, _a, b, _n): return alloc(bytes(b))
            def CFDataGetLength(self, ref): return len(cf_map[ref.value])
            def CFDataGetBytePtr(self, ref):
                raw = cf_map[ref.value]
                buf = cs.ctypes.create_string_buffer(raw, len(raw))
                cf_map[("buf", ref.value)] = buf
                return cs.ctypes.addressof(buf)
            def CFDictionaryCreateMutable(self, _a, _c, _k, _v): return alloc({})
            def CFDictionarySetValue(self, d, k, v): cf_map[d][k] = v
            def CFRelease(self, ref):
                v = ref.value if hasattr(ref, "value") else ref
                released.append(v)
        sec_state = {"items": {}}
        class FakeSec:
            def SecItemAdd(self, q, _o):
                d = cf_map[q]
                key = (cf_map[d[3]], cf_map[d[4]])
                if key in sec_state["items"]:
                    return -25299
                sec_state["items"][key] = cf_map[d[5]]
                return 0
            def SecItemUpdate(self, q, u):
                d = cf_map[q]
                key = (cf_map[d[3]], cf_map[d[4]])
                if key not in sec_state["items"]:
                    return -25300
                sec_state["items"][key] = cf_map[cf_map[u][5]]
                return 0
            def SecItemCopyMatching(self, q, out_ptr):
                d = cf_map[q]
                key = (cf_map[d[3]], cf_map[d[4]])
                if key not in sec_state["items"]:
                    return -25300
                ref = alloc(sec_state["items"][key])
                out_ptr._obj.value = ref
                return 0
            def SecItemDelete(self, q):
                d = cf_map[q]
                key = (cf_map[d[3]], cf_map[d[4]])
                return 0 if sec_state["items"].pop(key, None) is not None else -25300
        backend._cf = FakeCF()
        backend._sec = FakeSec()
        self.assertIsNone(backend.get("svc", "主力号"))
        self.assertFalse(backend.delete("svc", "主力号"))
        backend.set("svc", "主力号", big1)
        self.assertEqual(backend.get("svc", "主力号"), big1)
        backend.set("svc", "主力号", big2)  # triggers -25299 -> SecItemUpdate
        self.assertEqual(backend.get("svc", "主力号"), big2)
        self.assertTrue(backend.delete("svc", "主力号"))
        self.assertIsNone(backend.get("svc", "主力号"))
        self.assertTrue(len(released) > 0)

    # ---------- 严格类型校验 ----------
    def test_config_strict_types_string_false(self):
        for bad in ({"ignite_enabled": "false"},
                    {"threshold_percent": "5"},
                    {"threshold_percent": True},
                    {"threshold_percent": 101},
                    {"quiet_start_hour": 24},
                    {"ignite_model": 3},
                    {"resume_command": "echo hi"},
                    {"ignite_command": ["/bin/echo", 3]}):
            cs.CONFIG.write_text(json.dumps(bad))
            with self.assertRaises(cs.ValidationError, msg=str(bad)):
                cs.config()
            self.assertEqual(json.loads(cs.CONFIG.read_text()), bad)  # 原文件保留
        # 缺字段用默认、未知字段保留、空字符串命令兼容为未配置
        cs.CONFIG.write_text(json.dumps(
            {"threshold_percent": 7, "future_field": {"x": 1},
             "resume_command": ""}))
        cfg = cs.config()
        self.assertEqual(cfg["threshold_percent"], 7)
        self.assertEqual(cfg["future_field"], {"x": 1})
        self.assertEqual(cfg["ignite_enabled"], False)

    def test_state_strict_types_string_false(self):
        for bad in ({"accounts": {}, "current": "a", "current_confirmed": "false"},
                    {"accounts": [], "current": None},
                    {"accounts": {"a": {"remaining_percent": "80"}}, "current": "a"},
                    {"accounts": {"a": {"remaining_percent": 120}}, "current": "a"},
                    {"accounts": {"a": {"quota_pending_refresh": "false"}},
                     "current": "a"},
                    {"accounts": {"a": {"ignite_failures": True}}, "current": "a"},
                    {"accounts": {}, "current": 3}):
            cs.STATE.write_text(json.dumps(bad))
            with self.assertRaises(cs.ValidationError, msg=str(bad)):
                cs.load_state()
            self.assertEqual(json.loads(cs.STATE.read_text()), bad)
        # 旧台账缺字段兼容、未知字段保留
        cs.STATE.write_text(json.dumps(
            {"accounts": {"a": {"remaining_percent": 50, "future": 1}},
             "current": "a", "future_top": True}))
        st = cs.load_state()
        self.assertEqual(st["accounts"]["a"]["future"], 1)
        self.assertEqual(st["future_top"], True)

    def test_config_corrupt_not_overwritten(self):
        cs.CONFIG.write_text("{broken")
        with self.assertRaises(cs.ValidationError):
            cs.config()
        self.assertEqual(cs.CONFIG.read_text(), "{broken")

    # ---------- 选号 / 周额度 ----------
    def test_name_and_weekly(self):
        for bad in ['a"b', "a|b", "__backup__", "a\nb", ""]:
            with self.assertRaises(ValueError):
                cs.validate_name(bad)
        self.assertEqual(cs.validate_name("主力号"), "主力号")
        now = self.now
        st = {"accounts": {
            "a": entry(2, now=now),
            "b": entry(100, now=now, weekly_remaining_percent=0,
                       weekly_resets_at=now + 86400, weekly_observed_at=now,
                       weekly_window_minutes=10080),  # 周耗尽不选
            "c": entry(60, now=now, weekly_remaining_percent=50,
                       weekly_resets_at=now + 86400, weekly_observed_at=now,
                       weekly_window_minutes=10080)}}
        self.assertEqual(cs.pick_best(st, exclude="a", now=now), "c")

    def test_pick_plan_rank_and_skip_low(self):
        now = self.now
        st = {"accounts": {
            "cur": entry(1, now=now),
            "biz": entry(90, now=now, plan="business"),
            "plus": entry(40, now=now, plan="plus"),
            "low": entry(2, now=now, plan="plus")}}
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now), "plus")
        st["accounts"]["plus"]["remaining_percent"] = 2
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now), "biz")

    def test_pick_threshold_consistent(self):
        now = self.now
        st = {"accounts": {
            "cur": entry(1, now=now),
            "plus": entry(4, now=now, plan="plus"),
            "biz": entry(90, now=now, plan="business")}}
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now, threshold=5), "biz")

    def test_weekly_not_five(self):
        q = cs.parse_rate_limits({"rate_limits": {"limit_id": "codex",
            "primary": {"used_percent": 99, "window_minutes": 10080,
                        "resets_at": self.now + 86400}}}, event_time=self.now)
        q["observed_at"] = self.now
        self.assertIsNone(q["five"])
        self.assertEqual(q["week"]["remaining_percent"], 1.0)
        e = entry(50, resets_in=3600, now=self.now)
        self.assertTrue(cs.apply_quota(
            e, q, expected_account_id="id-a", current_since=self.now - 600,
            now=self.now, identity_verified=True))
        self.assertEqual(e["remaining_percent"], 50)  # 五小时不被周冲掉
        self.assertEqual(e["weekly_observed_at"], self.now)
        self.assertEqual(e["five_observed_at"], self.now)

    # ---------- watch 自动切换 ----------
    def test_watch_autoswitch(self):
        kc, st = self.kc_ab()
        st["accounts"]["a"] = entry(3, now=self.now, account_id="id-a")
        st["accounts"]["b"] = entry(80, now=self.now, account_id="id-b")
        quota = {"five": {"remaining_percent": 3.0, "resets_at": self.now + 3600,
                          "window_minutes": 300}, "week": None,
                 "observed_at": self.now, "account_id": "id-a"}
        with mock.patch.object(cs, "latest_session_quota", return_value=quota):
            cs.cmd_watch(kc, st, None)
        self.assertEqual(st["current"], "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assertEqual(self.disk_state()["current"], "b")
        self.assert_no_pending()

    def test_watch_no_fresh_quota_no_switch(self):
        kc, st = self.kc_ab()
        st["accounts"]["a"] = entry(1, now=self.now, account_id="id-a")
        st["accounts"]["b"] = entry(90, now=self.now, account_id="id-b")
        for q in (None, {"five": {"remaining_percent": 1.0,
                                   "resets_at": self.now + 3600,
                                   "window_minutes": 300}, "week": None,
                          "observed_at": self.now - 100000,
                          "account_id": "id-a"}):
            with mock.patch.object(cs, "latest_session_quota", return_value=q):
                cs.cmd_watch(kc, st, None)
            self.assertEqual(st["current"], "a")
            self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))

    def test_watch_unknown_candidate_not_picked(self):
        kc, st = self.kc_ab()
        st["accounts"]["a"] = entry(3, now=self.now, account_id="id-a")
        # b 已过重置无新样本：未知，不推算满额、不选
        st["accounts"]["b"] = entry(1, resets_in=-60, observed_ago=3600,
                                    now=self.now, account_id="id-b")
        quota = {"five": {"remaining_percent": 3.0, "resets_at": self.now + 3600,
                          "window_minutes": 300}, "week": None,
                 "observed_at": self.now, "account_id": "id-a"}
        with mock.patch.object(cs, "latest_session_quota", return_value=quota):
            cs.cmd_watch(kc, st, None)
        self.assertEqual(st["current"], "a")

    # ---------- 命令列表形式 ----------
    def test_auto_resume_command_list(self):
        marker = Path(self._tmp.name) / "resumed.txt"
        code = ("import os,pathlib;"
                f"pathlib.Path({str(marker)!r}).write_text("
                "os.environ['CODEX_SWITCHER_ACCOUNT']+':'+"
                "os.environ['CODEX_SWITCHER_RESUME_MESSAGE'])")
        cfg = {"resume_command": [sys.executable, "-c", code],
               "resume_message": "继续"}
        cs.auto_resume(cfg, "备用号")
        self.assertEqual(marker.read_text(), "备用号:继续")
        # 字符串/shell 形式拒绝
        with self.assertRaises(cs.ValidationError):
            cs.auto_resume({"resume_command": "echo hi"}, "备用号")
        # shell 元字符参数不被 shell 执行
        marker2 = Path(self._tmp.name) / "pwned.txt"
        cs.run_config_command(
            [sys.executable, "-c", "import sys; print(sys.argv[1])",
             f"; touch {marker2}"], dict(os.environ), stage="resume")
        self.assertFalse(marker2.exists())
        # 退出码失败如实报错
        with self.assertRaises(cs.CommandError) as cm:
            cs.run_config_command([sys.executable, "-c", "raise SystemExit(3)"],
                                  dict(os.environ), stage="resume")
        self.assertEqual(cm.exception.code, "resume_exit_3")

    def test_restart_desktop_waits_for_exit_and_uses_bundle_id(self):
        events = []
        running_seq = iter([True, True, True, True, False, False, True])

        def fake_is_running(target, bundle_id=None):
            val = next(running_seq)
            events.append(("running", target, bundle_id, val))
            return val

        def fake_run(cmd, capture_output=True, timeout=10, **kw):
            events.append(("run", cmd))
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.object(cs, "_resolve_app_bundle_id", return_value="com.openai.codex"), \
             mock.patch.object(cs, "_is_app_running", side_effect=fake_is_running), \
             mock.patch.object(cs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(cs.time, "sleep"):
            cs.restart_desktop("Codex", quit_timeout=5.0, launch_timeout=2.0, poll_interval=0.01)

        run_cmds = [e[1] for e in events if e[0] == "run"]
        self.assertEqual(run_cmds[0], ["osascript", "-e", 'tell application id "com.openai.codex" to quit'])
        self.assertEqual(run_cmds[1], ["open", "-b", "com.openai.codex"])
        # Ensure open -b happened only after running returned False
        open_idx = next(i for i, e in enumerate(events) if e[0] == "run" and e[1][0] == "open")
        last_true_before_open = max(i for i, e in enumerate(events[:open_idx]) if e[0] == "running" and e[3] is True)
        self.assertTrue(any(e[0] == "running" and e[3] is False for e in events[last_true_before_open:open_idx]))

    def test_restart_desktop_retries_launch_if_process_not_up(self):
        running_seq = iter([False, False, False, True])
        open_calls = []

        def fake_run(cmd, capture_output=True, timeout=10, **kw):
            if cmd[0] == "open":
                open_calls.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.object(cs, "_resolve_app_bundle_id", return_value="com.openai.codex"), \
             mock.patch.object(cs, "_is_app_running", side_effect=lambda *a, **k: next(running_seq)), \
             mock.patch.object(cs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(cs.time, "sleep"):
            cs.restart_desktop("Codex", quit_timeout=1.0, launch_timeout=0.0, poll_interval=0.01)

        self.assertEqual(len(open_calls), 2)
        self.assertEqual(open_calls, [["open", "-b", "com.openai.codex"], ["open", "-b", "com.openai.codex"]])

    def test_restart_desktop_fallback_without_bundle_id(self):
        run_cmds = []
        running_seq = iter([False, True])

        def fake_run(cmd, capture_output=True, timeout=10, **kw):
            run_cmds.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.object(cs, "_resolve_app_bundle_id", return_value=None), \
             mock.patch.object(cs, "_is_app_running", side_effect=lambda *a, **k: next(running_seq)), \
             mock.patch.object(cs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(cs.time, "sleep"):
            cs.restart_desktop("Codex", quit_timeout=1.0, launch_timeout=1.0, poll_interval=0.01)

        self.assertEqual(run_cmds[0], ["osascript", "-e", 'tell application "Codex" to quit'])
        self.assertEqual(run_cmds[1], ["open", "-a", "Codex"])

    def test_notify_disabled_in_test_env(self):
        with mock.patch.dict(os.environ, {"CODEX_SWITCHER_DISABLE_NOTIFY": "1"}), \
             mock.patch.object(cs.subprocess, "run") as srun:
            self.assertTrue(cs.notify("Codex 账号池已耗尽", "测试静默"))
            srun.assert_not_called()

    def test_notify_writes_jsonl_queue_without_osascript(self):
        with mock.patch.dict(os.environ, {"CODEX_SWITCHER_DISABLE_NOTIFY": "0"}), \
             mock.patch.object(cs.subprocess, "run") as srun:
            qpath = cs._notify_events_path()
            qpath.unlink(missing_ok=True)
            for i in range(35):
                ok = cs.notify(
                    f"Codex 已自动切换 #{i}",
                    "已切到 003，请在原对话发「继续」",
                    kind="switch_resume",
                    account="003",
                    resume_message="继续",
                    app_name="Codex",
                )
                self.assertTrue(ok)
            srun.assert_not_called()
            self.assertTrue(qpath.exists())
            self.assertEqual(os.stat(qpath).st_mode & 0o777, 0o600)
            rows = [json.loads(line) for line in qpath.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(rows), 30)
            self.assertEqual(rows[-1]["kind"], "switch_resume")
            self.assertEqual(rows[-1]["account"], "003")
            self.assertEqual(rows[-1]["resume_message"], "继续")
            self.assertEqual(rows[-1]["app_name"], "Codex")
            self.assertIn("#34", rows[-1]["title"])

    def test_watch_ignites_before_online_quota_overwrites_resets_at(self):
        kc, st = self.kc_ab()
        now = time.time()
        # Make current a healthy, backup b expired (resets_at in past)
        st["accounts"]["a"] = entry(80.0, resets_in=3600, observed_ago=0, now=now, account_id="id-a")
        st["accounts"]["b"] = entry(5.0, resets_in=-60, observed_ago=3600, now=now, account_id="id-b")
        cs.save_state(st)
        cs._atomic_write_json(cs._config_path(), {
            **cs.DEFAULTS,
            "online_quota": True,
            "cli_quota": False,
            "ignite_enabled": True,
            "ignite_model": "gpt-6.3-astra",
            "quiet_start_hour": 23,
            "quiet_end_hour": 7,
        })
        events = []

        def fake_ignite(raw, model):
            events.append(("ignite", cs.auth_tokens(raw)[1]))
            return True

        def fake_oq(raw):
            acct = cs.auth_tokens(raw)[1]
            events.append(("online_quota", acct))
            return {
                "five": {"remaining_percent": 100.0 if acct == "id-b" else 80.0,
                         "window_minutes": 300, "resets_at": now + 18000},
                "week": None,
                "observed_at": now,
                "account_id": acct,
                "source": "online",
            }

        # Ensure test runs outside quiet hours regardless of wall clock
        with mock.patch.object(cs, "_quiet", return_value=False), \
             mock.patch.object(cs, "ignite_request", side_effect=fake_ignite), \
             mock.patch.object(cs, "fetch_online_quota", side_effect=fake_oq), \
             mock.patch.object(cs, "latest_session_quota", return_value=None):
            cs.cmd_watch(kc, st, types.SimpleNamespace(force_online=True))

        self.assertIn(("ignite", "id-b"), events)
        ignite_idx = events.index(("ignite", "id-b"))
        oq_idx = events.index(("online_quota", "id-b"))
        self.assertLess(ignite_idx, oq_idx)
        self.assertIsNotNone(st["accounts"]["b"]["last_ignite_for"])
        self.assertFalse(st["accounts"]["b"].get("unignited_window", False))

    def test_sliding_unignited_100_percent_window_triggers_ignite(self):
        kc, st = self.kc_ab()
        now = time.time()
        st["accounts"]["b"] = entry(100.0, resets_in=17000, observed_ago=600, now=now, account_id="id-b")
        st["accounts"]["b"]["quota_pending_refresh"] = False
        q = {
            "five": {"remaining_percent": 100.0, "window_minutes": 300, "resets_at": now + 18000},
            "week": None,
            "observed_at": now,
            "account_id": "id-b",
            "source": "online",
        }
        updated = cs.apply_quota(st["accounts"]["b"], q, expected_account_id="id-b", now=now, direct_attribution=True)
        self.assertTrue(updated)
        self.assertTrue(st["accounts"]["b"]["unignited_window"])
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "gpt-6.3-astra"}
        with mock.patch.object(cs, "_quiet", return_value=False):
            self.assertTrue(cs.ignite_due(st["accounts"]["b"], now=now, cfg=cfg))
            with mock.patch.object(cs, "ignite_request", return_value=True):
                self.assertTrue(cs._do_ignite_locked(kc, st, "b", cfg))
            self.assertFalse(st["accounts"]["b"]["unignited_window"])
            self.assertFalse(cs.ignite_due(st["accounts"]["b"], now=now, cfg=cfg))

    # ---------- 点火 ----------
    def test_ignite_due(self):
        cfg = {**cs.DEFAULTS}
        noon = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))
        night = time.mktime((2026, 12, 23, 2, 0, 0, 0, 0, -1))
        e = {"resets_at": noon - 60, "last_ignite_for": None}
        self.assertTrue(cs.ignite_due(e, now=noon, cfg=cfg))
        self.assertFalse(cs.ignite_due(e, now=night, cfg=cfg))
        e2 = {"resets_at": noon - 60, "last_ignite_for": noon - 60}
        self.assertFalse(cs.ignite_due(e2, now=noon, cfg=cfg))
        e3 = {"resets_at": noon + 3600, "last_ignite_for": None}
        self.assertFalse(cs.ignite_due(e3, now=noon, cfg=cfg))

    def test_quiet_hours_boundaries(self):
        cfg = {**cs.DEFAULTS}
        for hour, due in ((22, True), (23, False), (0, False), (6, False), (7, True)):
            t = time.mktime((2026, 12, 23, hour, 0, 0, 0, 0, -1))
            e = {"resets_at": t - 60, "last_ignite_for": None}
            self.assertEqual(cs.ignite_due(e, now=t, cfg=cfg), due, hour)

    def test_ignite_disabled_all_entries(self):
        kc, st = self.kc_ab()
        cfg = {**cs.DEFAULTS, "ignite_enabled": False}
        with mock.patch.object(cs, "ignite_request") as req:
            self.assertFalse(cs.do_ignite(kc, st, "b", cfg, force=True))
            req.assert_not_called()
        cs.CONFIG.write_text(json.dumps({"ignite_enabled": False}))
        with mock.patch.object(cs, "_do_ignite_locked") as di:
            cs.cmd_ignite(kc, st, types.SimpleNamespace(name="b", force=True))
            di.assert_not_called()

    def test_ignite_failure_backoff_and_cap(self):
        kc, st = self.kc_ab()
        st["accounts"]["b"] = {"resets_at": self.now - 60, "last_ignite_for": None,
                               "account_id": "id-b"}
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "m",
               "ignite_max_failures": 2, "ignite_backoff_seconds": 900}
        with mock.patch.object(cs, "ignite_request",
                               side_effect=RuntimeError("secret-detail")):
            self.assertFalse(cs.do_ignite(kc, st, "b", cfg))
            e = st["accounts"]["b"]
            self.assertFalse(cs.ignite_due(e, now=time.time(), cfg=cfg))
            self.assertFalse(cs.do_ignite(kc, st, "b", cfg, force=True))
            self.assertFalse(cs.do_ignite(kc, st, "b", cfg, force=True))
        self.assertEqual(st["accounts"]["b"]["ignite_failures"], 2)
        self.assertEqual(self.disk_state()["accounts"]["b"]["ignite_failures"], 2)
        err = cs.read_last_error()
        self.assertEqual(err["stage"], "ignite")
        self.assertNotIn("secret-detail", json.dumps(err))

    def test_ignite_success_unknown_pending_refresh(self):
        kc, st = self.kc_ab()
        resets = self.now - 60
        st["accounts"]["b"] = entry(1, resets_in=-60, observed_ago=3600,
                                    now=self.now, account_id="id-b",
                                    last_ignite_for=None)
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "m"}
        with mock.patch.object(cs, "ignite_request", return_value=True):
            self.assertTrue(cs.do_ignite(kc, st, "b", cfg))
        e = self.disk_state()["accounts"]["b"]
        self.assertIsNone(e["remaining_percent"])       # 不推算 100%
        self.assertTrue(e["quota_pending_refresh"])     # 标待刷新
        self.assertEqual(e["last_ignite_for"], resets)  # 保留防重复
        self.assertIsNone(cs.effective_remaining(e))
        self.assertFalse(cs.ignite_due(e, cfg={**cfg}))
        # 待刷新账号不被自动选号选中
        st2 = {"accounts": {"a": entry(1, now=self.now), "b": e}}
        self.assertIsNone(cs.pick_best(st2, exclude="a"))

    def test_ignite_command_list_failure_visible(self):
        kc, st = self.kc_ab()
        st["accounts"]["b"] = {"resets_at": self.now - 60,
                               "last_ignite_for": None, "account_id": "id-b"}
        cfg = {**cs.DEFAULTS, "ignite_enabled": True,
               "ignite_command": [sys.executable, "-c", "raise SystemExit(3)"]}
        self.assertFalse(cs.do_ignite(kc, st, "b", cfg, force=True))
        self.assertEqual(cs.read_last_error()["code"], "ignite_exit_3")
        # 字符串命令形式在配置校验阶段拒绝
        with self.assertRaises(cs.ValidationError):
            cs.do_ignite(kc, st, "b",
                         {**cfg, "ignite_command": "echo hi"}, force=True)

    def test_force_ignite_early_keeps_due(self):
        kc, st = self.kc_ab()
        noon = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))
        st["accounts"]["b"] = {"resets_at": noon + 3600, "last_ignite_for": None,
                               "account_id": "id-b"}
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "m"}
        with mock.patch.object(cs.time, "time", return_value=noon), \
                mock.patch.object(cs, "ignite_request", return_value=True):
            self.assertTrue(cs.do_ignite(kc, st, "b", cfg, force=True))
        e = st["accounts"]["b"]
        self.assertIsNone(e["last_ignite_for"])  # 不占用重置后名额
        self.assertTrue(e["quota_pending_refresh"])
        self.assertTrue(cs.ignite_due(e, now=noon + 3660, cfg=cfg))

    def test_online_quota_attribution_and_mismatch(self):
        raw = auth_bytes("B", "id-b")
        def fake_urlopen(payload):
            class Resp:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def read(self): return json.dumps(payload).encode()
            return lambda req, timeout=15: Resp()
        good = {"rate_limit": {"primary_window":
                {"used_percent": 20, "limit_window_seconds": 18000,
                 "reset_at": self.now + 3600}}}
        with mock.patch.object(cs.urllib.request, "urlopen", fake_urlopen(good)):
            q = cs.fetch_online_quota(raw)
        self.assertEqual(q["account_id"], "id-b")
        e = entry(1, resets_in=-60, observed_ago=3600, now=self.now,
                  quota_pending_refresh=True)
        self.assertTrue(cs.apply_quota(e, q, expected_account_id="id-b",
                                       now=self.now, direct_attribution=True))
        self.assertEqual(cs.effective_remaining(e, now=self.now), 80.0)
        self.assertFalse(e["quota_pending_refresh"])
        bad = {"account_id": "id-other", **good}
        with mock.patch.object(cs.urllib.request, "urlopen", fake_urlopen(bad)):
            with self.assertRaises(cs.IdentityError):
                cs.fetch_online_quota(raw)

    def test_safe_message_urlerror_readable_no_leak(self):
        secret_url = "https://chatgpt.com/secret?token=SECRET123"
        m_timeout = cs._safe_message("quota", urllib.error.URLError(socket.timeout(secret_url)))
        self.assertEqual(m_timeout, "quota 失败（网络超时）")
        m_ssl = cs._safe_message("quota", urllib.error.URLError(ssl.SSLEOFError(secret_url)))
        self.assertIn("TLS/SSL", m_ssl)
        self.assertIn("SSLEOFError", m_ssl)
        self.assertNotIn("errno=None", m_ssl)
        self.assertNotIn("SECRET123", m_ssl)
        m_reset = cs._safe_message("quota", urllib.error.URLError(ConnectionResetError(54, "reset")))
        self.assertEqual(m_reset, "quota 失败（网络异常 errno=54）")
        err_http = urllib.error.HTTPError(secret_url, 502, "Bad Gateway", {}, io.BytesIO(b""))
        try:
            m_http = cs._safe_message("quota", err_http)
        finally:
            err_http.close()
        self.assertEqual(m_http, "quota 失败（HTTP 502）")
        self.assertNotIn("SECRET123", m_http)

    def test_fetch_online_quota_retries_transient_only(self):
        raw = auth_bytes("B", "id-b")
        good = {"rate_limit": {"primary_window":
                {"used_percent": 15, "limit_window_seconds": 18000,
                 "reset_at": self.now + 3600}}}
        calls = {"n": 0}
        def flaky(req, timeout=15):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError(socket.timeout("timed out"))
            class Resp:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def read(self): return json.dumps(good).encode()
            return Resp()
        with mock.patch.object(cs.urllib.request, "urlopen", side_effect=flaky):
            q = cs.fetch_online_quota(raw, retries=1, retry_delay=0)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(q["five"]["remaining_percent"], 85.0)

        calls["n"] = 0
        def http_401(req, timeout=15):
            calls["n"] += 1
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
        with mock.patch.object(cs.urllib.request, "urlopen", side_effect=http_401):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                cs.fetch_online_quota(raw, retries=1, retry_delay=0)
            ctx.exception.close()
        self.assertEqual(calls["n"], 1)

    def test_watch_auto_clears_quota_last_error_only_on_clean_success(self):
        kc, st = self.kc_ab()
        cs.save_state(st)
        cs._atomic_write_json(cs._config_path(), {
            **cs.DEFAULTS,
            "online_quota": True,
            "cli_quota": False,
            "auto_switch_enabled": False,
        })
        cs.write_last_error("quota", urllib.error.URLError(socket.timeout("timed out")))
        self.assertIsNotNone(cs.read_last_error())

        def fake_partial(raw_n):
            _, acct = cs.auth_tokens(raw_n)
            if acct == "id-b":
                raise urllib.error.URLError(socket.timeout("still failing"))
            return {"five": {"remaining_percent": 90.0, "window_minutes": 300,
                             "resets_at": self.now + 3600},
                    "week": None, "observed_at": self.now,
                    "account_id": acct, "source": "online"}

        args = types.SimpleNamespace(force_online=True)
        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_partial), \
             mock.patch.object(cs, "latest_session_quota", return_value=None):
            cs.cmd_watch(kc, st, args)
        self.assertIsNotNone(cs.read_last_error())

        def fake_all_ok(raw_n):
            _, acct = cs.auth_tokens(raw_n)
            return {"five": {"remaining_percent": 90.0, "window_minutes": 300,
                             "resets_at": self.now + 3600},
                    "week": None, "observed_at": self.now,
                    "account_id": acct, "source": "online"}

        with mock.patch.object(cs, "fetch_online_quota", side_effect=fake_all_ok), \
             mock.patch.object(cs, "latest_session_quota", return_value=None):
            cs.cmd_watch(kc, st, args)
        self.assertIsNone(cs.read_last_error())

    # ---------- 状态显示 ----------
    def test_list_status_unconfirmed_and_unknown(self):
        kc, st = self.kc_ab()
        st["current_confirmed"] = False
        st["accounts"]["b"] = entry(1, resets_in=-60, observed_ago=3600,
                                    now=self.now)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cs.cmd_list(kc, st, None)
            cs.cmd_status(kc, st, None)
        text = out.getvalue()
        self.assertIn("未知/待刷新", text)
        self.assertIn("未确认", text)
        self.assertNotIn("100.0%", text)

    # ---------- CLI 端到端（fake security，不碰真实 Keychain） ----------
    def _fake_security_env(self):
        bindir = Path(self._tmp.name) / "bin"
        bindir.mkdir(exist_ok=True)
        kc_dir = Path(self._tmp.name) / "fake-kc"
        kc_dir.mkdir(exist_ok=True)
        script = bindir / "security"
        script.write_text(
            "#!/usr/bin/env python3\n"
            "import os,re,sys,urllib.parse\n"
            "from pathlib import Path\n"
            "root=Path(os.environ['FAKE_KC_DIR']); root.mkdir(parents=True,exist_ok=True)\n"
            "def path(name): return root/urllib.parse.quote(name,safe='')\n"
            "args=sys.argv[1:]\n"
            "if args==['-i']:\n"
            "    cmd=sys.stdin.read()\n"
            "    m=re.match(r'add-generic-password -U -a \"([^\"]*)\" -s \"[^\"]*\" -w \"([^\"]*)\"',cmd)\n"
            "    if not m: sys.stderr.write('FAKE-SECRET'); sys.exit(1)\n"
            "    path(m.group(1)).write_text(m.group(2)); sys.exit(0)\n"
            "name=args[args.index('-a')+1]\n"
            "if args[0]=='find-generic-password':\n"
            "    p=path(name)\n"
            "    if not p.exists(): sys.stderr.write('FAKE-SECRET'); sys.exit(44)\n"
            "    print(p.read_text()); sys.exit(0)\n"
            "if args[0]=='delete-generic-password':\n"
            "    p=path(name)\n"
            "    if not p.exists(): sys.exit(44)\n"
            "    p.unlink(); sys.exit(0)\n"
            "sys.exit(1)\n")
        script.chmod(0o755)
        env = {**os.environ, "HOME": self._tmp.name,
               "CODEX_SWITCHER_HOME": str(self.home),
               "CODEX_HOME": str(self.codex_home),
               "CODEX_SWITCHER_KEYCHAIN_BACKEND": "cli",
               "FAKE_KC_DIR": str(kc_dir),
               "PATH": str(bindir) + os.pathsep + os.environ["PATH"]}
        return env

    def _cli(self, env, *args, check=True):
        r = subprocess.run(
            [sys.executable, str(Path(cs.__file__).parent / "codex_switcher.py"),
             *args], env=env, capture_output=True, text=True)
        if check:
            self.assertEqual(r.returncode, 0, f"{args}: {r.stdout} {r.stderr}")
        self.assertNotIn("FAKE-SECRET", r.stdout + r.stderr)
        return r

    def test_cli_manual_switch_watch_ignite(self):
        env = self._fake_security_env()
        # 登记两个账号（模拟凭证）
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        self._cli(env, "add", "a", "--plan", "plus")
        cs.AUTH.write_bytes(auth_bytes("B", "id-b"))
        self._cli(env, "add", "b")
        # 手动切号
        self._cli(env, "switch", "a")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("A", "id-a"))
        disk = self.disk_state()
        self.assertEqual(disk["current"], "a")
        self.assertTrue(disk["current_confirmed"])
        self.assert_no_pending()
        # 自动切号：a 新鲜低额样本（事件在 current_since 之后）+ b 已知额度
        now = time.time()
        disk["current_since"] = now - 600
        disk["accounts"]["a"].update(entry(3, now=now, account_id="id-a"))
        disk["accounts"]["b"].update(entry(80, now=now, account_id="id-b"))
        self.write_state(disk)
        sess = self.codex_home / "sessions" / "2026/12/23"
        sess.mkdir(parents=True)
        (sess / "rollout-x.jsonl").write_text(json.dumps(
            self._quota_line(now, used=97, acct="id-a")) + "\n")
        cs.CONFIG.write_text(json.dumps({"threshold_percent": 5}))
        self._cli(env, "watch")
        self.assertEqual(self.disk_state()["current"], "b")
        self.assertEqual(cs.AUTH.read_bytes(), auth_bytes("B", "id-b"))
        self.assert_no_pending()
        # 点火：命令列表形式，成功后额度待刷新不推算满额
        marker = Path(self._tmp.name) / "ignited.txt"
        code = ("import os,pathlib;"
                f"pathlib.Path({str(marker)!r}).write_text("
                "os.environ['CODEX_SWITCHER_ACCOUNT'])")
        cs.CONFIG.write_text(json.dumps(
            {"ignite_enabled": True,
             "ignite_command": [sys.executable, "-c", code]}))
        disk = self.disk_state()
        resets = time.time() - 60
        disk["accounts"]["b"].update(
            entry(1, resets_in=-60, observed_ago=3600, now=time.time(),
                  account_id="id-b", last_ignite_for=None))
        disk["accounts"]["b"]["resets_at"] = resets
        self.write_state(disk)
        self._cli(env, "ignite", "b", "--force")
        self.assertEqual(marker.read_text(), "b")
        e = self.disk_state()["accounts"]["b"]
        self.assertIsNone(e["remaining_percent"])
        self.assertTrue(e["quota_pending_refresh"])
        self.assertEqual(e["last_ignite_for"], resets)
        # pending 残留时 CLI 写入被拒且退出码非零、显示需人工恢复
        cs._write_pending("switch", "b", "a", True,
                          auth_bytes("B", "id-b"), auth_bytes("A", "id-a"))
        r = self._cli(env, "switch", "a", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("需人工恢复", r.stderr)
        self._cli(env, "recover", "b")
        self.assert_no_pending()

    def test_http_error_last_error_not_corrupt(self):
        err = urllib.error.HTTPError(
            "https://chatgpt.com/backend-api/codex/responses",
            400, "Bad Request", None, io.BytesIO(b""))
        try:
            self.assertTrue(cs.write_last_error("ignite", err))
        finally:
            err.close()
        data = cs.read_last_error()
        self.assertEqual(data["stage"], "ignite")
        self.assertEqual(data["code"], "http_400")
        self.assertIn("HTTP 400", data["message"])
        self.assertIn("slug", data["message"])
        self.assertNotEqual(data["code"], "last_error_corrupt")

    def test_read_last_error_normalizes_legacy_int_code(self):
        cs.LAST_ERROR.write_text(json.dumps({
            "stage": "ignite", "code": 400, "message": "legacy", "at": 1.0}))
        data = cs.read_last_error()
        self.assertEqual(data["code"], "http_400")
        self.assertEqual(data["stage"], "ignite")
        self.assertEqual(data["message"], "legacy")
        for bad_code in (True, False, [400], {"code": 400}):
            cs.LAST_ERROR.write_text(json.dumps({
                "stage": "ignite", "code": bad_code, "message": "bad", "at": 1.0}))
            self.assertEqual(cs.read_last_error()["code"], "last_error_corrupt")

    def test_ignite_request_rejects_model_with_spaces_before_network(self):
        with mock.patch.object(cs.urllib.request, "urlopen") as urlopen:
            with self.assertRaises(cs.ValidationError) as ctx:
                cs.ignite_request(auth_bytes("A", "id-a"), "GPT-6.3 Astra")
            urlopen.assert_not_called()
        self.assertIn("slug", str(ctx.exception))

    def test_cmd_ignite_fail_on_error_exits_nonzero_and_preserves_last_error(self):
        kc, st = self.kc_ab()
        st["accounts"]["b"] = {"resets_at": self.now - 60, "last_ignite_for": None,
                               "account_id": "id-b"}
        self.write_state(st)
        cs.CONFIG.write_text(json.dumps({
            "ignite_enabled": True, "ignite_model": "GPT-6.3 Astra"}))
        err_buf = io.StringIO()
        with mock.patch.object(cs.urllib.request, "urlopen") as urlopen, \
                contextlib.redirect_stderr(err_buf), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ex:
                cs.cmd_ignite(kc, st, types.SimpleNamespace(
                    name="b", force=True, fail_on_error=True))
            urlopen.assert_not_called()
        self.assertEqual(ex.exception.code, 2)
        last = cs.read_last_error()
        self.assertEqual(last["stage"], "ignite")
        self.assertEqual(last["code"], "validation_error")
        self.assertIn("slug", last["message"])
        self.assertIn("slug", err_buf.getvalue())

    def test_ignite_success_clears_previous_ignite_http_400_error(self):
        kc, st = self.kc_ab()
        resets = self.now - 60
        st["accounts"]["b"] = entry(1, resets_in=-60, observed_ago=3600,
                                    now=self.now, account_id="id-b",
                                    last_ignite_for=None)
        st["accounts"]["b"]["resets_at"] = resets
        cs.LAST_ERROR.write_text(json.dumps({
            "stage": "ignite", "code": "http_400",
            "message": "ignite 失败（HTTP 400）", "at": self.now - 10}))
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "gpt-6.3-astra"}
        with mock.patch.object(cs, "ignite_request", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(cs.do_ignite(kc, st, "b", cfg, force=True))
        self.assertIsNone(cs.read_last_error())

    def test_pick_best_tie_breaker_ascending_name(self):
        now = self.now
        st = {"accounts": {
            "001": entry(2, now=now, plan="plus"),
            "004": entry(100, now=now, plan="plus", weekly_remaining_percent=53,
                         weekly_resets_at=now + 86400, weekly_observed_at=now,
                         weekly_window_minutes=10080),
            "002": entry(100, now=now, plan="plus", weekly_remaining_percent=53,
                         weekly_resets_at=now + 86400, weekly_observed_at=now,
                         weekly_window_minutes=10080),
            "003": entry(100, now=now, plan="plus", weekly_remaining_percent=53,
                         weekly_resets_at=now + 86400, weekly_observed_at=now,
                         weekly_window_minutes=10080),
        }}
        self.assertEqual(cs.pick_best(st, exclude="001", now=now), "002")

    def test_single_window_free_never_ignites(self):
        kc, st = self.kc_ab()
        st["accounts"]["free"] = {
            "remaining_percent": None,
            "resets_at": None,
            "five_observed_at": None,
            "weekly_remaining_percent": 100.0,
            "weekly_resets_at": self.now + 86400 * 30,
            "weekly_observed_at": self.now,
            "weekly_window_minutes": 43200,
            "quota_pending_refresh": False,
            "plan": "free",
            "account_id": "id-free",
        }
        self.write_state(st)
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_model": "gpt-6.3-astra"}
        self.assertFalse(cs.ignite_due(st["accounts"]["free"], now=self.now, cfg=cfg))
        with mock.patch.object(cs, "ignite_request") as req, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(cs.do_ignite(kc, st, "free", cfg, force=True))
            req.assert_not_called()
        cs.CONFIG.write_text(json.dumps({"ignite_enabled": True, "ignite_model": "gpt-6.3-astra"}))
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ex:
                cs.cmd_ignite(kc, st, types.SimpleNamespace(
                    name="free", force=True, fail_on_error=True))
        self.assertEqual(ex.exception.code, 2)
        self.assertIn("单窗口", err_buf.getvalue())

    def test_pick_best_strategies_and_skip_auth_invalid(self):
        now = self.now
        st = {"accounts": {
            "cur": entry(1, now=now, plan="plus"),
            "a": entry(90, now=now, plan="plus", resets_in=14400,
                       weekly_remaining_percent=40, weekly_resets_at=now + 86400,
                       weekly_observed_at=now, weekly_window_minutes=10080),
            "b": entry(60, now=now, plan="plus", resets_in=3600,
                       weekly_remaining_percent=85, weekly_resets_at=now + 86400,
                       weekly_observed_at=now, weekly_window_minutes=10080),
            "bad": entry(100, now=now, plan="plus", resets_in=600,
                         weekly_remaining_percent=100, weekly_resets_at=now + 86400,
                         weekly_observed_at=now, weekly_window_minutes=10080,
                         auth_invalid_at=now - 10, auth_invalid_reason="HTTP 401"),
        }}
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now, strategy="balanced"), "a")
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now, strategy="weekly_first"), "b")
        self.assertEqual(cs.pick_best(st, exclude="cur", now=now, strategy="soonest_reset"), "b")

    def test_fetch_cli_quota_skips_non_jwt_and_parses_jsonrpc(self):
        with mock.patch.object(cs.subprocess, "Popen") as popen:
            self.assertIsNone(cs.fetch_cli_quota("id-a", raw=auth_bytes("not-a-jwt", "id-a")))
            popen.assert_not_called()

        jwt_tok = "hdr.pld.sig"
        class FakeProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = io.StringIO("\n".join([
                    json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 22, "windowDurationMins": 300, "resetsAt": 1900000000},
                        "secondary": {"usedPercent": 47, "windowDurationMins": 10080, "resetsAt": 1900500000},
                    }}}),
                ]) + "\n")
            def poll(self):
                return 0
            def terminate(self):
                pass
            def kill(self):
                pass
            def wait(self, timeout=None):
                return 0

        with mock.patch.object(cs, "_find_codex_bin", return_value="/opt/homebrew/bin/codex"), \
                mock.patch.object(cs.subprocess, "Popen", return_value=FakeProc()):
            q = cs.fetch_cli_quota("id-a", raw=auth_bytes(jwt_tok, "id-a"))
        self.assertIsNotNone(q)
        self.assertEqual(q["source"], "codex-cli")
        self.assertEqual(q["plan_type"], "plus")
        self.assertAlmostEqual(q["five"]["remaining_percent"], 78.0)
        self.assertAlmostEqual(q["week"]["remaining_percent"], 53.0)

    def test_ignite_stagger_offsets_and_schedule(self):
        # 2026-12-27 12:00 local time (outside quiet hours)
        noon = cs.datetime(2026, 12, 27, 12, 0, 0).timestamp()
        st = {"accounts": {
            "001": entry(0, resets_in=-60, now=noon, account_id="id-1", last_ignite_for=None),
            "002": entry(0, resets_in=-60, now=noon, account_id="id-2", last_ignite_for=None),
        }}
        st["accounts"]["001"]["resets_at"] = noon - 60
        st["accounts"]["002"]["resets_at"] = noon - 60
        cfg = {**cs.DEFAULTS, "ignite_enabled": True, "ignite_stagger_minutes": 60,
               "quiet_start_hour": 23, "quiet_end_hour": 7}
        offsets = cs._multi_window_offsets(st, cfg, now=noon)
        self.assertEqual(offsets["001"], 0)
        self.assertEqual(offsets["002"], 3600)
        self.assertTrue(cs.ignite_due(st["accounts"]["001"], now=noon, cfg=cfg, offset_seconds=offsets["001"]))
        self.assertFalse(cs.ignite_due(st["accounts"]["002"], now=noon, cfg=cfg, offset_seconds=offsets["002"]))
        sched = cs._build_ignite_schedule(st, cfg, now=noon)
        self.assertEqual([s["account"] for s in sched], ["001", "002"])
        self.assertEqual(sched[1]["offset_minutes"], 60)

    def test_ignite_request_sse_ignores_null_error_and_detects_real_failure(self):
        class FakeResp:
            def __init__(self, lines):
                self._lines = lines
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def __iter__(self):
                return iter(self._lines)

        ok_stream = [
            b'event: response.created\n',
            b'data: {"type":"response.created","response":{"id":"r1","status":"in_progress","error":null}}\n',
            b'\n',
            b'data: {"type":"response.in_progress","response":{"id":"r1","status":"in_progress","error":null}}\n',
            b'data: {"type":"response.output_text.delta","delta":"OK"}\n',
            b'data: {"type":"response.completed","response":{"id":"r1","status":"completed","error":null}}\n',
        ]
        with mock.patch.object(cs.urllib.request, "urlopen", return_value=FakeResp(ok_stream)):
            self.assertTrue(cs.ignite_request(auth_bytes("A", "id-a"), "gpt-6.3-astra"))

        fail_stream = [
            b'data: {"type":"response.created","response":{"id":"r1","status":"in_progress","error":null}}\n',
            b'data: {"type":"response.failed","response":{"id":"r1","status":"failed","error":{"message":"boom"}}}\n',
        ]
        with mock.patch.object(cs.urllib.request, "urlopen", return_value=FakeResp(fail_stream)):
            with self.assertRaises(cs.SwitcherError) as ctx:
                cs.ignite_request(auth_bytes("A", "id-a"), "gpt-6.3-astra")
            self.assertEqual(ctx.exception.code, "ignite_failed_event")

        err_stream = [
            b'data: {"type":"error","error":{"message":"bad model"}}\n',
        ]
        with mock.patch.object(cs.urllib.request, "urlopen", return_value=FakeResp(err_stream)):
            with self.assertRaises(cs.SwitcherError) as ctx2:
                cs.ignite_request(auth_bytes("A", "id-a"), "gpt-6.3-astra")
            self.assertEqual(ctx2.exception.code, "ignite_failed_event")

    def test_parse_cli_rate_limits_by_limit_id_codex(self):
        payload = {
            "rateLimitsByLimitId": {
                "other": {"limitId": "other", "primary": {"usedPercent": 99, "windowDurationMins": 300, "resetsAt": 1900000000}},
                "codex": {
                    "limitId": "codex",
                    "planType": "plus",
                    "primary": {"usedPercent": 38, "windowDurationMins": 300, "resetsAt": 1900000000},
                    "secondary": {"usedPercent": 6, "windowDurationMins": 10080, "resetsAt": 1900500000},
                },
            }
        }
        q = cs._parse_cli_rate_limits(payload, "id-codex", now=1800000000)
        self.assertIsNotNone(q)
        self.assertAlmostEqual(q["five"]["remaining_percent"], 62.0)
        self.assertAlmostEqual(q["week"]["remaining_percent"], 94.0)
        self.assertIsNone(cs._parse_cli_rate_limits({"rateLimits": {"limitId": "other", "primary": {"usedPercent": 10}}}, "id-x"))

    def test_ui_state_exposes_ignite_capped_after_cooldown_expires(self):
        now = self.now
        resets = now - 7200
        st = {
            "current": "001", "current_confirmed": True,
            "accounts": {
                "001": {
                    **entry(4, resets_in=-7200, now=now, plan="plus", account_id="id-1"),
                    "resets_at": resets,
                    "ignite_attempt_for": resets,
                    "ignite_failures": 3,
                    "ignite_next_retry_at": now - 600,  # cooldown expired!
                },
            },
        }
        self.write_state(st)
        cs.CONFIG.write_text(json.dumps({"ignite_enabled": True, "ignite_max_failures": 3, "ignite_model": "gpt-6.3-astra"}))
        with mock.patch.object(cs, "_launchd_status", return_value={"installed": False, "loaded": False}):
            ui = cs._build_ui_state(now=now)
        self.assertEqual(ui["pool_summary"]["ignite_capped_count"], 1)
        acct = ui["accounts"][0]
        self.assertFalse(acct["ignite_in_backoff"])
        self.assertTrue(acct["ignite_capped"])
        self.assertIn("失败上限", ui["ignite_schedule"][0]["status_text"])

    def test_lock_busy_does_not_overwrite_last_error_and_watch_clears_it(self):
        kc, st = self.kc_ab()
        cs.LAST_ERROR.unlink(missing_ok=True)
        err_buf = io.StringIO()
        with mock.patch.object(cs, "Keychain", return_value=kc), \
                mock.patch.object(cs, "cmd_watch", side_effect=cs.LockBusyError("busy")), \
                contextlib.redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ex:
                cs.main(["watch"])
        self.assertEqual(ex.exception.code, 2)
        self.assertIsNone(cs.read_last_error())
        # Legacy stale lock_busy cleared after successful watch
        cs.write_last_error("watch", cs.LockBusyError("stale"))
        cs.AUTH.write_bytes(auth_bytes("A", "id-a"))
        st["current"] = "a"
        st["current_confirmed"] = True
        st["current_since"] = self.now - 600
        st["accounts"]["a"] = entry(80, now=self.now, account_id="id-a")
        self.write_state(st)
        cs.CONFIG.write_text(json.dumps({"cli_quota": False, "online_quota": False, "ignite_enabled": False}))
        with contextlib.redirect_stdout(io.StringIO()):
            cs.cmd_watch(kc, st, types.SimpleNamespace())
        self.assertIsNone(cs.read_last_error())

    def test_ui_state_post_ignite_pending_label(self):
        now = self.now
        resets = now - 3600
        st = {
            "current": "001", "current_confirmed": True,
            "accounts": {
                "001": {
                    **entry(None, resets_in=-3600, now=now, plan="plus", account_id="id-1"),
                    "resets_at": resets,
                    "last_ignite_for": resets,
                    "quota_pending_refresh": True,
                },
            },
        }
        self.write_state(st)
        with mock.patch.object(cs, "_launchd_status", return_value={"installed": False, "loaded": False}):
            ui = cs._build_ui_state(now=now)
        acct = ui["accounts"][0]
        self.assertEqual(acct["primary_reset_text"], "已点火，待刷新新窗口")
        self.assertEqual(acct["five_reset_text"], "已点火，待刷新新窗口")

if __name__ == "__main__":
    unittest.main(verbosity=2)
