#!/usr/bin/env python3
"""面板 mock 自测：临时台账跑插件输出，不碰真实账号/Keychain/网络。"""
import importlib.util, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp())
os.environ["CODEX_SWITCHER_HOME"] = str(TMP)
os.environ["CODEX_SWITCHER_SCRIPT"] = "/tmp/fake/codex_switcher.py"
os.environ["CODEX_SWITCHER_DISABLE_NOTIFY"] = "1"
PLUGIN = Path(__file__).parent / "codex-switcher.1m.py"
spec = importlib.util.spec_from_file_location("panel", PLUGIN)
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)

NOW = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))

def write_state(confirmed=True):
    (TMP / "state.json").write_text(json.dumps({
        "current": "主力号", "current_confirmed": confirmed,
        "current_since": NOW - 600,
        "accounts": {
            "主力号": {"remaining_percent": 72.4, "weekly_remaining_percent": 40.0,
                       "resets_at": NOW + 2 * 3600 + 30 * 60,
                       "weekly_resets_at": NOW + 86400,
                       "five_observed_at": NOW, "weekly_observed_at": NOW,
                       "five_window_minutes": 300, "weekly_window_minutes": 10080,
                       "last_ignite_for": None, "updated_at": NOW},
            "备用号": {"remaining_percent": 3.0, "weekly_remaining_percent": 88.0,
                       "resets_at": NOW - 60,  # 已过重置无新样本 -> 未知/待刷新
                       "weekly_resets_at": NOW + 86400,
                       "five_observed_at": NOW - 3600,
                       "weekly_observed_at": NOW,
                       "five_window_minutes": 300, "weekly_window_minutes": 10080,
                       "last_ignite_for": None, "updated_at": NOW},
            "新号": {"remaining_percent": None, "weekly_remaining_percent": None,
                     "resets_at": None, "last_ignite_for": None,
                     "updated_at": None}}}))
    (TMP / "config.json").write_text(json.dumps(
        {"threshold_percent": 5, "ignite_enabled": False}))

class T(unittest.TestCase):
    def setUp(self):
        panel.HOME_DIR = TMP
        for name in ("pending.json", "last_error.json"):
            (TMP / name).unlink(missing_ok=True)
        write_state()

    def test_render(self):
        out = panel.render(now=NOW)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("⚡主力号 72%"), lines[0])
        self.assertIn("color=green", lines[0])
        self.assertIn("当前账号：主力号", out)
        self.assertIn("5h 剩余 72%", out)
        self.assertIn("周剩余 40%", out)
        self.assertIn("2h30m后", out)
        self.assertIn("点火：关（点击切换）", out)
        self.assertIn("--toggle-ignite", out)
        # 备用号已过重置 -> 未知/待刷新灰色，不推算 100%，且带切换动作
        self.assertIn("○ 备用号  5h 未知/待刷新", out)
        self.assertNotIn("100%", out)
        backup_line = next(l for l in lines if "备用号" in l)
        self.assertIn("color=gray", backup_line)
        self.assertIn('param2="switch" param3="备用号"', out)
        self.assertIn('param1="/tmp/fake/codex_switcher.py"', out)
        cur_line = next(l for l in lines if l.startswith("●"))
        self.assertNotIn("switch", cur_line)
        self.assertIn("○ 新号  5h 未知/待刷新", out)
        self.assertNotIn("--立即点火", out)  # 点火关闭无手动入口
        self.assertIn('param2="watch"', out)
        self.assertIn("刷新 | refresh=true", out)

    def test_low_quota_red_and_threshold_color(self):
        st = json.loads((TMP / "state.json").read_text())
        st["accounts"]["主力号"]["remaining_percent"] = 3.0
        (TMP / "state.json").write_text(json.dumps(st))
        out = panel.render(now=NOW)
        self.assertTrue(out.splitlines()[0].startswith("⚡主力号 3%"))
        self.assertIn("color=red", out.splitlines()[0])
        # 颜色与阈值一致：红<=threshold，橙<=20，未知灰
        self.assertEqual(panel.color(5, threshold=5), "red")
        self.assertEqual(panel.color(6, threshold=5), "orange")
        self.assertEqual(panel.color(20, threshold=5), "orange")
        self.assertEqual(panel.color(21, threshold=5), "green")
        self.assertEqual(panel.color(15, threshold=15), "red")
        self.assertEqual(panel.color(None, threshold=5), "gray")
        # 配置阈值 15 时 15% 显示红色
        st["accounts"]["主力号"]["remaining_percent"] = 15.0
        (TMP / "state.json").write_text(json.dumps(st))
        (TMP / "config.json").write_text(json.dumps(
            {"threshold_percent": 15, "ignite_enabled": False}))
        out = panel.render(now=NOW)
        self.assertIn("color=red", out.splitlines()[0])
        self.assertIn("自动切换阈值：≤15%", out)

    def test_unconfirmed_old_ledger_not_shown_as_current(self):
        write_state(confirmed=False)
        out = panel.render(now=NOW)
        self.assertIn("未确认", out)
        self.assertNotIn("当前账号：主力号\n", out)
        self.assertNotIn("●", out)
        self.assertIn("? 主力号", out)
        self.assertIn("未知/待刷新", out.splitlines()[0])
        # 未确认时台账号也可点击切换以核实/回存
        self.assertIn('param2="switch" param3="主力号"', out)
        # 旧台账缺 current_confirmed 字段同样未确认
        st = json.loads((TMP / "state.json").read_text())
        del st["current_confirmed"]
        (TMP / "state.json").write_text(json.dumps(st))
        self.assertIn("未确认", panel.render(now=NOW))

    def test_pending_manual_recovery_no_write_actions(self):
        (TMP / "pending.json").write_text(json.dumps(
            {"version": 1, "phase": "switch", "from": "主力号", "to": "备用号",
             "had_auth": True, "started_at": NOW}))
        out = panel.render(now=NOW)
        self.assertIn("需人工恢复", out)
        self.assertIn("未确认", out)
        self.assertNotIn("●", out)
        self.assertNotIn('param2="switch"', out)   # 停止后续写入
        self.assertNotIn('param2="watch"', out)
        self.assertNotIn("--toggle-ignite", out)
        self.assertNotIn("--立即点火", out)
        self.assertIn("recover", out)
        self.assertIn("刷新 | refresh=true", out)
        # toggle 在 pending 时拒绝且失败可见（last_error）
        self.assertFalse(panel.toggle_ignite())
        err = json.loads((TMP / "last_error.json").read_text())
        self.assertEqual(err["code"], "manual_recovery")
        self.assertIn("最近失败", panel.render(now=NOW))

    def test_last_error_visible(self):
        (TMP / "last_error.json").write_text(json.dumps(
            {"stage": "switch", "code": "kc_get_1",
             "message": "Keychain get 失败（错误码 kc_get_1）", "at": NOW}))
        out = panel.render(now=NOW)
        self.assertIn("最近失败：[switch/kc_get_1]", out)
        self.assertIn("color=red", out)
        # 身份未确认的最近失败让面板显示未确认，即使台账 flag 为 true
        (TMP / "last_error.json").write_text(json.dumps(
            {"stage": "watch", "code": "identity_unconfirmed",
             "message": "当前登录与台账当前号不一致", "at": NOW}))
        out = panel.render(now=NOW)
        self.assertIn("未确认", out)
        self.assertNotIn("●", out)

    def test_empty_ledger(self):
        (TMP / "state.json").write_text('{"accounts": {}, "current": null}')
        out = panel.render(now=NOW)
        self.assertIn("未登记账号", out)

    def test_toggle_ignite_subprocess(self):
        env = {**os.environ, "CODEX_SWITCHER_HOME": str(TMP)}
        subprocess.run([sys.executable, str(PLUGIN), "--toggle-ignite"],
                       env=env, check=True)
        cfg = json.loads((TMP / "config.json").read_text())
        self.assertTrue(cfg["ignite_enabled"])
        self.assertEqual(cfg["threshold_percent"], 5)
        out = subprocess.run([sys.executable, str(PLUGIN)], env=env,
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("点火：开（点击切换）", out)

    def test_reset_not_premature(self):
        self.assertIn("<1m后", panel.fmt_reset(NOW + 30, NOW))
        self.assertNotIn("已到重置", panel.fmt_reset(NOW + 30, NOW))
        self.assertIn("待刷新", panel.fmt_reset(NOW - 1, NOW))

    def test_config_corrupt_no_overwrite_toggle_failure_visible(self):
        (TMP / "config.json").write_text("{broken")
        out = panel.render(now=NOW)
        self.assertIn("已损坏", out)
        self.assertFalse(panel.toggle_ignite())
        self.assertEqual((TMP / "config.json").read_text(), "{broken")
        err = json.loads((TMP / "last_error.json").read_text())
        self.assertEqual(err["stage"], "panel_toggle")
        self.assertIn("最近失败", panel.render(now=NOW))

    def test_strict_types_string_false(self):
        (TMP / "config.json").write_text(json.dumps({"ignite_enabled": "false"}))
        out = panel.render(now=NOW)
        self.assertIn("类型错误", out)
        self.assertFalse(panel.toggle_ignite())
        self.assertEqual(json.loads((TMP / "config.json").read_text()),
                         {"ignite_enabled": "false"})  # 原文件保留
        write_state()
        st = json.loads((TMP / "state.json").read_text())
        st["current_confirmed"] = "false"
        (TMP / "state.json").write_text(json.dumps(st))
        out = panel.render(now=NOW)
        self.assertIn("类型错误", out)
        self.assertIn("已停止写入", out)
        st["current_confirmed"] = True
        st["accounts"]["主力号"]["remaining_percent"] = "72"
        (TMP / "state.json").write_text(json.dumps(st))
        self.assertIn("类型错误", panel.render(now=NOW))

    def test_render_error_visible(self):
        with mock.patch.object(panel, "_render", side_effect=RuntimeError("x")):
            out = panel.render(now=NOW)
        self.assertIn("面板渲染失败", out)
        self.assertIn("color=red", out)
        self.assertIn("刷新 | refresh=true", out)

    def test_ignite_menu_only_when_on(self):
        (TMP / "config.json").write_text(json.dumps(
            {"threshold_percent": 5, "ignite_enabled": True}))
        out = panel.render(now=NOW)
        self.assertIn("--立即点火 主力号", out)
        self.assertIn('param2="ignite" param3="备用号" param4="--force"', out)

    def test_expired_and_pending_refresh_unknown_gray(self):
        st = json.loads((TMP / "state.json").read_text())
        st["accounts"]["主力号"]["quota_pending_refresh"] = True
        st["accounts"]["主力号"]["remaining_percent"] = None
        (TMP / "state.json").write_text(json.dumps(st))
        out = panel.render(now=NOW)
        self.assertTrue(out.splitlines()[0].startswith("⚡主力号 未知/待刷新"))
        self.assertIn("color=gray", out.splitlines()[0])
        self.assertIsNone(panel.effective(
            {"remaining_percent": 80, "resets_at": NOW - 1,
             "five_observed_at": NOW - 3600, "five_window_minutes": 300}, NOW))

if __name__ == "__main__":
    unittest.main(verbosity=2)
