#!/usr/bin/env python3
# <xbar.title>Codex Switcher</xbar.title>
# <xbar.version>v1.2</xbar.version>
# <xbar.author>aiweko</xbar.author>
# <xbar.desc>Codex 多账号额度面板：当前账号、5h/周额度、点击切换、点火开关</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
"""SwiftBar/xbar 菜单栏面板（每分钟刷新，文件名 .1m. 即刷新间隔）。

只读台账 state.json / pending.json / last_error.json 显示状态，面板
不读凭证；切换/点火/巡检点击动作调用 codex_switcher.py 命令，失败由
核心写 last_error.json 供面板显示最近失败。点火开关是面板唯一写操作：
与核心共用进程锁，config 类型错误/损坏或存在 pending 时拒绝覆盖，
失败写 last_error.json 让下一次刷新可见。

显示语义与核心一致：pending 存在显示“需人工恢复”且不给任何写动作；
台账当前号未确认（current_confirmed 非 true 或最近失败为身份未确认）
显示“未确认”，绝不把旧台账账号显示成已确认当前登录；额度缺样本/
已过重置/待刷新显示灰色“未知/待刷新”，不推算 100%；颜色红
<=threshold、橙 <=20、绿 >20、未知灰色。
"""
import fcntl, json, math, os, sys, tempfile, time
from datetime import datetime
from pathlib import Path

HOME_DIR = Path(os.environ.get("CODEX_SWITCHER_HOME",
                               Path.home() / ".codex-switcher"))
STATE = HOME_DIR / "state.json"
CONFIG = HOME_DIR / "config.json"
LOCK_FILE = HOME_DIR / ".lock"
PENDING = HOME_DIR / "pending.json"
LAST_ERROR = HOME_DIR / "last_error.json"
SCRIPT = os.environ.get("CODEX_SWITCHER_SCRIPT") or next(
    (str(p) for p in (Path(__file__).resolve().parent / "codex_switcher.py",
                      Path.home() / "codex-switcher" / "codex_switcher.py")
     if p.exists()), str(Path.home() / "codex-switcher" / "codex_switcher.py"))
PY = "/usr/bin/python3"

def _state_path(): return HOME_DIR / "state.json"
def _config_path(): return HOME_DIR / "config.json"
def _lock_path(): return HOME_DIR / ".lock"
def _pending_path(): return HOME_DIR / "pending.json"
def _last_error_path(): return HOME_DIR / "last_error.json"

def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

# 与核心等价的严格类型校验：bool 必须 bool、数值必须数值且范围合理、
# 字符串必须 str；字符串 "false" 等类型错误报错并停止写入、保留原文件。
def validate_config(data):
    if not isinstance(data, dict):
        return "config.json 内容不是 JSON 对象"
    for f in ("ignite_enabled", "online_quota", "restart_app", "auto_resume",
              "notify_on_events", "auto_switch_enabled", "allow_free_fallback"):
        if f in data and not isinstance(data[f], bool):
            return f"config.json 字段 {f} 类型错误：应为 bool，实际为 {type(data[f]).__name__}"
    for f in ("ignite_model", "resume_message", "codex_app_name"):
        if f in data and not isinstance(data[f], str):
            return f"config.json 字段 {f} 类型错误：应为 str"
    for f, lo, hi in (("threshold_percent", 0, 100),
                      ("quota_max_age_seconds", 1, 86400),
                      ("ignite_backoff_seconds", 0, 86400)):
        if f in data and (not _is_num(data[f]) or not (lo <= data[f] <= hi)):
            return f"config.json 字段 {f} 类型/范围错误：应为数值[{lo},{hi}]"
    for f, lo, hi in (("quiet_start_hour", 0, 23), ("quiet_end_hour", 0, 23),
                      ("ignite_max_failures", 1, 10),
                      ("pre_reset_notify_minutes", 0, 60)):
        if f in data and (not _is_int(data[f]) or not (lo <= data[f] <= hi)):
            return f"config.json 字段 {f} 类型/范围错误：应为整数[{lo},{hi}]"
    for f in ("ignite_command", "resume_command"):
        if f in data:
            v = data[f]
            if v not in ("", []) and (not isinstance(v, list) or not v or
                    any(not isinstance(x, str) or not x for x in v)):
                return f"config.json 字段 {f} 必须是程序+参数的字符串列表"
    return None

_ENTRY_NUM = ("remaining_percent", "weekly_remaining_percent", "resets_at",
              "weekly_resets_at", "last_ignite_for", "ignite_attempt_for",
              "ignite_next_retry_at", "updated_at", "quota_observed_at",
              "five_observed_at", "weekly_observed_at",
              "five_window_minutes", "weekly_window_minutes",
              "last_recovery_notified_for", "last_prereset_notified_for")
def validate_state(data):
    if not isinstance(data, dict):
        return "state.json 内容不是 JSON 对象"
    if "accounts" in data and not isinstance(data["accounts"], dict):
        return "state.json 字段 accounts 类型错误：应为对象"
    if "current" in data and data["current"] is not None and \
            not isinstance(data["current"], str):
        return "state.json 字段 current 类型错误：应为 str 或 null"
    if "manual_hold_low_account" in data and data["manual_hold_low_account"] is not None and \
            not isinstance(data["manual_hold_low_account"], str):
        return "state.json 字段 manual_hold_low_account 类型错误：应为 str 或 null"
    if "current_confirmed" in data and not isinstance(data["current_confirmed"], bool):
        return "state.json 字段 current_confirmed 类型错误：应为 bool"
    for f in ("current_since", "last_switch_at"):
        if f in data and data[f] is not None and not _is_num(data[f]):
            return f"state.json 字段 {f} 类型错误：应为数值或 null"
    for name, entry in (data.get("accounts") or {}).items():
        if not isinstance(entry, dict):
            return f"state.json 账号 {name} 类型错误：应为对象"
        for f in _ENTRY_NUM:
            if f in entry and entry[f] is not None and not _is_num(entry[f]):
                return f"state.json 账号 {name} 字段 {f} 类型错误：应为数值或 null"
            if f in ("remaining_percent", "weekly_remaining_percent") and \
                    _is_num(entry.get(f)) and not (0 <= entry[f] <= 100):
                return f"state.json 账号 {name} 字段 {f} 范围错误：应为[0,100]"
        if "ignite_failures" in entry and entry["ignite_failures"] is not None and \
                not _is_int(entry["ignite_failures"]):
            return f"state.json 账号 {name} 字段 ignite_failures 类型错误：应为整数"
        for f in ("quota_pending_refresh", "weekly_pending_refresh",
                  "auto_switch_enabled"):
            if f in entry and not isinstance(entry[f], bool):
                return f"state.json 账号 {name} 字段 {f} 类型错误：应为 bool"
        for f in ("plan", "account_id", "group", "note"):
            if f in entry and entry[f] is not None and not isinstance(entry[f], str):
                return f"state.json 账号 {name} 字段 {f} 类型错误：应为 str 或 null"
    return None

def load_json(p, default, validator=None):
    """返回 (数据, 错误)。不存在用 default；损坏/类型错误返回错误，绝不当空覆盖。"""
    if not p.exists():
        return default, None
    try:
        data = json.loads(p.read_text())
    except Exception as e:
        return default, f"{p.name} 已损坏：{type(e).__name__}"
    if not isinstance(data, dict):
        return default, f"{p.name} 内容不是 JSON 对象"
    if validator:
        err = validator(data)
        if err:
            return default, err
    return data, None

def read_last_error():
    data, err = load_json(_last_error_path(), None)
    if err:
        return {"stage": "last_error", "code": "last_error_corrupt",
                "message": err, "at": None}
    if not data:
        return None
    if not all(isinstance(data.get(k), str) for k in ("stage", "code", "message")):
        return {"stage": "last_error", "code": "last_error_corrupt",
                "message": "last_error.json 字段类型错误", "at": None}
    return data

def write_last_error(stage, code, message):
    try:
        HOME_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(HOME_DIR),
                                   prefix="last_error.json.", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(json.dumps({"stage": stage, "code": code,
                                     "message": message[:300], "at": time.time()},
                                    ensure_ascii=False, indent=1))
                fh.flush(); os.fsync(fh.fileno())
            os.replace(tmp, _last_error_path())
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return True
    except Exception:
        return False

def clean(s):
    return str(s).replace("|", "/").replace('"', "'").replace("\n", " ")

def _effective(entry, rem_f, reset_f, obs_f, pend_f, wm_f, default_wm,
               now, quota_max_age):
    """与核心一致：缺样本/待刷新/已过重置/窗口不明返回 None（未知）。"""
    if not isinstance(entry, dict) or entry.get(pend_f):
        return None
    r, obs = entry.get(rem_f), entry.get(obs_f)
    if obs is None:
        obs = entry.get("quota_observed_at")
    if not _is_num(r) or not (0 <= r <= 100) or not _is_num(obs) or obs <= 0:
        return None
    if obs > now + 60:
        return None
    resets = entry.get(reset_f)
    if resets is not None:
        if not _is_num(resets) or now >= resets or obs > resets:
            return None
        wm = entry.get(wm_f)
        wm = wm if _is_num(wm) and wm > 0 else default_wm
        if resets - obs > wm * 60 + 600:
            return None
    elif now - obs > quota_max_age:
        return None
    return float(r)

def effective(entry, now, quota_max_age=900):
    return _effective(entry, "remaining_percent", "resets_at",
                      "five_observed_at", "quota_pending_refresh",
                      "five_window_minutes", 300, now, quota_max_age)

def effective_weekly(entry, now, quota_max_age=900):
    return _effective(entry, "weekly_remaining_percent", "weekly_resets_at",
                      "weekly_observed_at", "weekly_pending_refresh",
                      "weekly_window_minutes", 10080, now, quota_max_age)

def fmt_pct(v):
    return "未知/待刷新" if v is None else f"{v:.0f}%"

def fmt_reset(ts, now):
    """重置时间未到绝不显示已重置：不足 1 分钟显示 <1m后；
    已到重置时间只显示待刷新，不推算满额。"""
    if not _is_num(ts):
        return "重置 --"
    when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
    if ts <= now:
        return f"已到重置时间（{when}，待刷新）"
    secs = int(ts - now)
    if secs < 60:
        left = "<1m"
    elif secs < 3600:
        left = f"{secs // 60}m"
    else:
        left = f"{secs // 3600}h{(secs % 3600) // 60:02d}m"
    return f"重置 {when}（{left}后）"

def color(pct, threshold=5):
    """红 <=threshold、橙 <=20、绿 >20、未知灰色。"""
    if pct is None:
        return "gray"
    if pct <= threshold:
        return "red"
    if pct <= 20:
        return "orange"
    return "green"

def action(*args):
    params = " ".join(f'param{i+1}="{clean(a)}"' for i, a in enumerate(args))
    return f'bash="{PY}" {params} terminal=false refresh=true'

def toggle_ignite():
    """一键开启/关闭点火。与核心共用进程锁；pending 存在或 config
    损坏/类型错误时拒绝覆盖。失败写 last_error 供面板显示。"""
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    if _pending_path().exists():
        msg = "需人工恢复：存在未完成记录，点火开关已停止写入"
        write_last_error("panel_toggle", "manual_recovery", msg)
        print(msg, file=sys.stderr)
        return False
    fd = os.open(_lock_path(), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            msg = "另一个进程正在写操作，本次点火开关放弃"
            write_last_error("panel_toggle", "lock_busy", msg)
            print(msg, file=sys.stderr)
            return False
        cfg, err = load_json(_config_path(), {}, validate_config)
        if err:
            msg = f"{err}，拒绝覆盖，请人工修复"
            write_last_error("panel_toggle", "validation_error", msg)
            print(msg, file=sys.stderr)
            return False
        if _pending_path().exists():  # 锁内复查
            msg = "需人工恢复：存在未完成记录，点火开关已停止写入"
            write_last_error("panel_toggle", "manual_recovery", msg)
            print(msg, file=sys.stderr)
            return False
        cfg["ignite_enabled"] = not cfg.get("ignite_enabled", False)
        try:
            tmp_fd, tmp = tempfile.mkstemp(dir=str(HOME_DIR),
                                           prefix="config.json.", suffix=".tmp")
            try:
                os.fchmod(tmp_fd, 0o600)
                with os.fdopen(tmp_fd, "w") as fh:
                    fh.write(json.dumps(cfg, ensure_ascii=False, indent=1))
                    fh.flush(); os.fsync(fh.fileno())
                os.replace(tmp, _config_path())
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        except Exception as e:
            msg = f"点火开关写入失败（{type(e).__name__}）"
            write_last_error("panel_toggle", "panel_toggle_write", msg)
            print(msg, file=sys.stderr)
            return False
        err_rec = read_last_error()
        if err_rec and err_rec.get("stage") == "panel_toggle":
            try: _last_error_path().unlink(missing_ok=True)
            except Exception: pass
        return True
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

def _last_error_lines(err):
    if not err:
        return []
    when = ""
    if _is_num(err.get("at")):
        when = datetime.fromtimestamp(err["at"]).strftime(" %m-%d %H:%M")
    return [f"最近失败：[{clean(err['stage'])}/{clean(err['code'])}] "
            f"{clean(err['message'])}{when} | color=red"]

def render(now=None):
    try:
        return _render(now)
    except Exception as e:  # render 错误可见，不静默空白
        return "\n".join([
            "Codex ⚠ | color=red", "---",
            f"面板渲染失败（{type(e).__name__}），请人工检查台账/配置 | color=red",
            "刷新 | refresh=true"])

def _render(now=None):
    now = now or time.time()
    st, st_err = load_json(_state_path(), {"accounts": {}, "current": None},
                           validate_state)
    cfg, cfg_err = load_json(_config_path(), {}, validate_config)
    last_err = read_last_error()
    pending = _pending_path().exists()
    accounts = st.get("accounts", {}) or {}
    cur = st.get("current")
    threshold = cfg.get("threshold_percent", 5)
    quota_max_age = cfg.get("quota_max_age_seconds", 900)
    lines = []
    if st_err or cfg_err:
        lines += ["Codex ⚠ | color=red", "---"]
        for err in (st_err, cfg_err):
            if err:
                lines.append(f"{clean(err)}，已停止写入，请人工修复 | color=red")
        lines += _last_error_lines(last_err)
        lines.append("刷新 | refresh=true")
        return "\n".join(lines)
    unconfirmed = bool(cur) and (
        st.get("current_confirmed") is not True or
        (last_err and last_err.get("code") in ("identity_unconfirmed",
                                               "manual_recovery")))
    if pending:
        lines.append("Codex ⚠ 需人工恢复 | color=red")
        lines.append("---")
        lines.append(f"需人工恢复：存在未完成记录，台账记录 "
                     f"{clean(cur) if cur else '(无)'} 未确认，"
                     f"后续写入已停止 | color=red")
        lines.append("核对 Codex 当前登录后运行 codex_switcher.py "
                     "recover <当前账号名> | color=gray")
        lines += _last_error_lines(last_err)
        if accounts:
            lines.append("---")
            lines.append("全部账号（恢复前不可切换）")
            for name, e in accounts.items():
                pct = effective(e, now, quota_max_age)
                wk = effective_weekly(e, now, quota_max_age)
                mark = "?" if name == cur else "○"
                lines.append(f"{mark} {clean(name)}  5h {fmt_pct(pct)} · "
                             f"周 {fmt_pct(wk)} · {fmt_reset(e.get('resets_at'), now)}"
                             f" | color={color(pct, threshold)}")
        lines.append("---")
        lines.append("刷新 | refresh=true")
        return "\n".join(lines)
    if not accounts:
        lines += ["Codex --", "---",
                  "未登记账号，先跑 codex_switcher.py add <名字> | color=gray"]
        lines += _last_error_lines(last_err)
    else:
        cur_entry = accounts.get(cur, {}) if cur else {}
        cur_pct = effective(cur_entry, now, quota_max_age) if cur and not unconfirmed else None
        if unconfirmed:
            lines.append(f"⚠未确认（台账：{clean(cur)}）未知/待刷新 | color=gray")
        elif cur:
            lines.append(f"⚡{clean(cur)} {fmt_pct(cur_pct)}"
                         f" | color={color(cur_pct, threshold)}")
        else:
            lines.append("⚡未选 未知/待刷新 | color=gray")
        lines.append("---")
        if unconfirmed:
            lines.append(f"当前账号：未确认（台账记录 {clean(cur)}，"
                         f"待 watch/switch/add 核实） | color=orange")
        else:
            lines.append(f"当前账号：{clean(cur) if cur else '(未登记/未确认)'}")
        lines.append(f"5h 剩余 {fmt_pct(cur_pct)} · "
                     f"{fmt_reset(cur_entry.get('resets_at'), now)}"
                     f" | color={color(cur_pct, threshold)}")
        week = effective_weekly(cur_entry, now, quota_max_age) if not unconfirmed else None
        lines.append(f"周剩余 {fmt_pct(week)} · "
                     f"{fmt_reset(cur_entry.get('weekly_resets_at'), now)}"
                     f" | color={color(week, threshold)}")
        ignite_on = cfg.get("ignite_enabled", False) is True
        lines.append(f"点火：{'开' if ignite_on else '关'}（点击切换） | "
                     + action(str(Path(__file__).resolve()), "--toggle-ignite"))
        lines.append(f"自动切换阈值：≤{threshold}% | color=gray")
        lines += _last_error_lines(last_err)
        lines.append("---")
        lines.append("全部账号（点名字切换）")
        for name, e in accounts.items():
            pct = effective(e, now, quota_max_age)
            wk = effective_weekly(e, now, quota_max_age)
            mark = "●" if name == cur and not unconfirmed else \
                   "?" if name == cur else "○"
            plan = f"[{clean(e['plan'])}] " if e.get("plan") else ""
            title = (f"{mark} {plan}{clean(name)}  5h {fmt_pct(pct)} · "
                     f"周 {fmt_pct(wk)} · {fmt_reset(e.get('resets_at'), now)}")
            if name == cur and not unconfirmed:
                lines.append(f"{title} | color={color(pct, threshold)}")
            else:
                lines.append(f"{title} | color={color(pct, threshold)} "
                             + action(SCRIPT, "switch", name))
            if ignite_on:  # 关闭时不给手动点火入口，与核心统一
                lines.append(f"--立即点火 {clean(name)} | "
                             + action(SCRIPT, "ignite", name, "--force"))
    lines.append("---")
    lines.append("立即巡检一轮 | " + action(SCRIPT, "watch"))
    lines.append("刷新 | refresh=true")
    return "\n".join(lines)

if __name__ == "__main__":
    if "--toggle-ignite" in sys.argv:
        sys.exit(0 if toggle_ignite() else 1)
    print(render())
