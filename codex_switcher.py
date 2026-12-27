#!/usr/bin/env python3
"""Codex 多账号自动切换 + 点火（本机 macOS，Python 标准库）。

凭证快照只存 macOS Keychain（经 security -i 的 stdin 写入，不进进程参数）。
台账 state.json 只存账号名、account_id、额度与时间，不含凭证。

切换事务：所有写入口先拿进程锁，锁内重读台账与登录文件；切换前写
不含凭证的 pending.json（只有账号名、阶段、时间与文件哈希）；登录文件
回读 + 身份核实 + 台账落盘 + pending 清理全部成功才报成功。台账提交
失败时只恢复本次捕获的原件（原本无 auth.json 时只清理本次写入）；
恢复失败、进程中断留下 pending、或登录文件被外部改写时，保留 pending、
停止后续写入并显示“需人工恢复”，用 recover 命令人工确认后才解除。

明文边界（明确）：Codex 自己的 ~/.codex/auth.json 本身就是明文文件，
本工具无法改变这一点。切换时会在同一目录用 O_EXCL 独占创建一个
0600 随机临时文件、写入后原子替换 auth.json，正常/异常路径都清理
临时文件；但进程被 kill -9 等硬中断时清理代码无法运行，0600 明文
临时文件（.auth.*.tmp）可能残留，pending 也会残留——人工恢复时须
一并检查并删除这类残留。除 auth.json 与这个短暂临时文件外，不产生
其他明文凭证文件；pending/last_error/state/config 均 0600 且无凭证。

额度语义：只有账号归属与事件时间都可验证的样本才更新对应账号；
缺样本、已过重置时间、点火后待刷新一律显示未知/待刷新，绝不推算
100%。自动选号不选五小时额度未知的账号。

合规风险：用多账号轮换/自动点火规避 5 小时限额，可能违反 OpenAI
服务条款（禁止规避用量限制），有账号被限制或封禁的风险。点火默认
关闭；开启即代表使用者自行承担该风险。
"""
import argparse, base64, copy, ctypes, fcntl, hashlib, json, math, os, plistlib, queue, re, shutil, socket, ssl, subprocess
import sys, tempfile, threading, time, urllib.error, urllib.request, uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVICE = "com.aiweko.codex-switcher"
CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
AUTH = CODEX_HOME / "auth.json"
HOME_DIR = Path(os.environ.get("CODEX_SWITCHER_HOME", Path.home() / ".codex-switcher"))
STATE = HOME_DIR / "state.json"
CONFIG = HOME_DIR / "config.json"
LOCK_FILE = HOME_DIR / ".lock"
PENDING = HOME_DIR / "pending.json"
LAST_ERROR = HOME_DIR / "last_error.json"
NOTIFY_EVENTS = HOME_DIR / "notify_events.jsonl"
DEFAULTS = {"threshold_percent": 5, "ignite_enabled": False, "ignite_model": "",
            "ignite_command": [], "online_quota": False, "cli_quota": True,
            "restart_app": False, "quiet_start_hour": 23, "quiet_end_hour": 7,
            "auto_resume": False, "resume_command": [], "resume_message": "继续",
            "quota_max_age_seconds": 900,
            "current_refresh_interval_seconds": 60,
            "online_quota_interval_seconds": 300,
            "ignite_max_failures": 3, "ignite_backoff_seconds": 900,
            "ignite_stagger_minutes": 0,
            "notify_on_events": True, "notify_on_switch": True,
            "notify_on_exhausted": True, "notify_on_recovery": True,
            "codex_app_name": "Codex",
            "pre_reset_notify_minutes": 0,
            "auto_switch_enabled": True, "allow_free_fallback": False,
            "rotation_strategy": "balanced"}
_LOCK_DEPTH = 0

def _auth_path(): return CODEX_HOME / "auth.json"
def _state_path(): return HOME_DIR / "state.json"
def _config_path(): return HOME_DIR / "config.json"
def _lock_path(): return HOME_DIR / ".lock"
def _pending_path(): return HOME_DIR / "pending.json"
def _last_error_path(): return HOME_DIR / "last_error.json"
def _notify_events_path(): return HOME_DIR / "notify_events.jsonl"

# ---------- 异常（消息与错误码均不含凭证 / 子进程 stderr 原文） ----------
class SwitcherError(RuntimeError):
    code = "switcher_error"
    def __init__(self, message, code=None):
        super().__init__(message)
        if code: self.code = code
class ValidationError(SwitcherError): code = "validation_error"
class IdentityError(SwitcherError): code = "identity_unconfirmed"
class ManualRecoveryError(SwitcherError): code = "manual_recovery"
class LockBusyError(SwitcherError): code = "lock_busy"
class CommandError(SwitcherError): code = "command_failed"
class KeychainError(SwitcherError):
    code = "keychain_error"
    def __init__(self, stage, code):
        self.stage = stage
        super().__init__(f"Keychain {stage} 失败（错误码 {code}），已停止，不继续写入", code)
class KeychainNotFoundError(KeychainError): pass
class KeychainAccessError(KeychainError): pass
class KeychainDecodeError(KeychainError): pass
class KeychainVerifyError(KeychainError): pass

def _safe_message(stage, e):
    if isinstance(e, SwitcherError):
        return str(e)
    if isinstance(e, urllib.error.HTTPError):
        if stage == "ignite" and e.code == 400:
            return ("ignite 失败（HTTP 400）：请检查 ignite_model 是否为有效 "
                    "API 模型 slug（如 gpt-6.3-astra，不能含空格）")
        return f"{stage} 失败（HTTP {e.code}）"
    if isinstance(e, urllib.error.URLError):
        reason = getattr(e, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return f"{stage} 失败（网络超时）"
        if isinstance(reason, ssl.SSLError):
            return f"{stage} 失败（TLS/SSL 握手异常：{type(reason).__name__}）"
        if isinstance(reason, OSError) and reason.errno is not None:
            return f"{stage} 失败（网络异常 errno={reason.errno}）"
        if isinstance(reason, Exception):
            return f"{stage} 失败（网络连接异常：{type(reason).__name__}）"
        return f"{stage} 失败（网络请求失败）"
    if isinstance(e, (TimeoutError, socket.timeout)):
        return f"{stage} 失败（网络超时）"
    if isinstance(e, OSError):
        return f"{stage} 失败（{type(e).__name__} errno={e.errno}）"
    return f"{stage} 失败（{type(e).__name__}）"

def _error_code(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"http_{e.code}"
    val = getattr(e, "code", None)
    if val is not None:
        return str(val)
    return type(e).__name__.lower()

# ---------- 严格类型校验（配置 / 台账共用规则，面板有等价实现） ----------
def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def _type_err(source, field, expect, value):
    raise ValidationError(
        f"{source} 字段 {field} 类型错误：应为 {expect}，实际为 "
        f"{type(value).__name__}；已停止写入，原文件保留，请人工修复")

def _check_bool(d, field, source):
    if field in d and not isinstance(d[field], bool):
        _type_err(source, field, "bool", d[field])
def _check_str(d, field, source):
    if field in d and not isinstance(d[field], str):
        _type_err(source, field, "str", d[field])
def _check_num(d, field, source, lo, hi, allow_none=False):
    if field not in d or (allow_none and d[field] is None):
        return
    v = d[field]
    if not _is_num(v) or not (lo <= v <= hi):
        _type_err(source, field, f"数值[{lo},{hi}]", v)
def _check_int(d, field, source, lo, hi):
    if field not in d:
        return
    v = d[field]
    if not _is_int(v) or not (lo <= v <= hi):
        _type_err(source, field, f"整数[{lo},{hi}]", v)
def _check_command(d, field, source):
    """命令必须是明确的程序+参数列表；非空字符串形式拒绝（防 shell 注入）。"""
    if field not in d:
        return
    v = d[field]
    if v == "" or v == []:
        return  # 旧配置空字符串 = 未配置，兼容
    if not isinstance(v, list) or not v or \
            any(not isinstance(x, str) or not x for x in v):
        raise ValidationError(
            f"{source} 字段 {field} 必须是程序+参数的字符串列表，"
            f'如 ["/usr/bin/python3", "/path/script.py"]；字符串/shell 形式已拒绝，'
            f"原文件保留，请改成列表形式")

ROTATION_STRATEGIES = ("balanced", "weekly_first", "soonest_reset")

def validate_config_data(data, source="config.json"):
    if not isinstance(data, dict):
        _type_err(source, "(根)", "JSON 对象", data)
    for f in ("ignite_enabled", "online_quota", "cli_quota", "restart_app", "auto_resume",
              "notify_on_events", "notify_on_switch", "notify_on_exhausted", "notify_on_recovery",
              "auto_switch_enabled", "allow_free_fallback"):
        _check_bool(data, f, source)
    for f in ("ignite_model", "resume_message", "codex_app_name"):
        _check_str(data, f, source)
    if "rotation_strategy" in data:
        rs = data["rotation_strategy"]
        if not isinstance(rs, str) or rs not in ROTATION_STRATEGIES:
            raise ValidationError(
                f"{source} 字段 rotation_strategy 必须是 {ROTATION_STRATEGIES} 之一，实际为 {rs!r}")
    _check_num(data, "threshold_percent", source, 0, 100)
    _check_num(data, "quota_max_age_seconds", source, 1, 86400)
    _check_num(data, "ignite_backoff_seconds", source, 0, 86400)
    _check_int(data, "quiet_start_hour", source, 0, 23)
    _check_int(data, "quiet_end_hour", source, 0, 23)
    _check_int(data, "ignite_max_failures", source, 1, 10)
    _check_int(data, "ignite_stagger_minutes", source, 0, 180)
    _check_int(data, "current_refresh_interval_seconds", source, 0, 600)
    _check_int(data, "online_quota_interval_seconds", source, 60, 3600)
    _check_int(data, "pre_reset_notify_minutes", source, 0, 60)
    _check_command(data, "ignite_command", source)
    _check_command(data, "resume_command", source)
    return data  # 未知字段保留，不报错

_ENTRY_NUM = {  # 字段: (下限, 上限)，均允许 None
    "remaining_percent": (0, 100), "weekly_remaining_percent": (0, 100),
    "resets_at": (0, 4102444800), "weekly_resets_at": (0, 4102444800),
    "last_ignite_for": (0, 4102444800), "ignite_attempt_for": (0, 4102444800),
    "ignite_next_retry_at": (0, 4102444800), "updated_at": (0, 4102444800),
    "quota_observed_at": (0, 4102444800), "five_observed_at": (0, 4102444800),
    "weekly_observed_at": (0, 4102444800),
    "five_window_minutes": (1, 100000), "weekly_window_minutes": (1, 100000),
    "last_recovery_notified_for": (0, 4102444800),
    "last_prereset_notified_for": (0, 4102444800),
    "auth_invalid_at": (0, 4102444800),
}
def validate_state_data(data, source="state.json"):
    if not isinstance(data, dict):
        _type_err(source, "(根)", "JSON 对象", data)
    if "accounts" in data and not isinstance(data["accounts"], dict):
        _type_err(source, "accounts", "对象", data["accounts"])
    if "current" in data and data["current"] is not None and \
            not isinstance(data["current"], str):
        _type_err(source, "current", "str 或 null", data["current"])
    if "manual_hold_low_account" in data and data["manual_hold_low_account"] is not None and \
            not isinstance(data["manual_hold_low_account"], str):
        _type_err(source, "manual_hold_low_account", "str 或 null", data["manual_hold_low_account"])
    _check_bool(data, "current_confirmed", source)
    for f in ("current_since", "last_switch_at", "last_online_quota_at"):
        _check_num(data, f, source, 0, 4102444800, allow_none=True)
    for name, entry in (data.get("accounts") or {}).items():
        if not isinstance(name, str) or not name:
            _type_err(source, "accounts 键", "非空 str", name)
        try:
            validate_name(name)
        except ValueError:
            _type_err(source, f"accounts.{name}", "合法账号名", name)
        if not isinstance(entry, dict):
            _type_err(source, f"accounts.{name}", "对象", entry)
        for f, (lo, hi) in _ENTRY_NUM.items():
            _check_num(entry, f, f"{source}:accounts.{name}", lo, hi, allow_none=True)
        if "ignite_failures" in entry and entry["ignite_failures"] is not None:
            v = entry["ignite_failures"]
            if not _is_int(v) or not (0 <= v <= 100):
                _type_err(source, f"accounts.{name}.ignite_failures", "整数[0,100]", v)
        for f in ("quota_pending_refresh", "weekly_pending_refresh",
                  "auto_switch_enabled", "pinned", "unignited_window"):
            _check_bool(entry, f, f"{source}:accounts.{name}")
        for f in ("plan", "account_id", "group", "note", "auth_invalid_reason", "quota_source"):
            if f in entry and entry[f] is not None and not isinstance(entry[f], str):
                _type_err(source, f"accounts.{name}.{f}", "str 或 null", entry[f])
        if isinstance(entry.get("group"), str) and len(entry["group"]) > 32:
            raise ValidationError(f"{source}:accounts.{name}.group 长度不能超过 32 字符")
        if isinstance(entry.get("note"), str) and len(entry["note"]) > 120:
            raise ValidationError(f"{source}:accounts.{name}.note 长度不能超过 120 字符")
    return data  # 缺字段用默认、未知字段保留

def validate_name(name):
    """账号名会进 security -i 的带引号命令和面板参数，禁掉能破引号的字符。"""
    if not isinstance(name, str) or not name or len(name) > 64 or \
            name.startswith("__") or any(c in name for c in '"\\|\n\r\t'):
        raise ValueError(f"账号名不合法: {name!r}（不能含引号/反斜杠/|/换行，不能以 __ 开头）")
    return name

# ---------- 原子写 / 严格读 ----------
def _fsync_dir(p):
    try:
        fd = os.open(str(p), os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    except OSError:
        pass

def _atomic_write_json(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=1))
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, p)
        _fsync_dir(p.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def load_json_strict(p, default, validator=None):
    """文件不存在返回 default；存在但损坏/非 dict/类型错误直接报错，绝不覆盖。"""
    if not p.exists():
        return copy.deepcopy(default)
    try:
        data = json.loads(p.read_text())
    except Exception as e:
        raise ValidationError(f"{p.name} 已损坏（{type(e).__name__}），拒绝覆盖，请人工修复或移走后重试")
    if not isinstance(data, dict):
        raise ValidationError(f"{p.name} 内容不是 JSON 对象，拒绝覆盖，请人工检查")
    if validator:
        validator(data, p.name)
    return data

def load_state():
    return load_json_strict(_state_path(),
                            {"accounts": {}, "current": None, "current_confirmed": False},
                            validate_state_data)
def save_state(st):
    validate_state_data(st)
    _atomic_write_json(_state_path(), st)
def config():
    raw = load_json_strict(_config_path(), {}, validate_config_data)
    merged = {**DEFAULTS, **raw}  # 缺字段用默认，未知字段保留
    return validate_config_data(merged)

def _reload_state(st):
    """锁内重读台账：磁盘有台账以磁盘为准（覆盖调用方旧内存副本）；
    磁盘无台账时校验并使用传入的初始台账。"""
    if _state_path().exists():
        data = load_state()
        st.clear(); st.update(data)
    else:
        validate_state_data(st)
        st.setdefault("accounts", {})
    return st

# ---------- last_error / pending（均不含凭证） ----------
def write_last_error(stage, e):
    try:
        _atomic_write_json(_last_error_path(), {
            "stage": str(stage), "code": _error_code(e),
            "message": _safe_message(stage, e)[:300], "at": time.time()})
        return True
    except Exception:
        return False

def read_last_error():
    try:
        data = load_json_strict(_last_error_path(), None)
    except Exception:
        return {"stage": "last_error", "code": "last_error_corrupt",
                "message": "last_error.json 已损坏", "at": None}
    if not data:
        return None
    raw_code = data.get("code")
    if isinstance(raw_code, int) and not isinstance(raw_code, bool):
        data = dict(data)
        data["code"] = f"http_{raw_code}" if 100 <= raw_code <= 599 else str(raw_code)
    if not all(isinstance(data.get(k), str) for k in ("stage", "code", "message")):
        return {"stage": "last_error", "code": "last_error_corrupt",
                "message": "last_error.json 字段类型错误", "at": None}
    return data

def clear_last_error(codes=None, stages=None):
    """成功后清掉同类失败记录；codes/stages 均为空时全清。"""
    try:
        cur = read_last_error()
        if cur is None:
            return
        if codes is not None or stages is not None:
            code_hit = codes is not None and cur.get("code") in codes
            stage_hit = stages is not None and cur.get("stage") in stages
            if not (code_hit or stage_hit):
                return
        _last_error_path().unlink(missing_ok=True)
    except Exception:
        pass

def _sha256(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None

def _write_pending(phase, from_name, to_name, had_auth, original_raw, target_raw):
    _atomic_write_json(_pending_path(), {
        "version": 1, "phase": phase, "from": from_name, "to": to_name,
        "had_auth": bool(had_auth), "started_at": time.time(),
        "original_sha256": _sha256(original_raw),
        "target_sha256": _sha256(target_raw)})

def read_pending():
    if not _pending_path().exists():
        return None
    try:
        data = load_json_strict(_pending_path(), None)
    except Exception:
        return {"phase": "corrupt"}
    return data if isinstance(data, dict) else {"phase": "corrupt"}

def _clear_pending():
    _pending_path().unlink(missing_ok=True)
    _fsync_dir(HOME_DIR)

def ensure_no_pending():
    p = read_pending()
    if p is not None:
        raise ManualRecoveryError(
            "需人工恢复：存在未完成的切换/登记记录（pending.json），"
            "已停止后续写入；请核对 Codex 当前登录后运行 "
            "codex_switcher.py recover <当前账号名>（或 recover --help）")

# ---------- 进程锁：写操作统一串行，拿不到锁直接失败不排队 ----------
@contextmanager
def process_lock():
    global _LOCK_DEPTH
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(_lock_path(), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise LockBusyError("另一个 codex-switcher 进程正在写操作，本次放弃（不排队）")
        _LOCK_DEPTH += 1
        try:
            yield
        finally:
            _LOCK_DEPTH -= 1
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

@contextmanager
def _locked_or_acquire():
    """内部事务：调用方已持锁（且已锁内重读）则直接用；否则自己拿锁。"""
    if _LOCK_DEPTH > 0:
        yield False
    else:
        with process_lock():
            yield True

# ---------- 身份 / 凭证模式 ----------
def parse_auth(raw, label="登录文件"):
    """确认文件凭证模式：JSON 对象、tokens.access_token 与
    tokens.account_id 非空字符串、auth_mode 若存在须为 chatgpt/file 类、
    无 API Key 模式痕迹。任一不明确抛 IdentityError，调用方拒绝写入。"""
    try:
        d = json.loads(raw)
    except Exception:
        raise IdentityError(f"{label} 不是有效 JSON，身份无法确认，拒绝写入")
    if not isinstance(d, dict):
        raise IdentityError(f"{label} 不是 JSON 对象，身份无法确认，拒绝写入")
    mode = d.get("auth_mode")
    if mode is not None and (not isinstance(mode, str) or
                             mode.strip().lower() not in ("chatgpt", "file")):
        raise IdentityError(f"{label} 的 auth_mode 不是 chatgpt/file 类，"
                            f"凭证模式不明确，拒绝写入")
    if d.get("OPENAI_API_KEY"):
        raise IdentityError(f"{label} 含 OPENAI_API_KEY，疑似 API Key 模式，"
                            f"身份无法确认，拒绝写入")
    t = d.get("tokens")
    if not isinstance(t, dict):
        raise IdentityError(f"{label} 缺 tokens，凭证模式不明确，拒绝写入")
    token, acct = t.get("access_token"), t.get("account_id")
    if not isinstance(token, str) or not token:
        raise IdentityError(f"{label} 缺 tokens.access_token，拒绝写入")
    if not isinstance(acct, str) or not acct:
        raise IdentityError(f"{label} 缺 tokens.account_id，身份无法确认，拒绝写入")
    for k in ("refresh_token", "id_token"):
        if k in t and t[k] is not None and not isinstance(t[k], str):
            raise IdentityError(f"{label} 的 tokens.{k} 类型不明确，拒绝写入")
    return {"account_id": acct, "access_token": token}

def account_identity(raw):
    """严格身份标识；凭证模式/身份任一不明确返回 None。"""
    if raw is None:
        return None
    try:
        return parse_auth(raw)["account_id"]
    except Exception:
        return None

def auth_tokens(raw):
    info = parse_auth(raw, "账号快照")
    return info["access_token"], info["account_id"]

# ---------- Keychain ----------
_ERR_SEC_DUPLICATE_ITEM = -25299
_ERR_SEC_ITEM_NOT_FOUND = -25300
_KCF_STRING_ENCODING_UTF8 = 0x08000100
_NATIVE_KC_BACKEND = None

class _NativeKeychainBackend:
    """macOS Security.framework 原生 SecItem* 后端（ctypes）。

    绕开 `security -i` 交互模式的 4096 字节单行缓冲限制（真实 Codex
    auth.json 含多枚 JWT，base64 后常达 5–8KB），同时仍保证凭证不进
    进程参数、不落明文临时文件。数据仍以 base64(ASCII) 存 kSecValueData，
    与 `security find-generic-password` / `delete-generic-password` 完全兼容。
    """
    def __init__(self):
        try:
            self._sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            c_void_p = ctypes.c_void_p
            self._cf.CFStringCreateWithBytes.argtypes = [
                c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32, ctypes.c_bool]
            self._cf.CFStringCreateWithBytes.restype = c_void_p
            self._cf.CFDataCreate.argtypes = [c_void_p, ctypes.c_char_p, ctypes.c_long]
            self._cf.CFDataCreate.restype = c_void_p
            self._cf.CFDataGetLength.argtypes = [c_void_p]
            self._cf.CFDataGetLength.restype = ctypes.c_long
            self._cf.CFDataGetBytePtr.argtypes = [c_void_p]
            self._cf.CFDataGetBytePtr.restype = c_void_p
            self._cf.CFDictionaryCreateMutable.argtypes = [
                c_void_p, ctypes.c_long, c_void_p, c_void_p]
            self._cf.CFDictionaryCreateMutable.restype = c_void_p
            self._cf.CFDictionarySetValue.argtypes = [c_void_p, c_void_p, c_void_p]
            self._cf.CFDictionarySetValue.restype = None
            self._cf.CFRelease.argtypes = [c_void_p]
            self._cf.CFRelease.restype = None
            self._sec.SecItemAdd.argtypes = [c_void_p, ctypes.POINTER(c_void_p)]
            self._sec.SecItemAdd.restype = ctypes.c_int32
            self._sec.SecItemCopyMatching.argtypes = [c_void_p, ctypes.POINTER(c_void_p)]
            self._sec.SecItemCopyMatching.restype = ctypes.c_int32
            self._sec.SecItemUpdate.argtypes = [c_void_p, c_void_p]
            self._sec.SecItemUpdate.restype = ctypes.c_int32
            self._sec.SecItemDelete.argtypes = [c_void_p]
            self._sec.SecItemDelete.restype = ctypes.c_int32

            self._dict_key_cb = ctypes.addressof(
                c_void_p.in_dll(self._cf, "kCFTypeDictionaryKeyCallBacks"))
            self._dict_val_cb = ctypes.addressof(
                c_void_p.in_dll(self._cf, "kCFTypeDictionaryValueCallBacks"))
            self._bool_true = c_void_p.in_dll(self._cf, "kCFBooleanTrue").value
            self._k_class = c_void_p.in_dll(self._sec, "kSecClass").value
            self._v_generic = c_void_p.in_dll(self._sec, "kSecClassGenericPassword").value
            self._k_service = c_void_p.in_dll(self._sec, "kSecAttrService").value
            self._k_account = c_void_p.in_dll(self._sec, "kSecAttrAccount").value
            self._k_value_data = c_void_p.in_dll(self._sec, "kSecValueData").value
            self._k_return_data = c_void_p.in_dll(self._sec, "kSecReturnData").value
        except Exception:
            raise KeychainAccessError("init", "kc_init_framework")

    def _release(self, ref):
        if ref:
            self._cf.CFRelease(ref)

    def _cfstr(self, s):
        b = s.encode("utf-8")
        ref = self._cf.CFStringCreateWithBytes(None, b, len(b), _KCF_STRING_ENCODING_UTF8, False)
        if not ref:
            raise KeychainAccessError("init", "kc_cfstr_alloc")
        return ref

    def _cfdata(self, b):
        ref = self._cf.CFDataCreate(None, b, len(b))
        if not ref:
            raise KeychainAccessError("init", "kc_cfdata_alloc")
        return ref

    def _mkdict(self, pairs):
        d = self._cf.CFDictionaryCreateMutable(
            None, len(pairs), self._dict_key_cb, self._dict_val_cb)
        if not d:
            raise KeychainAccessError("init", "kc_cfdict_alloc")
        for k, v in pairs:
            self._cf.CFDictionarySetValue(d, k, v)
        return d

    def set(self, service, name, secret_bytes):
        b64 = base64.b64encode(secret_bytes)
        s_ref = a_ref = d_ref = add_q = match_q = upd_q = None
        try:
            s_ref = self._cfstr(service)
            a_ref = self._cfstr(name)
            d_ref = self._cfdata(b64)
            add_q = self._mkdict([
                (self._k_class, self._v_generic),
                (self._k_service, s_ref),
                (self._k_account, a_ref),
                (self._k_value_data, d_ref),
            ])
            st = int(self._sec.SecItemAdd(add_q, None))
            if st == _ERR_SEC_DUPLICATE_ITEM:
                match_q = self._mkdict([
                    (self._k_class, self._v_generic),
                    (self._k_service, s_ref),
                    (self._k_account, a_ref),
                ])
                upd_q = self._mkdict([(self._k_value_data, d_ref)])
                st = int(self._sec.SecItemUpdate(match_q, upd_q))
            if st != 0:
                raise KeychainAccessError("set", f"kc_set_{st}")
        finally:
            self._release(upd_q)
            self._release(match_q)
            self._release(add_q)
            self._release(d_ref)
            self._release(a_ref)
            self._release(s_ref)

    def get(self, service, name):
        s_ref = a_ref = get_q = None
        out = ctypes.c_void_p()
        try:
            s_ref = self._cfstr(service)
            a_ref = self._cfstr(name)
            get_q = self._mkdict([
                (self._k_class, self._v_generic),
                (self._k_service, s_ref),
                (self._k_account, a_ref),
                (self._k_return_data, self._bool_true),
            ])
            st = int(self._sec.SecItemCopyMatching(get_q, ctypes.byref(out)))
            if st == _ERR_SEC_ITEM_NOT_FOUND:
                return None
            if st != 0:
                raise KeychainAccessError("get", f"kc_get_{st}")
            if not out.value:
                raise KeychainDecodeError("get", "kc_get_decode")
            length = int(self._cf.CFDataGetLength(out))
            ptr = self._cf.CFDataGetBytePtr(out)
            if length <= 0 or not ptr:
                raise KeychainDecodeError("get", "kc_get_decode")
            raw = ctypes.string_at(ptr, length).strip()
        finally:
            self._release(out)
            self._release(get_q)
            self._release(a_ref)
            self._release(s_ref)
        try:
            if not raw:
                raise ValueError("empty")
            return base64.b64decode(raw, validate=True)
        except Exception:
            raise KeychainDecodeError("get", "kc_get_decode")

    def delete(self, service, name):
        s_ref = a_ref = del_q = None
        try:
            s_ref = self._cfstr(service)
            a_ref = self._cfstr(name)
            del_q = self._mkdict([
                (self._k_class, self._v_generic),
                (self._k_service, s_ref),
                (self._k_account, a_ref),
            ])
            st = int(self._sec.SecItemDelete(del_q))
            if st == _ERR_SEC_ITEM_NOT_FOUND:
                return False
            if st != 0:
                raise KeychainAccessError("delete", f"kc_delete_{st}")
            return True
        finally:
            self._release(del_q)
            self._release(a_ref)
            self._release(s_ref)

def _get_native_kc_backend():
    global _NATIVE_KC_BACKEND
    if _NATIVE_KC_BACKEND is None:
        _NATIVE_KC_BACKEND = _NativeKeychainBackend()
    return _NATIVE_KC_BACKEND

class Keychain:
    """macOS Keychain 封装；默认使用原生 Security.framework SecItem* 后端。
    如需兼容旧版/mock `security` CLI，可显式传 backend="cli" 或设置
    环境变量 CODEX_SWITCHER_KEYCHAIN_BACKEND=cli。
    区分条目缺失（get 返回 None）/ 访问失败 / 解码失败（自定义异常 +
    安全错误码）；异常与日志只含阶段和错误码，绝不含 stderr 原文或凭证。"""
    def __init__(self, backend=None, service=None):
        self.service = service or SERVICE
        if backend is None:
            env_b = os.environ.get("CODEX_SWITCHER_KEYCHAIN_BACKEND", "").strip().lower()
            backend = "cli" if env_b == "cli" else "native"
        self.backend = backend

    def set(self, name, secret_bytes):
        if name != "__backup__":
            validate_name(name)
        if self.backend == "native":
            _get_native_kc_backend().set(self.service, name, secret_bytes)
            return
        b64 = base64.b64encode(secret_bytes).decode()
        cmd = f'add-generic-password -U -a "{name}" -s "{self.service}" -w "{b64}"\n'
        try:
            r = subprocess.run(["security", "-i"], input=cmd, text=True,
                               capture_output=True)
        except OSError:
            raise KeychainAccessError("set", "kc_set_spawn")
        if r.returncode != 0:
            raise KeychainAccessError("set", f"kc_set_{r.returncode}")

    def get(self, name):
        if name != "__backup__":
            validate_name(name)
        if self.backend == "native":
            return _get_native_kc_backend().get(self.service, name)
        try:
            r = subprocess.run(["security", "find-generic-password", "-a", name,
                                "-s", self.service, "-w"], capture_output=True, text=True)
        except OSError:
            raise KeychainAccessError("get", "kc_get_spawn")
        if r.returncode == 44:  # errSecItemNotFound：条目缺失
            return None
        if r.returncode != 0:
            raise KeychainAccessError("get", f"kc_get_{r.returncode}")
        try:
            out = r.stdout.strip()
            if not out:
                raise ValueError("empty")
            return base64.b64decode(out, validate=True)
        except Exception:
            raise KeychainDecodeError("get", "kc_get_decode")

    def delete(self, name):
        if name != "__backup__":
            validate_name(name)
        if self.backend == "native":
            return _get_native_kc_backend().delete(self.service, name)
        try:
            r = subprocess.run(["security", "delete-generic-password", "-a", name,
                                "-s", self.service], capture_output=True, text=True)
        except OSError:
            raise KeychainAccessError("delete", "kc_delete_spawn")
        if r.returncode == 44:
            return False
        if r.returncode != 0:
            raise KeychainAccessError("delete", f"kc_delete_{r.returncode}")
        return True

def verified_set(kc, name, raw):
    """写入 Keychain 后回读逐字节校验；不一致即失败，调用方必须停止后续写入。"""
    kc.set(name, raw)
    back = kc.get(name)
    if back is None:
        raise KeychainVerifyError("verify", "kc_verify_missing")
    if back != raw:
        raise KeychainVerifyError("verify", "kc_verify_mismatch")

def ledger(st, name):
    return st.setdefault("accounts", {}).setdefault(name, {
        "remaining_percent": None, "resets_at": None,
        "weekly_remaining_percent": None, "weekly_resets_at": None,
        "last_ignite_for": None, "updated_at": None,
        "quota_observed_at": None, "five_observed_at": None,
        "weekly_observed_at": None, "five_window_minutes": None,
        "weekly_window_minutes": None, "quota_pending_refresh": False,
        "weekly_pending_refresh": False, "account_id": None})

def clear_quota(entry):
    """清空旧额度窗口记录（重绑别名时用）：五小时/周/观测/点火窗口全清。"""
    for f in ("remaining_percent", "resets_at", "weekly_remaining_percent",
              "weekly_resets_at", "last_ignite_for", "ignite_attempt_for",
              "ignite_next_retry_at", "quota_observed_at", "five_observed_at",
              "weekly_observed_at", "five_window_minutes", "weekly_window_minutes"):
        entry[f] = None
    entry["ignite_failures"] = 0
    entry["quota_pending_refresh"] = False
    entry["weekly_pending_refresh"] = False
    entry["updated_at"] = time.time()

# ---------- 额度解析与归属（防御性） ----------
def parse_rate_limits(obj, event_time=None):
    """从任意嵌套 dict 里找 rate_limits，返回标准化 dict 或 None。
    已知格式（社区核对，非官方文档）：payload.rate_limits.primary
    {used_percent, window_minutes, resets_at}，secondary 为周窗口。
    两窗口按 window_minutes 独立归类；window_minutes 缺失时按位置兜底
    且不交叉占用。limit_id 非 codex 跳过。resets_in_seconds 以事件
    时间为基准换算（无事件时间则 resets_at 为 None，样本会被丢弃）。
    同时提取样本自带的 account_id（rate_limits/其祖先节点上），供归属校验。"""
    found = []
    def walk(o, inherited_acct=None):
        if isinstance(o, dict):
            own = o.get("account_id") or o.get("chatgpt_account_id")
            acct = own if isinstance(own, str) and own else inherited_acct
            rl = o.get("rate_limits")
            if isinstance(rl, dict) and isinstance(rl.get("primary"), dict):
                if rl.get("limit_id") in (None, "codex"):
                    rl_acct = rl.get("account_id") or rl.get("chatgpt_account_id")
                    found.append((rl, rl_acct if isinstance(rl_acct, str) and rl_acct else acct))
            for v in o.values():
                walk(v, acct)
        elif isinstance(o, list):
            for v in o:
                walk(v, inherited_acct)
    walk(obj)
    if not found:
        return None
    rl, sample_acct = found[-1]
    def window(w):
        if not isinstance(w, dict) or not _is_num(w.get("used_percent")):
            return None
        if not (0 <= w["used_percent"] <= 100):
            return None
        wm = w.get("window_minutes")
        if wm is not None and (not _is_num(wm) or wm <= 0):
            return None
        resets = w.get("resets_at")
        if resets is None:
            resets = w.get("reset_at")
        if resets is not None and (not _is_num(resets) or resets <= 0):
            return None
        if resets is None and w.get("resets_in_seconds") is not None:
            secs = w["resets_in_seconds"]
            if not _is_num(secs) or secs < 0 or event_time is None:
                return {"remaining_percent": 100.0 - float(w["used_percent"]),
                        "window_minutes": wm, "resets_at": None,
                        "reset_unknown": True}
            resets = event_time + float(secs)
        return {"remaining_percent": 100.0 - float(w["used_percent"]),
                "window_minutes": wm,
                "resets_at": float(resets) if resets else None}
    pw, sw = window(rl.get("primary")), window(rl.get("secondary"))
    five = week = None
    for w, pos in ((pw, "five"), (sw, "week")):
        if not w:
            continue
        wm = w["window_minutes"]
        kind = pos if wm is None else ("five" if wm <= 360 else "week")
        if kind == "five" and five is None:
            five = w
        elif kind == "week" and week is None:
            week = w
    if five is None and week is None:
        return None
    return {"five": five, "week": week, "account_id": sample_acct,
            "observed_at": event_time}

def _event_time(obj):
    """会话行事件时间（顶层/payload 的 timestamp/ts/created_at/time，
    秒/毫秒/ISO）。取不到返回 None——绝不拿文件 mtime 冒充观测时间。"""
    cands = [obj]
    if isinstance(obj, dict):
        for k in ("payload", "event"):
            if isinstance(obj.get(k), dict):
                cands.append(obj[k])
    for c in cands:
        if not isinstance(c, dict):
            continue
        for k in ("timestamp", "ts", "created_at", "time"):
            v = c.get(k)
            if _is_num(v) and v > 0:
                return v / 1000.0 if v > 1e12 else float(v)
            if isinstance(v, str) and v:
                try:
                    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt.timestamp()
                except Exception:
                    pass
    return None

def latest_session_quota(sessions_dir=None, expected_account_id=None,
                         current_since=None):
    """读最新几个 rollout 文件里可归属的最新一条 rate_limits。
    归属过滤：样本带 account_id 且与 expected 不符的丢弃；事件时间
    早于 current_since（本次登录确认时刻）的旧样本丢弃；无事件时间
    的样本丢弃。是否新鲜由调用方按 quota_max_age_seconds 判断。"""
    root = sessions_dir or (CODEX_HOME / "sessions")
    if not root.exists():
        return None
    files = sorted(root.rglob("rollout-*.jsonl"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:5]
    best = None
    for f in files:
        try:
            with f.open("rb") as fh:  # 只读尾部，会话文件可能很大
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 2_000_000))
                lines = fh.read().decode(errors="ignore").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if "rate_limits" not in line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            event = _event_time(obj)
            if event is None:
                continue  # 无事件时间：归属/新鲜度都不可验证，丢弃
            q = parse_rate_limits(obj, event_time=event)
            if not q or not (q.get("five") or q.get("week")):
                continue
            if q.get("account_id") and expected_account_id and \
                    q["account_id"] != expected_account_id:
                continue  # 别的账号的样本
            if current_since is not None and event < current_since:
                continue  # 本次登录确认之前的旧样本
            q["observed_at"] = event
            if best is None or event > best["observed_at"]:
                best = q
            break  # 该文件里最新一条可归属样本
    return best

def quota_is_fresh(q, cfg, now=None):
    if not q or not _is_num(q.get("observed_at")):
        return False
    now = now or time.time()
    return -60 <= now - q["observed_at"] <= cfg.get("quota_max_age_seconds", 900)

def apply_quota(entry, q, expected_account_id=None, current_since=None,
                now=None, max_age=None, require_fresh=False,
                identity_verified=False, direct_attribution=False):
    """只有归属与事件时间都可验证的样本才更新对应账号，返回是否已更新。
    规则：样本带 account_id 必须与 expected 一致；样本无 account_id 时，
    仅当 direct_attribution（在线查询用该号凭证直接取得）或
    （身份已核实 + 事件时间不早于 current_since）才可归属当前号；
    会话样本事件时间早于 current_since 一律丢弃（旧登录期间的样本）；
    无事件时间/未来时间/要求新鲜但已过期一律丢弃。
    五小时与周窗口分别记录 observed_at 与 resets_at，互不冲掉。"""
    now = now or time.time()
    if not isinstance(q, dict) or not _is_num(q.get("observed_at")):
        return False
    observed = float(q["observed_at"])
    if observed <= 0 or observed > now + 60:
        return False
    if require_fresh and max_age is not None and now - observed > max_age:
        return False
    sample_acct = q.get("account_id")
    if sample_acct is not None:
        if not expected_account_id or sample_acct != expected_account_id:
            return False
    elif not direct_attribution:
        if not identity_verified or current_since is None or observed < current_since:
            return False
    if not direct_attribution and current_since is not None and observed < current_since:
        return False
    updated = False
    for key, rem_f, reset_f, obs_f, wm_f, pend_f in (
            ("five", "remaining_percent", "resets_at", "five_observed_at",
             "five_window_minutes", "quota_pending_refresh"),
            ("week", "weekly_remaining_percent", "weekly_resets_at",
             "weekly_observed_at", "weekly_window_minutes", "weekly_pending_refresh")):
        w = q.get(key)
        if not isinstance(w, dict) or not _is_num(w.get("remaining_percent")):
            continue
        if not (0 <= w["remaining_percent"] <= 100) or w.get("reset_unknown"):
            continue
        resets = w.get("resets_at")
        if resets is not None and (not _is_num(resets) or resets <= 0):
            continue
        old_resets = entry.get(reset_f) if key == "five" else None
        was_pending = bool(entry.get(pend_f)) if key == "five" else False
        entry[rem_f] = float(w["remaining_percent"])
        entry[reset_f] = float(resets) if resets else None
        entry[obs_f] = observed
        entry[wm_f] = w.get("window_minutes")
        entry[pend_f] = False
        if key == "five":
            if float(w["remaining_percent"]) < 100.0:
                entry["unignited_window"] = False
            elif (
                q.get("source") == "online"
                and resets is not None
                and not was_pending
                and _is_num(old_resets)
                and float(resets) > float(old_resets) + 90.0
            ):
                entry["unignited_window"] = True
        updated = True
    if updated:
        entry["quota_observed_at"] = observed
        entry["updated_at"] = now
        pt = q.get("plan_type")
        if isinstance(pt, str) and pt.strip() and not entry.get("plan"):
            entry["plan"] = pt.strip().lower()
        src = q.get("source")
        if isinstance(src, str) and src.strip():
            entry["quota_source"] = src.strip()
        if expected_account_id:
            entry["account_id"] = expected_account_id
    return updated

def _effective(entry, rem_f, reset_f, obs_f, pend_f, wm_f, default_wm,
               now, max_age):
    """已知额度才返回数值；缺样本/待刷新/已过重置/窗口不明返回 None
    （未知/待刷新），绝不推算 100%。max_age 显式给出时另加新鲜度要求
    （当前号低额触发用）；候选号以窗口重置时间为有效期界。"""
    if not isinstance(entry, dict) or entry.get(pend_f):
        return None
    r, obs = entry.get(rem_f), entry.get(obs_f)
    if obs is None:
        obs = entry.get("quota_observed_at")  # 旧台账迁移兜底
    if not _is_num(r) or not (0 <= r <= 100) or not _is_num(obs) or obs <= 0:
        return None
    if obs > now + 60:
        return None
    resets = entry.get(reset_f)
    if resets is not None:
        if not _is_num(resets) or now >= resets or obs > resets:
            return None  # 已过重置且无新样本：未知，不推算满额
        wm = entry.get(wm_f)
        wm = wm if _is_num(wm) and wm > 0 else default_wm
        if resets - obs > wm * 60 + 600:
            return None  # 观测与重置间隔超过窗口长度：窗口不明
    elif now - obs > (max_age if max_age is not None else 900):
        return None  # 无重置时间的旧样本：过期未知
    if max_age is not None and now - obs > max_age:
        return None
    return float(r)

def effective_remaining(entry, now=None, max_age=None):
    return _effective(entry, "remaining_percent", "resets_at",
                      "five_observed_at", "quota_pending_refresh",
                      "five_window_minutes", 300, now or time.time(), max_age)

def effective_weekly(entry, now=None, max_age=None):
    return _effective(entry, "weekly_remaining_percent", "weekly_resets_at",
                      "weekly_observed_at", "weekly_pending_refresh",
                      "weekly_window_minutes", 10080, now or time.time(), max_age)

def _window_label(wm, fallback="周"):
    if _is_num(wm) and wm > 0:
        if wm <= 360:
            return "5h"
        if wm <= 10080:
            return "周"
        return f"{max(1, int(round(wm / 1440.0)))}天"
    return fallback

def _is_single_window_entry(entry, now=None):
    """仅当账号无 5h 窗口记录且存在有效 >7天 单窗口（如 Free 30天套餐）时判定为单窗口。"""
    if not isinstance(entry, dict):
        return False
    now = now or time.time()
    if effective_remaining(entry, now) is not None:
        return False
    if entry.get("resets_at") is not None or entry.get("five_observed_at") is not None:
        return False
    if entry.get("quota_pending_refresh"):
        return False
    wk = effective_weekly(entry, now)
    wm = entry.get("weekly_window_minutes")
    return wk is not None and _is_num(wm) and wm > 10080

def effective_usable(entry, now=None):
    """返回 (可用主百分比或 None, 是否单窗口套餐)。未知绝不推算 100%。"""
    now = now or time.time()
    r = effective_remaining(entry, now)
    if r is not None:
        return r, False
    if _is_single_window_entry(entry, now):
        return effective_weekly(entry, now), True
    return None, False

def _sort_key_for_candidate(rank, r, wk, reset_ts, name, strategy="balanced"):
    wk_val = float(wk) if wk is not None else -1.0
    if strategy == "weekly_first":
        return (-rank, -wk_val, -float(r), name.lower(), name)
    if strategy == "soonest_reset":
        rt = float(reset_ts) if (_is_num(reset_ts) and reset_ts > 0) else 9e18
        return (-rank, rt, -float(r), -wk_val, name.lower(), name)
    return (-rank, -float(r), -wk_val, name.lower(), name)

def _account_sort_key(entry, name, now=None, strategy="balanced"):
    """返回与 pick_best 同向的排序键（越小越优）；未知返回 None。"""
    if not isinstance(entry, dict):
        return None
    now = now or time.time()
    r, is_sw = effective_usable(entry, now)
    if r is None:
        return None
    wk = effective_weekly(entry, now)
    rank = PLAN_RANK.get(str(entry.get("plan") or "").lower(), 0)
    reset_ts = entry.get("weekly_resets_at") if is_sw else entry.get("resets_at")
    return _sort_key_for_candidate(rank, r, None if is_sw else wk, reset_ts, name, strategy)

def _is_candidate_better(cand_entry, cand_name, cur_entry, cur_name, now=None, strategy="balanced"):
    now = now or time.time()
    cand_key = _account_sort_key(cand_entry, cand_name, now, strategy)
    cur_key = _account_sort_key(cur_entry, cur_name, now, strategy)
    if cand_key is None:
        return False
    if cur_key is None:
        return True
    # 忽略末尾账号名平局项：仅在实质分值更优时返回 True
    return cand_key[:-2] < cur_key[:-2]

def _account_score(entry, now=None):
    """返回可比较分值 (plan_rank, primary_pct, wk_or_neg1)；未知返回 None。"""
    if not isinstance(entry, dict):
        return None
    now = now or time.time()
    r, is_sw = effective_usable(entry, now)
    if r is None:
        return None
    wk = effective_weekly(entry, now)
    rank = PLAN_RANK.get(str(entry.get("plan") or "").lower(), 0)
    return (rank, float(r), -1.0 if (is_sw or wk is None) else float(wk))

def _is_free_or_single_window(entry, now=None):
    if not isinstance(entry, dict):
        return False
    now = now or time.time()
    if _is_single_window_entry(entry, now):
        return True
    return str(entry.get("plan") or "").lower() == "free" and not _is_num(entry.get("resets_at"))

def _read_local_codex_models(limit=24):
    """只读读取 CODEX_HOME/models_cache.json 中的 API 模型列表（零网络、零凭证）。"""
    path = CODEX_HOME / "models_cache.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return []
    items = []
    seen = set()
    for m in models:
        if not isinstance(m, dict):
            continue
        if m.get("supported_in_api") is not True:
            continue
        slug = m.get("slug")
        if not isinstance(slug, str):
            continue
        slug = slug.strip()
        if not slug or slug in seen:
            continue
        seen.add(slug)
        dn = m.get("display_name")
        display_name = dn.strip() if isinstance(dn, str) and dn.strip() else slug
        prio = m.get("priority")
        prio_val = int(prio) if _is_int(prio) else 999
        items.append((prio_val, slug.lower(), {"slug": slug, "display_name": display_name}))
    items.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in items[:limit]]

PLAN_RANK = {"plus": 3, "pro": 3, "business": 2, "team": 2, "free": 1}
def pick_best(st, exclude, now=None, threshold=5, allow_free_fallback=False, strategy="balanced"):
    """候选筛选：未知额度、已标记凭证失效或 auto_switch_enabled=False（仅手动）的号不选；
    默认不降级到 Free / 单窗口套餐（除非 allow_free_fallback=True）；
    只选已知有效剩余严格高于阈值的号；双窗口下周额度已知耗尽的号跳过；
    支持 balanced / weekly_first / soonest_reset 三种排序策略。"""
    now = now or time.time()
    cands = []
    for n, e in st.get("accounts", {}).items():
        if n == exclude:
            continue
        if e.get("auto_switch_enabled") is False:
            continue
        if e.get("auth_invalid_at") is not None:
            continue
        r, is_sw = effective_usable(e, now)
        if r is None or r <= threshold:
            continue
        if not allow_free_fallback and (is_sw or str(e.get("plan") or "").lower() == "free"):
            continue
        wk = effective_weekly(e, now)
        if not is_sw and wk is not None and wk <= 0:
            continue
        rank = PLAN_RANK.get(str(e.get("plan") or "").lower(), 0)
        reset_ts = e.get("weekly_resets_at") if is_sw else e.get("resets_at")
        key = _sort_key_for_candidate(rank, r, None if is_sw else wk, reset_ts, n, strategy)
        cands.append((key, n))
    if not cands:
        return None
    return min(cands, key=lambda item: item[0])[1]

# ---------- 外部命令（明确程序+参数列表，绝不 shell=True） ----------
def run_config_command(cmd, env, timeout=120, stage="command"):
    if not isinstance(cmd, list) or not cmd or \
            any(not isinstance(x, str) or not x for x in cmd):
        raise ValidationError(f"{stage} 命令必须是程序+参数的字符串列表，"
                              f"字符串/shell 形式已拒绝")
    try:
        r = subprocess.run(cmd, shell=False, env=env, timeout=timeout,
                           capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        raise CommandError(f"{stage} 命令超时（错误码 {stage}_timeout）",
                           f"{stage}_timeout")
    except OSError:
        raise CommandError(f"{stage} 命令无法启动（错误码 {stage}_spawn）",
                           f"{stage}_spawn")
    if r.returncode != 0:
        raise CommandError(f"{stage} 命令退出码 {r.returncode}"
                           f"（错误码 {stage}_exit_{r.returncode}）",
                           f"{stage}_exit_{r.returncode}")
    return True

def _clean_notify(s):
    return str(s).replace("\\", "/").replace('"', "'").replace("\n", " ")

def notify(title, msg, kind="info", account=None, resume_message=None, app_name=None):
    if os.environ.get("CODEX_SWITCHER_DISABLE_NOTIFY") == "1":
        return True
    ev = {
        "id": str(uuid.uuid4()),
        "ts": time.time(),
        "kind": str(kind or "info"),
        "title": _clean_notify(title),
        "message": _clean_notify(msg),
        "account": str(account) if account else None,
        "resume_message": str(resume_message) if resume_message else None,
        "app_name": str(app_name) if app_name else None,
    }
    try:
        path = _notify_events_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        existing_lines = []
        if path.exists():
            try:
                existing_lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            except Exception:
                existing_lines = []
        existing_lines.append(json.dumps(ev, ensure_ascii=False))
        kept = existing_lines[-30:]
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(kept) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            _fsync_dir(path.parent)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return True
    except Exception as e:
        print(f"[notify] 写入通知队列失败（{type(e).__name__}）")
        return False

def _resolve_app_bundle_id(target):
    try:
        r = subprocess.run(
            ["osascript", "-e", f'id of application "{_clean_notify(target)}"'],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0:
            bid = (r.stdout or "").strip()
            if bid:
                return bid
    except Exception:
        pass
    return None

def _is_app_running(target, bundle_id=None):
    if bundle_id:
        try:
            r = subprocess.run(
                ["/usr/bin/lsappinfo", "find", f"bundleid={bundle_id}"],
                capture_output=True, text=True, timeout=5,
            )
            if r.returncode == 0:
                return bool((r.stdout or "").strip())
        except Exception:
            pass
    try:
        r = subprocess.run(["pgrep", "-x", target], capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False

def restart_desktop(app_name=None, quit_timeout=12.0, launch_timeout=5.0, poll_interval=0.3):
    target = (app_name or "Codex").strip() or "Codex"
    bundle_id = _resolve_app_bundle_id(target)
    should_quit = _is_app_running(target, bundle_id) if bundle_id else True
    if should_quit:
        quit_expr = (
            f'tell application id "{_clean_notify(bundle_id)}" to quit'
            if bundle_id
            else f'tell application "{_clean_notify(target)}" to quit'
        )
        r = subprocess.run(["osascript", "-e", quit_expr], capture_output=True, timeout=10)
        if r.returncode != 0 and _is_app_running(target, bundle_id):
            raise CommandError(f"重启桌面版失败（错误码 restart_exit_{r.returncode}）",
                               f"restart_exit_{r.returncode}")

    quit_deadline = time.monotonic() + max(0.0, float(quit_timeout))
    exited = not _is_app_running(target, bundle_id)
    while not exited and time.monotonic() < quit_deadline:
        time.sleep(poll_interval)
        exited = not _is_app_running(target, bundle_id)
    if exited:
        settle = min(0.6, max(0.0, float(poll_interval) * 2.0))
        if settle > 0:
            time.sleep(settle)

    for _attempt in range(2):
        launch_cmd = ["open", "-b", bundle_id] if bundle_id else ["open", "-a", target]
        r = subprocess.run(launch_cmd, capture_output=True, timeout=10)
        if r.returncode != 0 and bundle_id:
            r = subprocess.run(["open", "-a", target], capture_output=True, timeout=10)
        if r.returncode != 0:
            raise CommandError(f"打开桌面版失败（错误码 restart_exit_{r.returncode}）",
                               f"restart_exit_{r.returncode}")
        launch_deadline = time.monotonic() + max(0.0, float(launch_timeout))
        if _is_app_running(target, bundle_id):
            return
        while time.monotonic() < launch_deadline:
            time.sleep(poll_interval)
            if _is_app_running(target, bundle_id):
                return
    raise CommandError("重新打开桌面版后未检测到进程启动", "restart_not_running")

def auto_resume(cfg, new_name):
    """自动续跑：优先跑 resume_command（程序+参数列表），否则重启桌面版
    并发通知提醒手动发继续。无可靠公开接口定位原对话，不假装全自动。
    失败如实抛错，调用方写 last_error 并通知。默认关。"""
    cmd = cfg.get("resume_command")
    if cmd:
        env = {**os.environ, "CODEX_SWITCHER_ACCOUNT": new_name,
               "CODEX_SWITCHER_RESUME_MESSAGE": cfg.get("resume_message", "继续")}
        run_config_command(cmd, env, timeout=120, stage="resume")
        print("[resume] 已执行 resume_command")
        return
    restart_desktop(cfg.get("codex_app_name", "Codex"))
    notify("Codex 已自动切换",
           f"已切到 {new_name}，请在原对话发「{cfg.get('resume_message', '继续')}」",
           kind="switch_resume",
           account=new_name,
           resume_message=cfg.get("resume_message", "继续"),
           app_name=cfg.get("codex_app_name", "Codex"))
    print("[resume] 已重启桌面版并通知（续跑消息需手动发）")

# ---------- 在线额度 / 点火（内部接口，默认关） ----------
def fetch_online_quota(raw, retries=1, retry_delay=0.8):
    """GET chatgpt.com/backend-api/wham/usage —— 内部接口，非公开文档。
    仅 config online_quota=true 时调用。归属由所用凭证确定；响应若带
    account_id 且与凭证不一致则丢弃。两窗口独立归类，不交叉误判。
    瞬时网络/超时/TLS 闪断自动重试 retries 次；HTTP 状态错误不重试。"""
    token, acct = auth_tokens(raw)
    req = urllib.request.Request(
        "https://chatgpt.com/backend-api/wham/usage",
        headers={"Authorization": f"Bearer {token}",
                 "ChatGPT-Account-Id": acct})
    max_retries = max(0, int(retries))
    d = None
    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                d = json.loads(resp.read())
            break
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, socket.timeout, ssl.SSLError, ConnectionError):
            if attempt >= max_retries:
                raise
            if retry_delay > 0:
                time.sleep(retry_delay)
    if not isinstance(d, dict):
        return None
    resp_acct = d.get("account_id") or (d.get("rate_limit") or {}).get("account_id")
    if resp_acct is not None and resp_acct != acct:
        raise IdentityError("在线额度响应 account_id 与凭证不一致，已丢弃",
                            code="quota_account_mismatch")
    rl = d.get("rate_limit") or {}
    def win(w):
        if not isinstance(w, dict) or not _is_num(w.get("used_percent")):
            return None
        if not (0 <= w["used_percent"] <= 100):
            return None
        secs = w.get("limit_window_seconds")
        resets = w.get("reset_at")
        if resets is not None and (not _is_num(resets) or resets <= 0):
            return None
        return {"remaining_percent": 100.0 - float(w["used_percent"]),
                "window_minutes": (secs // 60) if _is_num(secs) and secs > 0 else None,
                "resets_at": float(resets) if resets else None}
    pw, sw = win(rl.get("primary_window")), win(rl.get("secondary_window"))
    five = week = None
    for w, pos in ((pw, "five"), (sw, "week")):
        if not w:
            continue
        wm = w["window_minutes"]
        kind = pos if wm is None else ("five" if wm <= 360 else "week")
        if kind == "five" and five is None:
            five = w
        elif kind == "week" and week is None:
            week = w
    if five is None and week is None:
        return None
    pt = d.get("plan_type")
    plan_type = pt.strip().lower() if isinstance(pt, str) and pt.strip() else None
    return {"five": five, "week": week, "observed_at": time.time(),
            "account_id": acct, "plan_type": plan_type, "source": "online"}

def _find_codex_bin():
    for candidate in (
        os.environ.get("CODEX_SWITCHER_CODEX_BIN"),
        shutil.which("codex"),
        "/opt/homebrew/bin/codex",
        "/usr/local/bin/codex",
    ):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None

def _parse_cli_rate_limits(result_obj, expected_account_id, now=None):
    now = now if now is not None else time.time()
    if not isinstance(result_obj, dict):
        return None
    rl = None
    by_id = result_obj.get("rateLimitsByLimitId")
    if isinstance(by_id, dict) and isinstance(by_id.get("codex"), dict):
        rl = by_id["codex"]
    elif isinstance(result_obj.get("rateLimits"), dict):
        cand = result_obj["rateLimits"]
        lid = cand.get("limitId")
        if lid is not None and lid != "codex":
            return None
        rl = cand
    if not isinstance(rl, dict):
        return None
    def win(w):
        if not isinstance(w, dict) or not _is_num(w.get("usedPercent")):
            return None
        used = float(w["usedPercent"])
        if not (0 <= used <= 100):
            return None
        wm = w.get("windowDurationMins")
        wm_val = int(wm) if _is_num(wm) and wm > 0 else None
        resets = w.get("resetsAt")
        resets_val = float(resets) if _is_num(resets) and resets > 0 else None
        return {
            "remaining_percent": 100.0 - used,
            "window_minutes": wm_val,
            "resets_at": resets_val,
        }
    pw, sw = win(rl.get("primary")), win(rl.get("secondary"))
    five = week = None
    for w, pos in ((pw, "five"), (sw, "week")):
        if not w:
            continue
        wm = w["window_minutes"]
        kind = pos if wm is None else ("five" if wm <= 360 else "week")
        if kind == "five" and five is None:
            five = w
        elif kind == "week" and week is None:
            week = w
    if five is None and week is None:
        return None
    pt = rl.get("planType")
    plan_type = pt.strip().lower() if isinstance(pt, str) and pt.strip() else None
    return {
        "five": five,
        "week": week,
        "observed_at": now,
        "account_id": expected_account_id,
        "plan_type": plan_type,
        "source": "codex-cli",
    }

def fetch_cli_quota(expected_account_id, raw=None, timeout=8.0):
    """通过官方 codex app-server --listen stdio:// 读取当前登录账号实时额度。
    免 Keychain、不走内部 HTTP 接口；失败静默返回 None 不污染 last_error。"""
    if not expected_account_id:
        return None
    if raw is not None:
        try:
            tok, _ = auth_tokens(raw)
        except Exception:
            return None
        if len(tok.split(".")) != 3:
            return None
    codex_bin = _find_codex_bin()
    if not codex_bin:
        return None
    env = dict(os.environ)
    env["CODEX_HOME"] = str(CODEX_HOME)
    base_path = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    env["PATH"] = f"{base_path}:{env['PATH']}" if env.get("PATH") else base_path
    proc = None
    try:
        proc = subprocess.Popen(
            [codex_bin, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
            bufsize=1,
        )
        line_q = queue.Queue()
        def _reader():
            try:
                for ln in proc.stdout:
                    line_q.put(ln)
            except Exception:
                pass
            finally:
                line_q.put(None)
        t = threading.Thread(target=_reader, daemon=True)
        t.start()

        def _send(obj):
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        def _wait_id(target_id, deadline):
            while True:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    return None
                try:
                    ln = line_q.get(timeout=remain)
                except queue.Empty:
                    return None
                if ln is None:
                    return None
                try:
                    msg = json.loads(ln)
                except Exception:
                    continue
                if isinstance(msg, dict) and msg.get("id") == target_id and "method" not in msg:
                    return msg

        deadline = time.monotonic() + float(timeout)
        _send({"id": 1, "method": "initialize",
               "params": {"clientInfo": {"name": "codex-switcher", "version": "1.4.1"}}})
        if _wait_id(1, deadline) is None:
            return None
        _send({"method": "initialized"})
        _send({"id": 2, "method": "account/rateLimits/read", "params": None})
        resp = _wait_id(2, deadline)
        if not isinstance(resp, dict) or resp.get("error"):
            return None
        return _parse_cli_rate_limits(resp.get("result"), expected_account_id)
    except Exception:
        return None
    finally:
        if proc is not None:
            for stream in (proc.stdin, proc.stdout):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

def _parse_sse_ignite_line(raw_line):
    """准确解析 OpenAI Responses API SSE 行，避免把 `"error":null` 误判为失败。"""
    if isinstance(raw_line, bytes):
        text = raw_line.decode("utf-8", errors="replace").strip()
    else:
        text = str(raw_line).strip()
    if not text or text.startswith(":"):
        return "continue"
    if text.startswith("event:"):
        ev = text[len("event:"):].strip()
        if ev == "response.completed":
            return "completed"
        if ev in ("response.failed", "error"):
            return "failed"
        return "continue"
    payload = text[len("data:"):].strip() if text.startswith("data:") else text
    if not payload or payload == "[DONE]":
        return "continue"
    try:
        obj = json.loads(payload)
    except Exception:
        return "continue"
    if not isinstance(obj, dict):
        return "continue"
    ev_type = obj.get("type")
    if ev_type == "response.completed":
        return "completed"
    if ev_type in ("response.failed", "error"):
        return "failed"
    if obj.get("error") not in (None, False, ""):
        return "failed"
    resp_obj = obj.get("response")
    if isinstance(resp_obj, dict):
        status = resp_obj.get("status")
        if status == "completed":
            return "completed"
        if status == "failed" or resp_obj.get("error") not in (None, False, ""):
            return "failed"
    return "continue"

def ignite_request(raw, model):
    """最小模型请求启动新 5h 窗口。内部接口，非公开文档，未实机验证。"""
    token, acct = auth_tokens(raw)
    if not isinstance(model, str) or not model:
        raise ValidationError("未配置 ignite_model，点火不触发")
    if any(ch.isspace() for ch in model):
        raise ValidationError(
            "ignite_model 必须填写 API 模型 slug（如 gpt-6.3-astra），不能包含空格")
    body = json.dumps({
        "model": model, "instructions": "Reply with OK.",
        "input": [{"role": "user", "content": "ping"}],
        "stream": True, "store": False}).encode()
    req = urllib.request.Request(
        "https://chatgpt.com/backend-api/codex/responses", data=body,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json",
                 "Accept": "text/event-stream",
                 "originator": "codex_cli_rs",
                 "session_id": str(uuid.uuid4()),
                 "ChatGPT-Account-Id": acct})
    with urllib.request.urlopen(req, timeout=60) as resp:
        for line in resp:
            outcome = _parse_sse_ignite_line(line)
            if outcome == "completed":
                return True
            if outcome == "failed":
                raise SwitcherError("点火请求返回失败事件", code="ignite_failed_event")
    raise SwitcherError("点火请求未收到 response.completed，不算成功",
                        code="ignite_no_completed")

def _quiet(now, cfg):
    hour = datetime.fromtimestamp(now).hour
    qs, qe = cfg["quiet_start_hour"], cfg["quiet_end_hour"]
    return hour >= qs or hour < qe if qs > qe else qs <= hour < qe

def _next_non_quiet_ts(ts, cfg):
    """若 ts 落入深夜静默时段，返回下一个静默结束整点时间戳；否则返回 ts。"""
    if not _quiet(ts, cfg):
        return float(ts)
    dt = datetime.fromtimestamp(ts)
    qe = int(cfg.get("quiet_end_hour", 7))
    cand = dt.replace(hour=qe, minute=0, second=0, microsecond=0)
    if cand.timestamp() <= ts:
        cand = cand + timedelta(days=1)
    return float(cand.timestamp())

def _multi_window_offsets(st, cfg, now=None):
    """给非单窗口账号按名称正序分配错峰点火偏移秒数。"""
    stagger = int(cfg.get("ignite_stagger_minutes") or 0)
    if stagger <= 0:
        return {}
    now = now if now is not None else time.time()
    names = sorted(
        (n for n, e in (st.get("accounts") or {}).items()
         if isinstance(e, dict) and not _is_free_or_single_window(e, now)),
        key=lambda x: (x.lower(), x),
    )
    return {n: idx * stagger * 60 for idx, n in enumerate(names)}

def _build_ignite_schedule(st, cfg, now=None):
    """生成多窗口账号的下一轮预计点火排程预览（只读）。"""
    now = now if now is not None else time.time()
    offsets = _multi_window_offsets(st, cfg, now)
    items = []
    accounts = st.get("accounts") or {}
    for n in sorted(accounts.keys(), key=lambda x: (x.lower(), x)):
        e = accounts.get(n)
        if not isinstance(e, dict) or _is_free_or_single_window(e, now):
            continue
        resets = e.get("resets_at") if _is_num(e.get("resets_at")) else None
        offset_secs = offsets.get(n, 0)
        offset_mins = offset_secs // 60
        already = bool(resets is not None and e.get("last_ignite_for") == resets)
        next_retry = e.get("ignite_next_retry_at") if _is_num(e.get("ignite_next_retry_at")) else None
        is_capped = bool(
            resets is not None and
            e.get("ignite_attempt_for") == resets and
            int(e.get("ignite_failures") or 0) >= int(cfg.get("ignite_max_failures") or 3)
        )
        in_backoff = bool(
            resets is not None and
            e.get("ignite_attempt_for") == resets and
            next_retry is not None and now < next_retry
        )
        planned_at = None
        delayed_by_quiet = False
        if resets is None:
            status_text = "等待 5h 重置时间戳"
        else:
            raw_due = max(now, resets + offset_secs) if not already else resets + offset_secs
            planned_at = _next_non_quiet_ts(resets + offset_secs, cfg)
            delayed_by_quiet = planned_at > resets + offset_secs + 1
            if is_capped:
                status_text = "已达失败上限（需重置退避）"
            elif in_backoff:
                status_text = f"退避中（可重试 {_fmt_reset_text(next_retry, now).replace('重置 ', '')}）"
            elif already:
                status_text = "本窗口已点火"
            elif e.get("unignited_window") and not _quiet(now, cfg):
                status_text = "未点火满额窗口（待点火）"
            elif now >= resets + offset_secs and not _quiet(now, cfg):
                status_text = "已到期可点火"
            elif delayed_by_quiet:
                status_text = f"撞静默时段，顺延至 {datetime.fromtimestamp(planned_at):%m-%d %H:%M}"
            else:
                status_text = f"预计 {datetime.fromtimestamp(raw_due):%m-%d %H:%M}"
        items.append({
            "account": n,
            "resets_at": resets,
            "planned_at": planned_at,
            "offset_minutes": offset_mins,
            "delayed_by_quiet": delayed_by_quiet,
            "in_backoff": in_backoff,
            "already_ignited": already,
            "status_text": status_text,
        })
    return items

def ignite_due(entry, now=None, cfg=None, offset_seconds=0):
    """窗口已重置（含错峰偏移）、未为该窗口点火、不在深夜、未在失败退避期、未达失败上限。
    若检测到在线接口返回未点火滑动满额窗口（unignited_window），也视为待点火。
    单窗口 / 无 5h 窗口的 Free 套餐永不到期。"""
    cfg = cfg or config()
    now = now or time.time()
    if _is_free_or_single_window(entry, now):
        return False
    resets = entry.get("resets_at")
    if not _is_num(resets):
        return False
    unignited = bool(entry.get("unignited_window"))
    if not unignited and now < resets + float(offset_seconds or 0):
        return False
    if entry.get("last_ignite_for") == resets:
        return False
    if entry.get("ignite_attempt_for") == resets:
        if (entry.get("ignite_failures") or 0) >= cfg.get("ignite_max_failures", 3):
            return False
        if now < (entry.get("ignite_next_retry_at") or 0):
            return False
    return not _quiet(now, cfg)

def do_ignite(kc, st, name, cfg, force=False, persist=True):
    """所有入口统一检查 ignite_enabled：关闭时手动 --force/面板点击也不触发。
    失败记退避（指数延长）与上限，同一窗口最多试 ignite_max_failures 次；
    尝试记录先落盘再发请求。点火成功后额度标待刷新（未知），不推算
    100%，但保留 last_ignite_for 防同一窗口重复点火。"""
    with _locked_or_acquire() as acquired:
        if acquired:
            _reload_state(st)
            ensure_no_pending()
        return _do_ignite_locked(kc, st, name, cfg, force)

def _do_ignite_locked(kc, st, name, cfg, force=False):
    cfg = validate_config_data({**DEFAULTS, **(cfg or {})})
    if not cfg.get("ignite_enabled"):
        print(f"[ignite] {name}: 点火已关闭（ignite_enabled=false），不触发")
        return False
    validate_name(name)
    entry = ledger(st, name)
    now = time.time()
    if _is_free_or_single_window(entry, now):
        print(f"[ignite] {name}: 单窗口/Free 账号无 5 小时窗口，无需点火")
        return False
    resets = entry.get("resets_at") if _is_num(entry.get("resets_at")) else None
    was_unignited = bool(entry.get("unignited_window"))
    same_window = entry.get("ignite_attempt_for") == resets
    if same_window and (entry.get("ignite_failures") or 0) >= cfg["ignite_max_failures"]:
        print(f"[ignite] {name}: 本窗口已失败 {entry['ignite_failures']} 次，停止重试")
        return False
    try:
        raw = kc.get(name)
        if raw is None:
            raise SwitcherError(f"账号 {name} 在 Keychain 里没有快照，点火跳过",
                                code="snapshot_missing")
        info = parse_auth(raw, f"账号 {name} 快照")
        if entry.get("account_id") and entry["account_id"] != info["account_id"]:
            raise IdentityError(f"账号 {name} 快照与台账 account_id 不一致，点火拒绝")
    except Exception as e:
        write_last_error("ignite", e)
        print(f"[ignite] {name}: {_safe_message('ignite', e)}")
        return False
    failures = (entry.get("ignite_failures") or 0) if same_window else 0
    entry["ignite_attempt_for"] = resets
    entry["ignite_failures"] = failures + 1
    backoff = cfg["ignite_backoff_seconds"] * (2 ** failures)
    entry["ignite_next_retry_at"] = now + backoff
    entry["account_id"] = info["account_id"]
    try:
        save_state(st)  # 先记尝试；落盘失败则不发请求
    except Exception as e:
        write_last_error("ignite_state", e)
        print(f"[ignite] {name}: 尝试记录落盘失败，不发请求（{_error_code(e)}）")
        return False
    try:
        if cfg.get("ignite_command"):
            env = {**os.environ, "CODEX_SWITCHER_ACCOUNT": name}
            run_config_command(cfg["ignite_command"], env, timeout=120, stage="ignite")
        else:
            ignite_request(raw, cfg.get("ignite_model", ""))
    except Exception as e:
        write_last_error("ignite", e)
        print(f"[ignite] {name}: 失败（{_error_code(e)}，第 {failures + 1} 次，"
              f"{int(backoff // 60)} 分钟后才可重试）")
        try: save_state(st)
        except Exception: pass  # 尝试记录已先落盘，不会立刻重复
        return False
    if resets is not None and (time.time() >= resets or was_unignited):
        entry["last_ignite_for"] = resets  # 提前 force 不占用重置后的点火名额
    entry["unignited_window"] = False
    entry["ignite_failures"] = 0
    entry["ignite_next_retry_at"] = None
    entry["remaining_percent"] = None      # 待刷新：未知，不推算 100%
    entry["quota_pending_refresh"] = True
    entry["updated_at"] = time.time()
    try:
        save_state(st)
    except Exception as e:
        # 请求已成功但落盘失败：保留尝试计数与退避，防立刻重复点火
        entry["ignite_failures"] = failures + 1
        entry["ignite_next_retry_at"] = time.time() + backoff
        write_last_error("ignite_state_commit", e)
        print(f"[ignite] {name}: 请求已发出但台账落盘失败，需人工核对"
              f"（{_error_code(e)}）；退避期内不会重复点火")
        return False
    clear_last_error(codes={"ignite_failed_event", "ignite_no_completed",
                            "snapshot_missing"}, stages={"ignite"})
    _append_history({"ts": time.time(), "kind": "ignite", "account": name})
    print(f"[ignite] {name}: 已点火，额度待刷新（未知，不推算满额）")
    return True

# ---------- 切换事务 ----------
def write_auth(raw):
    """独占创建 0600 随机临时文件写明文凭证，原子替换 auth.json；
    正常/异常路径清理临时文件（硬中断残留边界见模块 docstring）。"""
    CODEX_HOME.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(CODEX_HOME), prefix=".auth.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, _auth_path())
        _fsync_dir(CODEX_HOME)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def _read_auth():
    """锁内重读登录文件，返回 (存在, 字节或 None)。"""
    p = _auth_path()
    if not p.exists():
        return False, None
    return True, p.read_bytes()

def _mark_unconfirmed(st, e, stage="identity"):
    """身份无法确认：台账标未确认并写 last_error，面板不再显示已确认当前号。"""
    st["current_confirmed"] = False
    try:
        save_state(st)
    except Exception:
        pass  # last_error 仍会让面板显示未确认/需人工恢复
    write_last_error(stage, e)

def _restore_original(had_auth, original_raw, target_raw):
    """只恢复本次原件：恢复前确认登录文件仍是本次写入的目标字节，
    已被外部改写则拒绝覆盖并抛 ManualRecoveryError。"""
    exists, now_raw = _read_auth()
    if not exists or now_raw != target_raw:
        raise ManualRecoveryError(
            "需人工恢复：登录文件已被外部改写或消失，拒绝覆盖；"
            "pending 已保留，后续写入已停止")
    if had_auth:
        write_auth(original_raw)
        exists2, back = _read_auth()
        if not exists2 or back != original_raw:
            raise ManualRecoveryError("需人工恢复：恢复原件后回读不一致，pending 已保留")
    else:
        _auth_path().unlink()
        _fsync_dir(CODEX_HOME)
        if _auth_path().exists():
            raise ManualRecoveryError("需人工恢复：清理本次写入后文件仍存在，pending 已保留")

def switch_to(kc, st, name, persist=True):
    """切换事务（persist 参数保留兼容，台账一律落盘才算成功）。
    身份不明禁止写入：现有登录、台账当前号快照、目标快照三者任一
    凭证模式/身份不明确即拒绝；同名/同身份重复切换为无操作但回存
    最新凭证并确认当前号。失败回滚只恢复本次原件；恢复失败/外部
    改写保留 pending 并抛 ManualRecoveryError（需人工恢复）。"""
    with _locked_or_acquire() as acquired:
        if acquired:
            _reload_state(st)
            ensure_no_pending()
        return _switch_locked(kc, st, name)

def _switch_locked(kc, st, name, manual=False):
    validate_name(name)
    prev_state = copy.deepcopy(st)
    try:
        target_raw = kc.get(name)
        if target_raw is None:
            raise SwitcherError(f"账号 {name} 在 Keychain 里没有快照",
                                code="snapshot_missing")
        target_info = parse_auth(target_raw, f"账号 {name} 快照")
        target_entry = (st.get("accounts") or {}).get(name) or {}
        if target_entry.get("account_id") and \
                target_entry["account_id"] != target_info["account_id"]:
            raise IdentityError(f"账号 {name} 快照与台账 account_id 不一致，禁止切换")
        had_auth, original_raw = _read_auth()  # 锁内重读登录文件
        prev_current = st.get("current")
        same_identity = False
        current_info = None
        if had_auth:
            current_info = parse_auth(original_raw, "当前登录文件")
            if not prev_current:
                raise IdentityError("台账没有当前号，无法确认现有登录身份，禁止切换；"
                                    "先 add 登记当前登录")
            saved = kc.get(prev_current)
            if saved is None:
                raise IdentityError(f"台账当前号 {prev_current} 快照缺失，"
                                    f"现有登录身份无法确认，禁止切换；先 add 登记当前登录")
            saved_info = parse_auth(saved, f"台账当前号 {prev_current} 快照")
            if saved_info["account_id"] != current_info["account_id"]:
                raise IdentityError(
                    f"当前登录身份无法确认（台账当前号 {prev_current}，可能在工具外"
                    f"换过号），禁止切换；先 add 登记当前登录")
            cur_entry = (st.get("accounts") or {}).get(prev_current) or {}
            if cur_entry.get("account_id") and \
                    cur_entry["account_id"] != current_info["account_id"]:
                raise IdentityError("台账当前号 account_id 与现有登录不一致，禁止切换")
            same_identity = target_info["account_id"] == current_info["account_id"]
        elif prev_current:
            raise IdentityError("台账有当前号但登录文件缺失，现有登录未确认，"
                                "禁止切换；先登录后 add 登记，或 recover 人工确认")
    except IdentityError as e:
        _mark_unconfirmed(st, e, stage="switch")
        raise
    except Exception as e:
        write_last_error("switch", e)
        raise

    _write_pending("switch", prev_current, name, had_auth, original_raw, target_raw)
    committed = False
    try:
        if had_auth:
            verified_set(kc, "__backup__", original_raw)  # 备份回读校验
            if same_identity:
                verified_set(kc, name, original_raw)      # 回存最新凭证
                if prev_current != name:
                    verified_set(kc, prev_current, original_raw)
            else:
                verified_set(kc, prev_current, original_raw)
            exists, now_raw = _read_auth()
            if not exists or now_raw != original_raw:
                raise ManualRecoveryError(
                    "需人工恢复：切换前登录文件已被外部改写，已停止写入，pending 已保留")
        if same_identity:
            entry = ledger(st, name)
            entry["account_id"] = target_info["account_id"]
            if prev_current and prev_current != name:
                ledger(st, prev_current)["account_id"] = current_info["account_id"]
            st["current"] = name
            st["current_confirmed"] = True
            if not _is_num(st.get("current_since")):
                st["current_since"] = time.time()
            save_state(st)
            committed = True
            _clear_pending()
            clear_last_error(codes={"identity_unconfirmed", "manual_recovery",
                                    "snapshot_missing"})
            print(f"[switch] {name} 已是当前登录，已回存最新凭证并确认")
            return
        write_auth(target_raw)
        exists, back = _read_auth()
        if not exists or back != target_raw or \
                account_identity(back) != target_info["account_id"]:
            raise ManualRecoveryError(
                "需人工恢复：写入后回读与目标不一致（可能被外部改写），"
                "拒绝覆盖恢复，pending 已保留，后续写入已停止")
        entry = ledger(st, name)
        entry["account_id"] = target_info["account_id"]
        entry["auth_invalid_at"] = None
        entry["auth_invalid_reason"] = None
        if prev_current:
            ledger(st, prev_current)["account_id"] = current_info["account_id"]
        now = time.time()
        st["current"] = name
        st["current_confirmed"] = True
        st["current_since"] = now
        st["last_switch_at"] = now
        if manual:
            try:
                _th = config().get("threshold_percent", 5)
            except Exception:
                _th = 5
            _rt, _ = effective_usable(entry, now)
            st["manual_hold_low_account"] = name if (_rt is not None and _rt <= _th) else None
        else:
            st["manual_hold_low_account"] = None
        save_state(st)          # 台账落盘成功才算切换成功
        committed = True
        _clear_pending()
    except ManualRecoveryError as e:
        st.clear(); st.update(copy.deepcopy(prev_state))
        st["current_confirmed"] = False
        write_last_error("switch", e)
        raise
    except Exception as e:
        if committed:
            # 台账已提交但 pending 清理失败：不回滚已一致的登录/台账，
            # 保留 pending 转人工恢复（recover 确认即可解除）
            me = ManualRecoveryError(
                "需人工恢复：切换已提交但 pending 清理失败，后续写入已停止")
            write_last_error("switch", me)
            raise me from e
        # 回滚：只恢复本次原件；原本无 auth.json 只清理本次写入
        try:
            exists, now_raw = _read_auth()
            if had_auth and exists and now_raw == original_raw:
                pass  # 登录文件未被改动，无需恢复
            elif not had_auth and not exists:
                pass  # 本次写入未落地/已清理
            elif exists and now_raw == target_raw:
                _restore_original(had_auth, original_raw, target_raw)
            else:
                raise ManualRecoveryError(
                    "需人工恢复：登录文件已被外部改写，拒绝覆盖恢复，"
                    "pending 已保留，后续写入已停止")
            # 台账若已实际落盘为目标号（提交后报错），须一并回滚台账
            if _state_path().exists():
                disk = load_state()
                if disk.get("current") == name and prev_state.get("current") != name:
                    save_state(copy.deepcopy(prev_state))
        except ManualRecoveryError as me:
            st.clear(); st.update(copy.deepcopy(prev_state))
            st["current_confirmed"] = False
            write_last_error("switch", me)
            raise me from e
        except Exception as re_:
            st.clear(); st.update(copy.deepcopy(prev_state))
            st["current_confirmed"] = False
            me = ManualRecoveryError(
                f"需人工恢复：切换失败且恢复原件/台账失败（{_error_code(re_)}），"
                f"pending 已保留，后续写入已停止")
            write_last_error("switch", me)
            raise me from e
        st.clear(); st.update(copy.deepcopy(prev_state))
        try:
            _clear_pending()
        except Exception as ce:
            st["current_confirmed"] = False
            me = ManualRecoveryError("需人工恢复：已恢复原件但 pending 清理失败，"
                                     "后续写入已停止")
            write_last_error("switch", me)
            raise me from ce
        write_last_error("switch", e)
        raise
    clear_last_error(codes={"identity_unconfirmed", "manual_recovery",
                            "snapshot_missing"})
    _append_history({
        "ts": now,
        "kind": "switch",
        "from": prev_current,
        "to": name,
        "current": name,
        "accounts": _history_accounts_snapshot(st, now),
    })
    print(f"[switch] 已切换到 {name}")

# ---------- 登记 / 人工恢复 ----------
def _add_locked(kc, st, name, plan="", force_rebind=False):
    validate_name(name)
    cfg = config()  # 配置类型错误在任何写入前停
    had_auth, raw = _read_auth()
    if not had_auth:
        raise IdentityError(f"找不到 {_auth_path()}，先用 Codex 登录该账号")
    info = parse_auth(raw, "当前登录文件")
    old = kc.get(name)  # 缺失返回 None；访问/解码失败抛错，不覆盖
    rebind = False
    if old is not None:
        old_id = account_identity(old)
        if old_id != info["account_id"]:
            rebind = True
            if not force_rebind:
                raise IdentityError(
                    f"账号 {name} 已绑定另一个账号（或旧快照身份不明确），"
                    f"重绑须显式确认：add {name} --force-rebind；"
                    f"未确认前不覆盖快照、不清额度")
    prev_state = copy.deepcopy(st)
    prev_current = st.get("current")
    _write_pending("add", prev_current, name, True, raw, raw)
    committed = False
    try:
        verified_set(kc, name, raw)
        exists, now_raw = _read_auth()
        if not exists or now_raw != raw:
            raise ManualRecoveryError(
                "需人工恢复：登记期间登录文件被外部改写，pending 已保留")
        entry = ledger(st, name)
        if rebind:
            clear_quota(entry)          # 清空旧额度窗口记录
            if not plan:
                entry.pop("plan", None)  # 旧套餐标注一并失效
        entry["account_id"] = info["account_id"]
        entry["auth_invalid_at"] = None
        entry["auth_invalid_reason"] = None
        if plan:
            entry["plan"] = plan.lower()
        st["current"] = name
        st["current_confirmed"] = True
        if prev_current != name or not _is_num(st.get("current_since")):
            st["current_since"] = time.time()
        save_state(st)
        committed = True
        _clear_pending()
    except ManualRecoveryError as e:
        st.clear(); st.update(copy.deepcopy(prev_state))
        st["current_confirmed"] = False
        write_last_error("add", e)
        raise
    except Exception as e:
        if committed:
            me = ManualRecoveryError(
                "需人工恢复：登记已提交但 pending 清理失败，后续写入已停止")
            write_last_error("add", me)
            raise me from e
        # 回滚快照与台账；回滚失败转人工恢复
        try:
            exists, now_raw = _read_auth()
            if not exists or now_raw != raw:
                raise ManualRecoveryError(
                    "需人工恢复：登记失败且登录文件已被外部改写，pending 已保留")
            if old is not None:
                verified_set(kc, name, old)
            else:
                kc.delete(name)
            if _state_path().exists():
                disk = load_state()
                if disk.get("current") == name and prev_state.get("current") != name:
                    save_state(copy.deepcopy(prev_state))
        except ManualRecoveryError as me:
            st.clear(); st.update(copy.deepcopy(prev_state))
            st["current_confirmed"] = False
            write_last_error("add", me)
            raise me from e
        except Exception as re_:
            st.clear(); st.update(copy.deepcopy(prev_state))
            st["current_confirmed"] = False
            me = ManualRecoveryError(
                f"需人工恢复：登记失败且快照回滚失败（{_error_code(re_)}），"
                f"pending 已保留，后续写入已停止")
            write_last_error("add", me)
            raise me from re_
        st.clear(); st.update(copy.deepcopy(prev_state))
        _clear_pending()
        write_last_error("add", e)
        raise
    clear_last_error(codes={"identity_unconfirmed", "manual_recovery"})
    print(f"已保存账号 {name}（快照在 Keychain，当前号已确认，额度待刷新）")

def _recover_locked(kc, st, args):
    """人工恢复：核对当前登录与指定账号快照一致后确认当前号并清 pending。
    --register 把当前登录登记为该名（重绑仍须 --force-rebind）；
    --clear-no-login 在确认无登录文件时清当前号。"""
    if getattr(args, "clear_no_login", False):
        if _auth_path().exists():
            raise IdentityError("登录文件仍存在，不能 --clear-no-login；"
                                "请用 recover <当前账号名> 确认")
        st["current"] = None
        st["current_confirmed"] = False
        st["current_since"] = None
        save_state(st)
        try:
            _clear_pending()
        except Exception as e:
            raise ManualRecoveryError(
                "需人工恢复：已确认无登录但 pending 清理失败") from e
        clear_last_error(codes={"identity_unconfirmed", "manual_recovery"})
        print("[recover] 已确认无登录，当前号已清，pending 已解除")
        return
    name = args.name
    if not name:
        raise ValidationError("recover 需要账号名，或 --clear-no-login")
    validate_name(name)
    had_auth, raw = _read_auth()
    if not had_auth:
        raise IdentityError("无登录文件，无法确认当前号；确认无登录可用 "
                            "recover --clear-no-login")
    info = parse_auth(raw, "当前登录文件")
    old = kc.get(name)
    if getattr(args, "register", False):
        if old is not None and account_identity(old) != info["account_id"] and \
                not getattr(args, "force_rebind", False):
            raise IdentityError(f"账号 {name} 已绑定另一个账号，"
                                f"重绑须 recover {name} --register --force-rebind")
        rebind = old is not None and account_identity(old) != info["account_id"]
        verified_set(kc, name, raw)
        exists, now_raw = _read_auth()
        if not exists or now_raw != raw:
            raise ManualRecoveryError("需人工恢复：恢复期间登录文件被外部改写，"
                                      "pending 已保留")
        entry = ledger(st, name)
        if rebind:
            clear_quota(entry)
            entry.pop("plan", None)
    else:
        if old is None:
            raise IdentityError(f"账号 {name} 无快照，无法确认；"
                                f"确认当前登录就是该号可用 recover {name} --register")
        saved_info = parse_auth(old, f"账号 {name} 快照")
        if saved_info["account_id"] != info["account_id"]:
            raise IdentityError(f"当前登录与账号 {name} 快照不一致，拒绝确认，"
                                f"pending 已保留；请核对实际登录账号")
        entry = ledger(st, name)
        if entry.get("account_id") and entry["account_id"] != info["account_id"]:
            raise IdentityError(f"台账 account_id 与当前登录不一致，拒绝确认")
    entry["account_id"] = info["account_id"]
    st["current"] = name
    st["current_confirmed"] = True
    st["current_since"] = time.time()
    save_state(st)
    try:
        _clear_pending()
    except Exception as e:
        raise ManualRecoveryError(
            "需人工恢复：已确认当前号但 pending 清理失败") from e
    clear_last_error(codes={"identity_unconfirmed", "manual_recovery"})
    print(f"[recover] 已确认当前号 {name}，pending 已解除，额度待刷新")

# ---------- 命令 ----------
def _fmt_remaining(r):
    return "未知/待刷新" if r is None else f"{r:.1f}%"

def _current_display(st):
    if read_pending() is not None:
        return f"需人工恢复（台账记录 {st.get('current') or '无'}，未确认）"
    cur = st.get("current")
    if not cur:
        return "(未登记/未确认)"
    if st.get("current_confirmed") is not True:
        return f"{cur}（未确认）"
    return cur

def cmd_add(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        _add_locked(kc, st, args.name, plan=getattr(args, "plan", "") or "",
                    force_rebind=getattr(args, "force_rebind", False))

def cmd_recover(kc, st, args):
    with process_lock():
        _reload_state(st)
        _recover_locked(kc, st, args)  # recover 是解除 pending 的唯一入口

def cmd_list(kc, st, args):
    pending = read_pending() is not None
    confirmed = st.get("current_confirmed") is True and not pending
    for n, e in st.get("accounts", {}).items():
        mark = "*" if n == st.get("current") and confirmed else \
               "?" if n == st.get("current") else " "
        r = effective_remaining(e)
        resets = (datetime.fromtimestamp(e["resets_at"]).strftime("%m-%d %H:%M")
                  if _is_num(e.get("resets_at")) else "-")
        print(f"{mark} {n:20s} 5h剩余 {_fmt_remaining(r):>10s}  重置 {resets}")
    if pending:
        print("⚠ 需人工恢复：存在未完成记录，当前号未确认，后续写入已停止")
    elif st.get("current") and not confirmed:
        print("⚠ 当前号未确认（旧台账或身份待核实），watch/switch/add 后确认")

def cmd_status(kc, st, args):
    cfg = config()
    cur = st.get("current")
    print("当前账号:", _current_display(st))
    verified_id = None
    if cur and read_pending() is None:
        had_auth, raw = _read_auth()
        saved = None
        try:
            saved = kc.get(cur)
        except Exception as e:
            print(f"身份核实失败（{_error_code(e)}），当前号未确认")
        if had_auth and saved is not None and \
                account_identity(raw) and \
                account_identity(raw) == account_identity(saved):
            verified_id = account_identity(raw)
    if verified_id:
        q = latest_session_quota(expected_account_id=verified_id,
                                 current_since=st.get("current_since"))
        if q and (q.get("five") or q.get("week")):
            tag = "" if quota_is_fresh(q, cfg) else "（已过期，不用于自动切换）"
            if q.get("five"):
                f = q["five"]
                print(f"最新可归属会话额度: 5h剩余 {f['remaining_percent']:.1f}%{tag}"
                      + (f"，重置 {datetime.fromtimestamp(f['resets_at']):%m-%d %H:%M}"
                         if f["resets_at"] else "，重置时间未知"))
            if q.get("week"):
                print(f"周窗口剩余 {q['week']['remaining_percent']:.1f}%{tag}")
        else:
            print("无可归属的新鲜会话额度（未知/待刷新；旧样本/无事件时间样本已丢弃）")
    else:
        print("当前登录未确认，不显示会话额度为当前号额度（未知/待刷新）")
    err = read_last_error()
    if err:
        print(f"最近失败: [{err['stage']}/{err['code']}] {err['message']}")
    cmd_list(kc, st, args)

def cmd_switch(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        _switch_locked(kc, st, args.name, manual=True)

def _soonest_exhausted_reset(accounts_map, now, threshold):
    best_name = None
    best_ts = None
    for n, e in (accounts_map or {}).items():
        if not isinstance(e, dict):
            continue
        r, _ = effective_usable(e, now)
        if r is None or r > threshold:
            continue
        ts = e.get("resets_at") if _is_num(e.get("resets_at")) else e.get("weekly_resets_at")
        if _is_num(ts) and ts > now:
            if best_ts is None or ts < best_ts:
                best_ts = float(ts)
                best_name = n
    return best_name, best_ts

def cmd_switch_best(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        cfg = config()
        cur = st.get("current")
        best = pick_best(st, exclude=cur, threshold=cfg["threshold_percent"],
                         allow_free_fallback=bool(cfg.get("allow_free_fallback", False)),
                         strategy=cfg.get("rotation_strategy", "balanced"))
        if not best:
            raise SwitcherError("当前没有高于切换阈值的可用备用号",
                                code="no_available_candidate")
        import io as _io
        from contextlib import redirect_stdout as _redirect_stdout
        buf = _io.StringIO()
        with _redirect_stdout(buf):
            _switch_locked(kc, st, best, manual=False)
        print(json.dumps({"ok": True, "switched_to": best,
                          "message": buf.getvalue().strip()}, ensure_ascii=False))

def _should_run_online_quota(st, cfg, now=None, force=False):
    """低频在线查额冷却判定：手动 force、冷却期满、或存在点火待刷新/过重置未刷账号时放行。"""
    if force:
        return True
    now = now if now is not None else time.time()
    interval = int(cfg.get("online_quota_interval_seconds", 300) or 300)
    last_oq = st.get("last_online_quota_at")
    if not _is_num(last_oq) or now - float(last_oq) >= interval:
        return True
    for e in (st.get("accounts") or {}).values():
        if not isinstance(e, dict) or _is_free_or_single_window(e, now):
            continue
        if e.get("quota_pending_refresh"):
            return True
        res = e.get("resets_at")
        obs = e.get("five_observed_at")
        if _is_num(res) and now >= float(res) and (not _is_num(obs) or float(obs) < float(res)):
            return True
    return False

def _append_history_if_stale(st, now, min_gap=180):
    try:
        hp = _history_path()
        if hp.exists():
            with hp.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 4096))
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
            if lines:
                last_obj = json.loads(lines[-1])
                if isinstance(last_obj, dict) and _is_num(last_obj.get("ts")):
                    if now - float(last_obj["ts"]) < min_gap:
                        return
    except Exception:
        pass
    _append_history({
        "ts": now,
        "kind": "watch",
        "current": st.get("current"),
        "accounts": _history_accounts_snapshot(st, now),
    })

def cmd_refresh_current(args):
    """高频轻量刷新当前活跃号（免 Keychain、不走内部 wham/usage 接口）。"""
    try:
        with process_lock():
            if read_pending() is not None:
                print(json.dumps({"ok": True, "updated": False, "skipped": "pending"}, ensure_ascii=False))
                return
            st = load_state()
            cfg = config()
            cur = st.get("current")
            if not cur or st.get("current_confirmed") is not True:
                print(json.dumps({"ok": True, "updated": False, "skipped": "unconfirmed"}, ensure_ascii=False))
                return
            had_auth, raw = _read_auth()
            if not had_auth:
                print(json.dumps({"ok": True, "updated": False, "skipped": "no_auth"}, ensure_ascii=False))
                return
            try:
                info = parse_auth(raw, "当前登录文件")
            except Exception:
                print(json.dumps({"ok": True, "updated": False, "skipped": "invalid_auth"}, ensure_ascii=False))
                return
            entry = ledger(st, cur)
            expected_id = entry.get("account_id")
            if not expected_id or expected_id != info["account_id"]:
                print(json.dumps({"ok": True, "updated": False, "skipped": "identity_mismatch"}, ensure_ascii=False))
                return
            updated = False
            source = None
            if cfg.get("cli_quota", True):
                cq = fetch_cli_quota(expected_id, raw=raw)
                if cq and apply_quota(entry, cq, expected_account_id=expected_id, direct_attribution=True):
                    updated = True
                    source = "codex-cli"
            if not updated:
                q = latest_session_quota(expected_account_id=expected_id,
                                         current_since=st.get("current_since"))
                if q and quota_is_fresh(q, cfg):
                    q_tagged = dict(q)
                    q_tagged["source"] = "session"
                    if apply_quota(entry, q_tagged,
                                   expected_account_id=expected_id,
                                   current_since=st.get("current_since"),
                                   max_age=cfg["quota_max_age_seconds"],
                                   require_fresh=True, identity_verified=True):
                        updated = True
                        source = "session"
            now_ts = time.time()
            if updated:
                save_state(st)
                _append_history_if_stale(st, now_ts, min_gap=180)
            rem, _ = effective_usable(entry, now_ts)
            threshold = cfg.get("threshold_percent", 5)
            needs_auto = bool(
                rem is not None and
                rem <= threshold and
                cfg.get("auto_switch_enabled", True) and
                st.get("manual_hold_low_account") != cur
            )
            print(json.dumps({
                "ok": True,
                "updated": updated,
                "account": cur,
                "source": source,
                "remaining_percent": rem,
                "needs_auto_switch": needs_auto,
            }, ensure_ascii=False))
    except LockBusyError:
        print(json.dumps({"ok": True, "updated": False, "skipped": "lock_busy"}, ensure_ascii=False))

def cmd_watch(kc, st, args):
    """launchd 每 5 分钟调用：锁内重读 -> 身份核对 -> 可归属新鲜额度才
    判低额 -> 自动切 -> 点火。无新鲜可归属额度绝不按历史记录切换；
    身份无法确认时标未确认并停止本轮全部写入（last_error 除外）。"""
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        cfg = config()
        now_watch = time.time()
        threshold = cfg["threshold_percent"]
        notify_on = bool(cfg.get("notify_on_events", True))
        was_exhausted = {}
        for n, e in (st.get("accounts") or {}).items():
            if not isinstance(e, dict):
                continue
            r_b, _ = effective_usable(e, now_watch)
            res_b = e.get("resets_at")
            was_exhausted[n] = bool(
                (r_b is not None and r_b <= threshold) or
                (_is_num(res_b) and now_watch >= res_b)
            )
        cur = st.get("current")
        had_auth, raw = _read_auth()
        if had_auth and not cur:
            e = IdentityError("有登录文件但台账无当前号，现有登录未确认，"
                              "本轮不刷额度、不自动切换、不点火；先 add 登记")
            _mark_unconfirmed(st, e, stage="watch")
            print(f"[watch] {e}")
            return
        if cur and not had_auth:
            e = IdentityError("台账有当前号但无登录文件，当前号未确认，"
                              "本轮不自动切换、不点火")
            _mark_unconfirmed(st, e, stage="watch")
            print(f"[watch] {e}")
            return
        verified_id = None
        if cur:
            try:
                info = parse_auth(raw, "当前登录文件")
                saved = kc.get(cur)
                if saved is None:
                    raise IdentityError(f"台账当前号 {cur} 快照缺失，身份无法确认")
                saved_info = parse_auth(saved, f"台账当前号 {cur} 快照")
                if saved_info["account_id"] != info["account_id"]:
                    raise IdentityError(f"当前登录与台账当前号 {cur} 不一致，"
                                        f"可能在工具外换过号")
                entry = ledger(st, cur)
                if entry.get("account_id") and \
                        entry["account_id"] != info["account_id"]:
                    raise IdentityError("台账 account_id 与当前登录不一致")
                verified_id = info["account_id"]
                entry["account_id"] = verified_id
                st["current_confirmed"] = True
                if not _is_num(st.get("current_since")):
                    # 旧台账首次核实：确认时刻为现在，此前样本一律不归属
                    st["current_since"] = time.time()
            except Exception as e:
                _mark_unconfirmed(st, e, stage="watch")
                print(f"[watch] {_safe_message('watch', e)}；"
                      f"本轮不刷额度、不自动切换、不点火；先 add 登记当前登录")
                return
        fresh_current = False
        if cur and verified_id:
            if cfg.get("cli_quota", True):
                cq = fetch_cli_quota(verified_id, raw=raw)
                if cq and apply_quota(
                        ledger(st, cur), cq,
                        expected_account_id=verified_id,
                        direct_attribution=True):
                    if cq.get("five") or (cq.get("week") and _is_single_window_entry(ledger(st, cur))):
                        fresh_current = True
            if not fresh_current:
                q = latest_session_quota(expected_account_id=verified_id,
                                         current_since=st.get("current_since"))
                if q and quota_is_fresh(q, cfg):
                    q_tagged = dict(q)
                    q_tagged["source"] = "session"
                    if apply_quota(ledger(st, cur), q_tagged,
                                   expected_account_id=verified_id,
                                   current_since=st.get("current_since"),
                                   max_age=cfg["quota_max_age_seconds"],
                                   require_fresh=True, identity_verified=True):
                        fresh_current = bool(q.get("five"))
                elif q:
                    print("[watch] 会话额度已过期，本轮不按历史记录自动切换")
                else:
                    print("[watch] 无可归属会话额度（未知/待刷新），本轮不自动切换")
        # 先执行到期点火，再跑 online_quota，避免在线接口提前把过期 resets_at
        # 滑动覆盖成 now+5h 导致永远判定为未到期。
        ignited_now = set()
        if cfg.get("ignite_enabled"):
            offsets = _multi_window_offsets(st, cfg)
            for n in list(st.get("accounts", {})):
                if ignite_due(ledger(st, n), cfg=cfg, offset_seconds=offsets.get(n, 0)):
                    if _do_ignite_locked(kc, st, n, cfg):
                        ignited_now.add(n)
        if cfg.get("online_quota"):
            force_oq = bool(getattr(args, "force_online", False))
            if _should_run_online_quota(st, cfg, now=time.time(), force=force_oq):
                online_succeeded = 0
                online_had_error = False
                for n in list(st.get("accounts", {})):
                    try:
                        raw_n = kc.get(n)
                        if raw_n is None:
                            continue
                        oq = fetch_online_quota(raw_n)
                        if oq and apply_quota(
                                ledger(st, n), oq,
                                expected_account_id=oq.get("account_id"),
                                direct_attribution=True):
                            online_succeeded += 1
                            ledger(st, n)["auth_invalid_at"] = None
                            ledger(st, n)["auth_invalid_reason"] = None
                            if n == cur and (oq.get("five") or (oq.get("week") and _is_single_window_entry(ledger(st, n)))):
                                fresh_current = True
                    except urllib.error.HTTPError as e:
                        if e.code in (401, 403):
                            ent = ledger(st, n)
                            ent["auth_invalid_at"] = time.time()
                            ent["auth_invalid_reason"] = f"HTTP {e.code} 凭证已失效，请重新登录并登记"
                            print(f"[quota] {n}: 凭证失效（HTTP {e.code}），已标记需重新登记")
                        else:
                            online_had_error = True
                            write_last_error("quota", e)
                            print(f"[quota] {n}: 在线查询失败（{_error_code(e)}）")
                    except Exception as e:
                        online_had_error = True
                        write_last_error("quota", e)
                        print(f"[quota] {n}: 在线查询失败（{_error_code(e)}）")
                if online_succeeded > 0 and not online_had_error:
                    clear_last_error(stages={"quota"})
                st["last_online_quota_at"] = time.time()
            elif ignited_now:
                for n in ignited_now:
                    try:
                        raw_n = kc.get(n)
                        if raw_n is None:
                            continue
                        oq = fetch_online_quota(raw_n)
                        if oq and apply_quota(
                                ledger(st, n), oq,
                                expected_account_id=oq.get("account_id"),
                                direct_attribution=True):
                            if n == cur and (oq.get("five") or (oq.get("week") and _is_single_window_entry(ledger(st, n)))):
                                fresh_current = True
                    except Exception as e:
                        write_last_error("quota", e)
                        print(f"[quota] {n}: 点火后刷新失败（{_error_code(e)}）")
            else:
                print("[quota] 备用号在线查额冷却中，本轮跳过")
        elif fresh_current:
            clear_last_error(stages={"quota"})
        if notify_on and cfg.get("notify_on_recovery", True):
            now_after = time.time()
            for n, e in (st.get("accounts") or {}).items():
                if not was_exhausted.get(n) or not isinstance(e, dict):
                    continue
                r_a, _ = effective_usable(e, now_after)
                if r_a is not None and r_a > threshold:
                    marker = e.get("resets_at") if _is_num(e.get("resets_at")) else e.get("weekly_resets_at")
                    if _is_num(marker) and e.get("last_recovery_notified_for") != marker:
                        notify("Codex 账号已恢复", f"{n} 额度已恢复（{r_a:.0f}%）",
                               kind="recovery", account=n)
                        e["last_recovery_notified_for"] = float(marker)
        if cur and fresh_current:
            r, _is_sw = effective_usable(ledger(st, cur))
            if r is not None and r > threshold and st.get("manual_hold_low_account") == cur:
                st["manual_hold_low_account"] = None
            if r is not None and r <= threshold:
                if not cfg.get("auto_switch_enabled", True):
                    print("[watch] 自动切号已关闭（auto_switch_enabled=false），仅刷新额度")
                elif st.get("manual_hold_low_account") == cur:
                    print(f"[watch] {cur} 为手动切入的低额账号，保持不自动切走（恢复高于阈值后自动解除）")
                else:
                    best = pick_best(st, exclude=cur, threshold=threshold,
                                     allow_free_fallback=bool(cfg.get("allow_free_fallback", False)),
                                     strategy=cfg.get("rotation_strategy", "balanced"))
                    if best:
                        print(f"[watch] {cur} 剩余 {r:.1f}%，自动切到 {best}")
                        try:
                            _switch_locked(kc, st, best, manual=False)
                        except ManualRecoveryError:
                            raise
                        except Exception as e:
                            print(f"[watch] 自动切换失败并已回滚: {_safe_message('switch', e)}")
                            try: save_state(st)
                            except Exception: pass
                            return
                        if cfg.get("auto_resume"):
                            try:
                                auto_resume(cfg, best)
                            except Exception as e:
                                write_last_error("resume", e)
                                print(f"[resume] 失败（{_error_code(e)}）")
                                if notify_on and cfg.get("notify_on_switch", True):
                                    notify("Codex 已切换", f"已切到 {best}，续跑失败请手动继续",
                                           kind="switch_resume", account=best,
                                           resume_message=cfg.get("resume_message", "继续"),
                                           app_name=cfg.get("codex_app_name", "Codex"))
                        elif cfg.get("restart_app"):
                            try:
                                restart_desktop(cfg.get("codex_app_name", "Codex"))
                            except Exception as e:
                                write_last_error("restart", e)
                                print(f"[restart] 失败（{_error_code(e)}）")
                            if notify_on and cfg.get("notify_on_switch", True):
                                notify("Codex 已自动切换", f"已从 {cur} 自动切到 {best}",
                                       kind="switch", account=best,
                                       app_name=cfg.get("codex_app_name", "Codex"))
                        elif notify_on and cfg.get("notify_on_switch", True):
                            notify("Codex 已自动切换", f"已从 {cur} 自动切到 {best}",
                                   kind="switch", account=best,
                                   app_name=cfg.get("codex_app_name", "Codex"))
                    else:
                        print(f"[watch] {cur} 剩余 {r:.1f}%，无已知额度高于阈值的可用备用号"
                              f"（未知/待刷新不选）")
                        if notify_on and cfg.get("notify_on_exhausted", True):
                            sr_name, sr_ts = _soonest_exhausted_reset(st.get("accounts"), time.time(), threshold)
                            hint = (f"；最快恢复：{sr_name} {_fmt_reset_text(sr_ts, time.time())}"
                                    if sr_name and sr_ts else "")
                            notify("Codex 账号池已耗尽", f"当前 {cur} 仅剩 {r:.0f}%，暂无可用备用号{hint}",
                                   kind="exhausted", account=cur)
        if cfg.get("ignite_enabled"):
            offsets = _multi_window_offsets(st, cfg)
            for n in list(st.get("accounts", {})):
                ent_n = ledger(st, n)
                if n in ignited_now or not ent_n.get("unignited_window"):
                    continue
                if ignite_due(ent_n, cfg=cfg, offset_seconds=offsets.get(n, 0)):
                    if _do_ignite_locked(kc, st, n, cfg) and cfg.get("online_quota"):
                        try:
                            raw_n = kc.get(n)
                            if raw_n is not None:
                                oq = fetch_online_quota(raw_n)
                                if oq:
                                    apply_quota(
                                        ledger(st, n), oq,
                                        expected_account_id=oq.get("account_id"),
                                        direct_attribution=True)
                        except Exception as e:
                            write_last_error("quota", e)
                            print(f"[quota] {n}: 滑动窗口点火后刷新失败（{_error_code(e)}）")
        if notify_on:
            pre_mins = int(cfg.get("pre_reset_notify_minutes") or 0)
            if pre_mins > 0:
                now_pre = time.time()
                for n, e in (st.get("accounts") or {}).items():
                    if not isinstance(e, dict):
                        continue
                    r_p, _ = effective_usable(e, now_pre)
                    res_p = e.get("resets_at")
                    if (r_p is not None and r_p <= threshold and _is_num(res_p) and
                            now_pre < res_p <= now_pre + pre_mins * 60 and
                            e.get("last_prereset_notified_for") != float(res_p)):
                        mins_left = max(1, int((res_p - now_pre) // 60))
                        notify("Codex 账号即将重置", f"{n} 将在约 {mins_left} 分钟后重置恢复",
                               kind="prereset", account=n)
                        e["last_prereset_notified_for"] = float(res_p)
        try:
            save_state(st)
        except Exception as e:
            write_last_error("watch_state", e)
            raise
        now_snap = time.time()
        _append_history({
            "ts": now_snap,
            "kind": "watch",
            "current": st.get("current"),
            "accounts": _history_accounts_snapshot(st, now_snap),
        })
        if verified_id:
            clear_last_error(codes={"identity_unconfirmed", "lock_busy"})
        _trim_watch_log()

def cmd_ignite(kc, st, args):
    fail_on_error = bool(getattr(args, "fail_on_error", False))
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        cfg = config()
        if not cfg.get("ignite_enabled"):
            msg = ("[ignite] 点火已关闭（ignite_enabled=false），手动触发也不执行；"
                   "面板点火开关或改 config.json 可开启")
            if fail_on_error:
                print(msg, file=sys.stderr)
                sys.exit(2)
            print(msg)
            return
        names = [args.name] if args.name else list(st.get("accounts", {}))
        offsets = _multi_window_offsets(st, cfg)
        attempted = succeeded = failed = skipped = 0
        single_window_rejected = False
        capped_msg = None
        for n in names:
            entry = ledger(st, n)
            if args.force or ignite_due(entry, cfg=cfg, offset_seconds=offsets.get(n, 0)):
                if _is_free_or_single_window(entry):
                    failed += 1
                    single_window_rejected = True
                    print(f"[ignite] {n}: 单窗口/Free 账号无 5 小时窗口，无需点火")
                    continue
                resets_val = entry.get("resets_at") if _is_num(entry.get("resets_at")) else None
                fcount = int(entry.get("ignite_failures") or 0)
                if entry.get("ignite_attempt_for") == resets_val and fcount >= int(cfg.get("ignite_max_failures") or 3):
                    capped_msg = f"{n} 本窗口已达失败上限（{fcount} 次），请先点击「重置退避」后再试"
                attempted += 1
                if _do_ignite_locked(kc, st, n, cfg, force=args.force):
                    succeeded += 1
                else:
                    failed += 1
            else:
                skipped += 1
                print(f"[ignite] {n}: 未到期、深夜顺延或失败退避中")
        if fail_on_error and succeeded == 0:
            if single_window_rejected and attempted == 0:
                print("错误: 单窗口/Free 账号无 5 小时窗口，无需点火", file=sys.stderr)
                sys.exit(2)
            if capped_msg and failed == 1 and attempted == 1:
                print(f"错误: {capped_msg}", file=sys.stderr)
                sys.exit(2)
            if failed > 0:
                err = read_last_error()
                detail = err["message"] if err and err.get("message") else (capped_msg or "点火失败")
                print(f"错误: {detail}", file=sys.stderr)
                sys.exit(2)
            if skipped > 0:
                print("错误: 未触发点火（未到期、深夜静默或失败退避中）", file=sys.stderr)
                sys.exit(2)
            print("错误: 无可点火账号", file=sys.stderr)
            sys.exit(2)

def cmd_reset_ignite(kc, st, args):
    """清除指定账号（或全部账号）的点火失败计数与退避冷却。"""
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        accounts = st.get("accounts") or {}
        target = getattr(args, "name", None)
        if target:
            validate_name(target)
            if target not in accounts:
                raise SwitcherError(f"账号 {target} 不在台账中", code="account_not_found")
            names = [target]
        else:
            names = list(accounts.keys())
        cleared = []
        for n in names:
            e = accounts.get(n)
            if not isinstance(e, dict):
                continue
            had = bool(
                (e.get("ignite_failures") or 0) > 0 or
                e.get("ignite_next_retry_at") is not None or
                e.get("ignite_attempt_for") is not None
            )
            e["ignite_failures"] = 0
            e["ignite_next_retry_at"] = None
            e["ignite_attempt_for"] = None
            if had:
                cleared.append(n)
        save_state(st)
        clear_last_error(stages={"ignite"})
        print(json.dumps({"ok": True, "cleared": cleared}, ensure_ascii=False))

def _fmt_reset_text(ts, now):
    """重置倒计时文本（与 SwiftBar 面板规则一致）：未到绝不报已重置，已到只报待刷新。"""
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

def _quota_color(pct, threshold=5):
    """红 <=threshold、橙 <=20、绿 >20、未知灰色。"""
    if pct is None:
        return "gray"
    if pct <= threshold:
        return "red"
    if pct <= 20:
        return "orange"
    return "green"

_TMP_AUTH_RE = re.compile(r"^\.auth\.[^/]+\.tmp$")

def _list_leftover_auth_tmp():
    """仅列出 CODEX_HOME 下符合 .auth.*.tmp 的普通文件（不含符号链接）。"""
    found = []
    try:
        if not CODEX_HOME.exists():
            return []
        for p in sorted(CODEX_HOME.iterdir(), key=lambda x: x.name):
            if _TMP_AUTH_RE.match(p.name) and not p.is_symlink() and p.is_file():
                found.append(p.name)
    except OSError:
        return []
    return found

def _jwt_exp(token):
    """仅解析 JWT payload 中的数值 exp 字段，绝不返回或记录 token 原文。"""
    if not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) < 2 or not parts[1]:
        return None
    seg = parts[1]
    pad = "=" * ((4 - len(seg) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(seg + pad))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if _is_num(exp) and 0 < exp < 4102444800:
        return float(exp)
    return None

def _mask_account_id(aid):
    if not isinstance(aid, str) or not aid:
        return None
    if len(aid) <= 10:
        return "***"
    return f"{aid[:4]}…{aid[-4:]}"

def _history_path():
    return HOME_DIR / "history.jsonl"

def _history_accounts_snapshot(st, now):
    snap = {}
    for n, e in (st.get("accounts") or {}).items():
        if not isinstance(e, dict):
            continue
        p, _is_sw = effective_usable(e, now)
        wk = effective_weekly(e, now)
        if p is not None or wk is not None:
            snap[n] = {
                "p": round(float(p), 2) if p is not None else None,
                "w": round(float(wk), 2) if wk is not None else None,
            }
    return snap

def _append_history(record):
    """追加不含任何凭证与 account_id 的脱敏趋势/事件记录（0600，自动裁剪防膨胀）。"""
    try:
        HOME_DIR.mkdir(parents=True, exist_ok=True)
        hp = _history_path()
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        fd = os.open(str(hp), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
        # 超过 2500 行时原子裁剪为最近 2000 行
        try:
            lines = hp.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) > 2500:
                keep = "\n".join(lines[-2000:]) + "\n"
                _atomic_write_bytes(hp, keep.encode("utf-8"), mode=0o600)
        except OSError:
            pass
    except OSError:
        pass

def _read_history_records(hours=168, now=None):
    now = now if now is not None else time.time()
    cutoff = now - max(1, hours) * 3600
    hp = _history_path()
    if not hp.exists():
        return []
    records = []
    try:
        with hp.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and _is_num(obj.get("ts")) and obj["ts"] >= cutoff:
                    records.append(obj)
    except OSError:
        return []
    records.sort(key=lambda x: x["ts"])
    return records

def _build_history_response(hours=168, limit=400, now=None):
    now = now if now is not None else time.time()
    hours = max(1, min(720, int(hours)))
    limit = max(20, min(2000, int(limit)))
    try:
        cfg = config()
        threshold = cfg.get("threshold_percent", 5)
    except Exception:
        threshold = 5
    recs_7d = _read_history_records(hours=168, now=now)
    recs = [r for r in recs_7d if r["ts"] >= now - hours * 3600]

    by_acct_points = {}
    events = []
    for r in recs:
        kind = r.get("kind")
        if kind in ("switch", "ignite"):
            events.append({
                "ts": float(r["ts"]),
                "kind": kind,
                "from": r.get("from") if isinstance(r.get("from"), str) else None,
                "to": r.get("to") if isinstance(r.get("to"), str) else None,
                "account": r.get("account") if isinstance(r.get("account"), str) else None,
            })
        snap = r.get("accounts")
        if isinstance(snap, dict):
            for name, vals in snap.items():
                if not isinstance(vals, dict):
                    continue
                p = vals.get("p")
                w = vals.get("w")
                if not _is_num(p):
                    continue
                by_acct_points.setdefault(name, []).append({
                    "ts": float(r["ts"]),
                    "account": name,
                    "primary_percent": float(p),
                    "weekly_percent": float(w) if _is_num(w) else None,
                })

    points = []
    burn_rates = {}
    for name in sorted(by_acct_points.keys()):
        pts = by_acct_points[name]
        # 计算近期消耗速率（从最近 6 小时内有下降趋势的相邻样本计算）
        recent_6h = [pt for pt in pts if pt["ts"] >= now - 6 * 3600]
        if len(recent_6h) >= 2:
            # 找最近一段单调非重置区间（忽略回血跳升）
            seg = [recent_6h[-1]]
            for i in range(len(recent_6h) - 2, -1, -1):
                if recent_6h[i]["primary_percent"] + 2.0 >= seg[-1]["primary_percent"]:
                    seg.append(recent_6h[i])
                else:
                    break
            seg.reverse()
            dt_h = (seg[-1]["ts"] - seg[0]["ts"]) / 3600.0
            drop = seg[0]["primary_percent"] - seg[-1]["primary_percent"]
            if dt_h >= 0.05 and drop > 0:
                rate = drop / dt_h
                rem = seg[-1]["primary_percent"] - float(threshold)
                est_mins = int(round((rem / rate) * 60)) if rem > 0 and rate > 0 else 0
                burn_rates[name] = {
                    "pct_per_hour": round(rate, 2),
                    "est_minutes_to_threshold": est_mins,
                }
        # 降采样
        if len(pts) > limit:
            step = max(1, len(pts) // limit)
            sampled = pts[::step]
            if sampled[-1] is not pts[-1]:
                sampled.append(pts[-1])
            pts = sampled[-limit:]
        points.extend(pts)

    events.sort(key=lambda x: x["ts"], reverse=True)
    switches_24h = 0
    switches_7d = 0
    ignites_7d = 0
    switches_by_account = {}
    for r in recs_7d:
        k = r.get("kind")
        if k == "switch":
            switches_7d += 1
            if r["ts"] >= now - 86400:
                switches_24h += 1
            to_name = r.get("to")
            if isinstance(to_name, str) and to_name:
                switches_by_account[to_name] = switches_by_account.get(to_name, 0) + 1
        elif k == "ignite":
            ignites_7d += 1

    return {
        "ok": True,
        "hours": hours,
        "points": points,
        "events": events[:100],
        "stats": {
            "switches_24h": switches_24h,
            "switches_7d": switches_7d,
            "ignites_7d": ignites_7d,
            "switches_by_account": switches_by_account,
            "burn_rates": burn_rates,
        },
    }

def _inspect_auth_metadata(current_ledger_account_id=None):
    """安全探测 ~/.codex/auth.json 的非敏感元信息，绝不返回任何 token。"""
    tmp_files = _list_leftover_auth_tmp()
    p = _auth_path()
    if not p.exists():
        matches = False if current_ledger_account_id else None
        return {
            "exists": False,
            "valid": False,
            "auth_mode": None,
            "account_id": None,
            "error": None,
            "matches_current_ledger": matches,
            "leftover_tmp_files": tmp_files,
            "access_token_expires_at": None,
            "access_token_expired": None,
        }
    try:
        raw = p.read_bytes()
    except OSError as e:
        return {
            "exists": True,
            "valid": False,
            "auth_mode": None,
            "account_id": None,
            "error": f"读取登录文件失败（{type(e).__name__} errno={e.errno}）",
            "matches_current_ledger": False if current_ledger_account_id else None,
            "leftover_tmp_files": tmp_files,
            "access_token_expires_at": None,
            "access_token_expired": None,
        }
    auth_mode = None
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict) and isinstance(obj.get("auth_mode"), str):
            auth_mode = obj.get("auth_mode")
    except Exception:
        pass
    try:
        info = parse_auth(raw, "当前登录文件")
        acct = info["account_id"]
        matches = (acct == current_ledger_account_id) if current_ledger_account_id else None
        exp = _jwt_exp(info.get("access_token"))
        expired = (exp <= time.time()) if exp is not None else None
        return {
            "exists": True,
            "valid": True,
            "auth_mode": auth_mode,
            "account_id": acct,
            "error": None,
            "matches_current_ledger": matches,
            "leftover_tmp_files": tmp_files,
            "access_token_expires_at": exp,
            "access_token_expired": expired,
        }
    except Exception as e:
        return {
            "exists": True,
            "valid": False,
            "auth_mode": auth_mode,
            "account_id": None,
            "error": _safe_message("auth", e),
            "matches_current_ledger": False if current_ledger_account_id else None,
            "leftover_tmp_files": tmp_files,
            "access_token_expires_at": None,
            "access_token_expired": None,
        }

def _launchd_plist_path():
    env_p = os.environ.get("CODEX_SWITCHER_LAUNCHD_PLIST")
    if env_p:
        return Path(env_p)
    return Path.home() / "Library" / "LaunchAgents" / f"{SERVICE}.plist"

def _launchd_status():
    plist_path = _launchd_plist_path()
    installed = plist_path.exists()
    interval = 300
    script_path = None
    log_path = str(HOME_DIR / "watch.log")
    if installed:
        try:
            data = plistlib.loads(plist_path.read_bytes())
            if isinstance(data, dict):
                si = data.get("StartInterval")
                if _is_int(si) and si > 0:
                    interval = si
                prog = data.get("ProgramArguments")
                if isinstance(prog, list) and len(prog) >= 2 and isinstance(prog[1], str):
                    script_path = prog[1]
                out_p = data.get("StandardOutPath")
                if isinstance(out_p, str) and out_p:
                    log_path = out_p
        except Exception:
            pass
    loaded = False
    if os.environ.get("CODEX_SWITCHER_SKIP_LAUNCHCTL") != "1":
        uid = os.getuid()
        try:
            r = subprocess.run(["launchctl", "print", f"gui/{uid}/{SERVICE}"],
                               capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                loaded = True
            else:
                r2 = subprocess.run(["launchctl", "list", SERVICE],
                                    capture_output=True, text=True, timeout=5)
                loaded = (r2.returncode == 0)
        except Exception:
            loaded = False
    return {
        "installed": installed,
        "loaded": loaded,
        "interval": interval,
        "script_path": script_path,
        "plist_path": str(plist_path),
        "log_path": log_path,
    }

def _atomic_write_bytes(p, data, mode=0o644):
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, p)
        _fsync_dir(p.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def _build_ui_state(now=None):
    """GUI 只读状态快照：绝不读 Keychain、绝不返回 token、坏文件不崩溃。"""
    now = now if now is not None else time.time()
    state_error = None
    config_error = None
    try:
        st = load_state()
    except Exception as e:
        state_error = _safe_message("state.json", e)
        st = {"accounts": {}, "current": None, "current_confirmed": False}
    try:
        cfg = config()
    except Exception as e:
        config_error = _safe_message("config.json", e)
        cfg = copy.deepcopy(DEFAULTS)

    raw_pending = read_pending()
    pending = None
    if raw_pending is not None:
        pending = {
            "phase": str(raw_pending.get("phase") or "unknown"),
            "from": raw_pending.get("from") if isinstance(raw_pending.get("from"), str) else None,
            "to": raw_pending.get("to") if isinstance(raw_pending.get("to"), str) else None,
            "had_auth": bool(raw_pending.get("had_auth")) if "had_auth" in raw_pending else None,
            "started_at": raw_pending.get("started_at") if _is_num(raw_pending.get("started_at")) else None,
        }

    last_err = read_last_error()
    accounts_map = st.get("accounts") or {}
    cur = st.get("current")
    threshold = cfg.get("threshold_percent", 5)
    unconfirmed = bool(cur) and (
        st.get("current_confirmed") is not True or
        (last_err is not None and last_err.get("code") in ("identity_unconfirmed", "manual_recovery"))
    )

    cur_ledger_acct_id = None
    if cur and isinstance(accounts_map.get(cur), dict):
        aid = accounts_map[cur].get("account_id")
        if isinstance(aid, str) and aid:
            cur_ledger_acct_id = aid
    auth_status = _inspect_auth_metadata(cur_ledger_acct_id)

    def _fmt_short_left(ts):
        secs = max(0, int(ts - now))
        if secs < 60:
            return "<1m后"
        if secs < 3600:
            return f"{secs // 60}m后"
        return f"{secs // 3600}h{(secs % 3600) // 60:02d}m后"

    account_items = []
    available_count = 0
    rotatable_available_count = 0
    exhausted_count = 0
    unknown_count = 0
    for name in accounts_map.keys():
        entry = accounts_map[name] if isinstance(accounts_map[name], dict) else {}
        is_cur = (name == cur)
        is_conf_cur = bool(is_cur and not unconfirmed and pending is None and not state_error)
        eff_five = effective_remaining(entry, now=now)
        eff_week = effective_weekly(entry, now=now)
        primary_pct, is_sw = effective_usable(entry, now=now)
        five_wm = entry.get("five_window_minutes") if _is_num(entry.get("five_window_minutes")) else None
        wk_wm = entry.get("weekly_window_minutes") if _is_num(entry.get("weekly_window_minutes")) else None
        wk_label = _window_label(wk_wm, "周")
        primary_label = wk_label if is_sw else "5h"
        resets_at = entry.get("resets_at") if _is_num(entry.get("resets_at")) else None
        wk_resets_at = entry.get("weekly_resets_at") if _is_num(entry.get("weekly_resets_at")) else None
        primary_resets_at = wk_resets_at if is_sw else resets_at
        next_retry = entry.get("ignite_next_retry_at") if _is_num(entry.get("ignite_next_retry_at")) else None
        is_capped = bool(
            resets_at is not None and
            entry.get("ignite_attempt_for") == resets_at and
            int(entry.get("ignite_failures") or 0) >= int(cfg.get("ignite_max_failures") or 3)
        )
        in_backoff = bool(
            resets_at is not None and
            entry.get("ignite_attempt_for") == resets_at and
            next_retry is not None and
            now < next_retry
        )
        due_now = bool(cfg.get("ignite_enabled") and ignite_due(entry, now=now, cfg=cfg))
        auto_sw = entry.get("auto_switch_enabled") is not False
        group = entry.get("group") if isinstance(entry.get("group"), str) else ""
        note = entry.get("note") if isinstance(entry.get("note"), str) else ""
        if primary_pct is None:
            unknown_count += 1
        elif primary_pct <= threshold or (not is_sw and eff_week is not None and eff_week <= 0):
            exhausted_count += 1
        else:
            available_count += 1
            allow_free = bool(cfg.get("allow_free_fallback", False))
            is_free_acct = is_sw or str(entry.get("plan") or "").lower() == "free"
            if auto_sw and (allow_free or not is_free_acct):
                rotatable_available_count += 1
        ignited_pending = bool(
            not is_sw and
            resets_at is not None and
            entry.get("last_ignite_for") == resets_at and
            bool(entry.get("quota_pending_refresh", False))
        )
        five_reset_txt = "已点火，待刷新新窗口" if ignited_pending else _fmt_reset_text(resets_at, now)
        primary_reset_txt = _fmt_reset_text(wk_resets_at, now) if is_sw else five_reset_txt
        account_items.append({
            "name": name,
            "plan": entry.get("plan") if isinstance(entry.get("plan"), str) else "",
            "group": group,
            "note": note,
            "auto_switch_enabled": auto_sw,
            "pinned": bool(entry.get("pinned", False)),
            "account_id": entry.get("account_id") if isinstance(entry.get("account_id"), str) else None,
            "is_current": is_cur,
            "is_confirmed_current": is_conf_cur,
            "is_single_window": is_sw,
            "primary_percent": primary_pct,
            "primary_label": primary_label,
            "primary_color": _quota_color(primary_pct, threshold),
            "primary_reset_text": primary_reset_txt,
            "effective_five": eff_five,
            "effective_weekly": eff_week,
            "five_window_minutes": five_wm,
            "weekly_window_minutes": wk_wm,
            "weekly_label": wk_label,
            "five_color": _quota_color(eff_five, threshold),
            "weekly_color": _quota_color(eff_week, threshold),
            "resets_at": resets_at,
            "weekly_resets_at": wk_resets_at,
            "five_reset_text": five_reset_txt,
            "weekly_reset_text": _fmt_reset_text(wk_resets_at, now),
            "quota_pending_refresh": bool(entry.get("quota_pending_refresh", False)),
            "weekly_pending_refresh": bool(entry.get("weekly_pending_refresh", False)),
            "ignite_failures": int(entry.get("ignite_failures") or 0),
            "ignite_next_retry_at": next_retry,
            "ignite_due_now": due_now,
            "ignite_in_backoff": in_backoff,
            "ignite_capped": is_capped,
            "last_ignite_for": entry.get("last_ignite_for") if _is_num(entry.get("last_ignite_for")) else None,
            "updated_at": entry.get("updated_at") if _is_num(entry.get("updated_at")) else None,
            "auth_invalid": bool(entry.get("auth_invalid_at")),
            "auth_invalid_reason": entry.get("auth_invalid_reason") if isinstance(entry.get("auth_invalid_reason"), str) else None,
            "quota_source": entry.get("quota_source") if isinstance(entry.get("quota_source"), str) else None,
        })

    def _smart_sort_key(item):
        if item["is_current"]:
            return (0, 0, 0, 0.0, item["name"].lower(), item["name"])
        is_sw = item["is_single_window"]
        is_manual_or_free = (not item["auto_switch_enabled"]) or is_sw or item["plan"].lower() == "free"
        tier = 1 if item.get("pinned") else (3 if is_manual_or_free else 2)
        p = item["primary_percent"]
        wk = item["effective_weekly"]
        if p is not None and p > threshold and (is_sw or wk is None or wk > 0):
            rank = PLAN_RANK.get(item["plan"].lower(), 0)
            return (tier, 0, -rank, -float(p), item["name"].lower(), item["name"])
        if p is not None:
            ts = item["weekly_resets_at"] if is_sw else item["resets_at"]
            future = float(ts) if (_is_num(ts) and ts > now) else 9e18
            return (tier, 1, 0, future, item["name"].lower(), item["name"])
        return (tier, 2, 0, 0.0, item["name"].lower(), item["name"])

    account_items.sort(key=_smart_sort_key)

    strategy = cfg.get("rotation_strategy", "balanced")
    best_cand = None
    if pending is None and not state_error:
        best_cand = pick_best(st, exclude=cur, now=now, threshold=threshold,
                              allow_free_fallback=bool(cfg.get("allow_free_fallback", False)),
                              strategy=strategy)
    best_improves = False
    if best_cand is not None:
        best_entry = accounts_map.get(best_cand) or {}
        cur_entry = (accounts_map.get(cur) or {}) if cur else None
        if not cur or unconfirmed or cur_entry is None:
            best_improves = True
        else:
            cur_pct, cur_sw = effective_usable(cur_entry, now=now)
            _, best_sw = effective_usable(best_entry, now=now)
            if cur_pct is None or cur_pct <= threshold or cur_entry.get("auth_invalid_at") is not None:
                best_improves = True
            elif cur_sw and not best_sw:
                best_improves = True
            else:
                best_improves = _is_candidate_better(best_entry, best_cand, cur_entry, cur, now=now, strategy=strategy)
    ignite_due_count = sum(1 for it in account_items if it["ignite_due_now"] and not it["is_single_window"])
    ignite_capped_count = sum(1 for it in account_items if it["ignite_capped"] and not it["is_single_window"])
    sr_name, sr_ts = _soonest_exhausted_reset(accounts_map, now, threshold)
    pool_summary = {
        "total_count": len(account_items),
        "available_count": available_count,
        "rotatable_available_count": rotatable_available_count,
        "exhausted_count": exhausted_count,
        "unknown_count": unknown_count,
        "best_candidate": best_cand,
        "best_candidate_improves_current": best_improves,
        "ignite_due_count": ignite_due_count,
        "ignite_capped_count": ignite_capped_count,
        "soonest_reset_account": sr_name,
        "soonest_reset_at": sr_ts,
        "soonest_reset_text": f"{sr_name}（{_fmt_short_left(sr_ts)}）" if sr_name and sr_ts else None,
    }

    if state_error or config_error:
        menu_bar = {"title": "Codex ⚠", "color": "red", "status_kind": "error"}
    elif pending is not None:
        menu_bar = {"title": "⚠ 需人工恢复", "color": "red", "status_kind": "pending"}
    elif not account_items:
        menu_bar = {"title": "Codex --", "color": "gray", "status_kind": "empty"}
    elif unconfirmed:
        menu_bar = {"title": f"⚠未确认 ({cur})", "color": "orange", "status_kind": "unconfirmed"}
    elif cur:
        cur_entry = accounts_map.get(cur) or {}
        cur_pct, _ = effective_usable(cur_entry, now=now)
        pct_str = "未知" if cur_pct is None else f"{cur_pct:.0f}%"
        menu_bar = {
            "title": f"⚡{cur} {pct_str}",
            "color": _quota_color(cur_pct, threshold),
            "status_kind": "ok",
        }
    else:
        menu_bar = {"title": "⚡未选", "color": "gray", "status_kind": "empty"}

    return {
        "ok": True,
        "schema_version": 2,
        "service": SERVICE,
        "now": now,
        "paths": {
            "home_dir": str(HOME_DIR),
            "codex_home": str(CODEX_HOME),
            "auth_path": str(_auth_path()),
            "state_path": str(_state_path()),
            "config_path": str(_config_path()),
            "pending_path": str(_pending_path()),
            "last_error_path": str(_last_error_path()),
            "script_path": str(Path(__file__).resolve()),
        },
        "state_error": state_error,
        "config_error": config_error,
        "pending": pending,
        "last_error": last_err,
        "current": cur,
        "current_confirmed": bool(st.get("current_confirmed") is True and not unconfirmed and pending is None),
        "manual_hold_low_account": st.get("manual_hold_low_account") if isinstance(st.get("manual_hold_low_account"), str) else None,
        "current_since": st.get("current_since") if _is_num(st.get("current_since")) else None,
        "last_switch_at": st.get("last_switch_at") if _is_num(st.get("last_switch_at")) else None,
        "last_online_quota_at": st.get("last_online_quota_at") if _is_num(st.get("last_online_quota_at")) else None,
        "auth_status": auth_status,
        "config": cfg,
        "pool_summary": pool_summary,
        "available_models": _read_local_codex_models(),
        "ignite_schedule": _build_ignite_schedule(st, cfg, now=now),
        "accounts": account_items,
        "launchd": _launchd_status(),
        "menu_bar": menu_bar,
    }

def cmd_ui_state(args):
    print(json.dumps(_build_ui_state(), ensure_ascii=False))

def cmd_update_config(args):
    raw_in = sys.stdin.read()
    try:
        patch = json.loads(raw_in)
    except Exception as e:
        raise ValidationError(f"输入 JSON 无效（{type(e).__name__}）")
    if not isinstance(patch, dict):
        raise ValidationError("配置更新载荷必须是 JSON 对象")
    with process_lock():
        ensure_no_pending()
        existing = load_json_strict(_config_path(), {}, validate_config_data)
        merged = copy.deepcopy(existing)
        merged.update(patch)
        validate_config_data({**DEFAULTS, **merged}, "config.json")
        _atomic_write_json(_config_path(), merged)
        clear_last_error(codes={"validation_error", "config_update"})
        ignite_cfg_changed = (
            existing.get("ignite_model") != merged.get("ignite_model") or
            existing.get("ignite_command") != merged.get("ignite_command")
        )
        backoff_cleared = []
        if ignite_cfg_changed:
            try:
                st_local = load_state()
                for n, e in (st_local.get("accounts") or {}).items():
                    if not isinstance(e, dict):
                        continue
                    if ((e.get("ignite_failures") or 0) > 0 or
                            e.get("ignite_next_retry_at") is not None or
                            e.get("ignite_attempt_for") is not None):
                        e["ignite_failures"] = 0
                        e["ignite_next_retry_at"] = None
                        e["ignite_attempt_for"] = None
                        backoff_cleared.append(n)
                if backoff_cleared:
                    save_state(st_local)
                    clear_last_error(stages={"ignite"})
            except Exception:
                pass
        resp = {"ok": True, "config": {**DEFAULTS, **merged}}
        if backoff_cleared:
            resp["ignite_backoff_cleared"] = backoff_cleared
        print(json.dumps(resp, ensure_ascii=False))

def cmd_set_account_meta(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        name = args.name
        validate_name(name)
        accounts = st.get("accounts") or {}
        if name not in accounts:
            raise SwitcherError(f"账号 {name} 不在台账中", code="account_not_found")
        entry = ledger(st, name)
        if args.plan is not None:
            plan = args.plan.strip().lower()
            if plan:
                entry["plan"] = plan
            else:
                entry.pop("plan", None)
        if args.group is not None:
            grp = args.group.strip()
            if len(grp) > 32:
                raise ValidationError("分组名称长度不能超过 32 字符")
            if grp:
                entry["group"] = grp
            else:
                entry.pop("group", None)
        if args.note is not None:
            note = args.note.strip()
            if len(note) > 120:
                raise ValidationError("备注长度不能超过 120 字符")
            if note:
                entry["note"] = note
            else:
                entry.pop("note", None)
        if args.auto_switch is not None:
            entry["auto_switch_enabled"] = (args.auto_switch == "on")
        if getattr(args, "pinned", None) is not None:
            entry["pinned"] = (args.pinned == "on")
        entry["updated_at"] = time.time()
        save_state(st)
        print(json.dumps({
            "ok": True,
            "name": name,
            "plan": entry.get("plan", ""),
            "group": entry.get("group", ""),
            "note": entry.get("note", ""),
            "auto_switch_enabled": entry.get("auto_switch_enabled") is not False,
            "pinned": bool(entry.get("pinned", False)),
        }, ensure_ascii=False))

def cmd_export_profile(args):
    """导出不含任何凭证与 account_id 的脱敏配置及账号标签备份。"""
    cfg = config()
    st = load_state()
    meta = {}
    for n, e in (st.get("accounts") or {}).items():
        if not isinstance(e, dict):
            continue
        meta[n] = {
            "plan": e.get("plan") if isinstance(e.get("plan"), str) else "",
            "group": e.get("group") if isinstance(e.get("group"), str) else "",
            "note": e.get("note") if isinstance(e.get("note"), str) else "",
            "auto_switch_enabled": e.get("auto_switch_enabled") is not False,
            "pinned": bool(e.get("pinned", False)),
        }
    print(json.dumps({
        "ok": True,
        "profile_version": 1,
        "exported_at": time.time(),
        "config": cfg,
        "accounts_meta": meta,
    }, ensure_ascii=False, indent=2))

def cmd_import_profile(args):
    """从 stdin 导入脱敏配置备份（仅更新 config 与本机已存在账号的元信息）。"""
    raw_in = sys.stdin.read()
    try:
        payload = json.loads(raw_in)
    except Exception as e:
        raise ValidationError(f"备份 JSON 无效（{type(e).__name__}）")
    if not isinstance(payload, dict):
        raise ValidationError("备份文件根对象必须是 JSON 对象")
    with process_lock():
        ensure_no_pending()
        cfg_updated = False
        if "config" in payload:
            incoming_cfg = payload["config"]
            if not isinstance(incoming_cfg, dict):
                raise ValidationError("备份 config 字段必须是 JSON 对象")
            existing_cfg = load_json_strict(_config_path(), {}, validate_config_data)
            merged_cfg = copy.deepcopy(existing_cfg)
            merged_cfg.update(incoming_cfg)
            validate_config_data({**DEFAULTS, **merged_cfg}, "config.json")
            _atomic_write_json(_config_path(), merged_cfg)
            cfg_updated = True
        updated_accounts = []
        skipped_accounts = []
        if "accounts_meta" in payload:
            incoming_meta = payload["accounts_meta"]
            if not isinstance(incoming_meta, dict):
                raise ValidationError("备份 accounts_meta 字段必须是 JSON 对象")
            st = load_state()
            accounts = st.get("accounts") or {}
            for name, m in incoming_meta.items():
                if not isinstance(name, str) or name not in accounts or not isinstance(m, dict):
                    skipped_accounts.append(str(name))
                    continue
                entry = accounts[name]
                if "plan" in m and isinstance(m["plan"], str):
                    pv = m["plan"].strip().lower()
                    if pv:
                        entry["plan"] = pv
                    else:
                        entry.pop("plan", None)
                if "group" in m and isinstance(m["group"], str):
                    gv = m["group"].strip()[:32]
                    if gv:
                        entry["group"] = gv
                    else:
                        entry.pop("group", None)
                if "note" in m and isinstance(m["note"], str):
                    nv = m["note"].strip()[:120]
                    if nv:
                        entry["note"] = nv
                    else:
                        entry.pop("note", None)
                if "auto_switch_enabled" in m and isinstance(m["auto_switch_enabled"], bool):
                    entry["auto_switch_enabled"] = m["auto_switch_enabled"]
                if "pinned" in m and isinstance(m["pinned"], bool):
                    entry["pinned"] = m["pinned"]
                entry["updated_at"] = time.time()
                updated_accounts.append(name)
            if updated_accounts:
                save_state(st)
        print(json.dumps({
            "ok": True,
            "config_updated": cfg_updated,
            "updated_accounts": updated_accounts,
            "skipped_accounts": skipped_accounts,
        }, ensure_ascii=False))

def cmd_history(args):
    print(json.dumps(_build_history_response(hours=args.hours, limit=args.limit),
                     ensure_ascii=False))

def cmd_export_diag(args):
    now = time.time()
    ui = _build_ui_state(now=now)
    # 脱敏所有 account_id，不导出路径用户名之外的任何敏感信息
    auth_s = dict(ui.get("auth_status") or {})
    auth_s["account_id"] = _mask_account_id(auth_s.get("account_id"))
    accts = []
    for a in ui.get("accounts") or []:
        aa = dict(a)
        aa["account_id"] = _mask_account_id(aa.get("account_id"))
        accts.append(aa)
    log_path = HOME_DIR / "watch.log"
    recent_logs = []
    if log_path.exists():
        try:
            recent_logs = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
        except OSError:
            recent_logs = []
    hist = _build_history_response(hours=168, limit=50, now=now)
    out = {
        "ok": True,
        "exported_at": now,
        "schema_version": ui.get("schema_version", 2),
        "service": ui.get("service", SERVICE),
        "state_error": ui.get("state_error"),
        "config_error": ui.get("config_error"),
        "pending": ui.get("pending"),
        "last_error": ui.get("last_error"),
        "config": ui.get("config"),
        "launchd": ui.get("launchd"),
        "auth_status": auth_s,
        "pool_summary": ui.get("pool_summary"),
        "accounts": accts,
        "recent_logs": recent_logs,
        "recent_events": hist.get("events", [])[:50],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))

def cmd_set_plan(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        name = args.name
        validate_name(name)
        accounts = st.get("accounts") or {}
        if name not in accounts:
            raise SwitcherError(f"账号 {name} 不在台账中", code="account_not_found")
        plan = (args.plan or "").strip().lower()
        entry = ledger(st, name)
        if plan:
            entry["plan"] = plan
        else:
            entry.pop("plan", None)
        entry["updated_at"] = time.time()
        save_state(st)
        print(json.dumps({"ok": True, "name": name, "plan": entry.get("plan", "")}, ensure_ascii=False))

def cmd_remove(kc, st, args):
    with process_lock():
        _reload_state(st)
        ensure_no_pending()
        name = args.name
        validate_name(name)
        accounts = st.get("accounts") or {}
        if name not in accounts:
            raise SwitcherError(f"账号 {name} 不在台账中", code="account_not_found")
        if name == st.get("current") and not getattr(args, "force", False):
            raise SwitcherError("当前账号不能直接删除，请先切换到其他账号或勾选强制删除",
                                code="cannot_remove_current")
        kc.delete(name)
        del accounts[name]
        if st.get("current") == name:
            st["current"] = None
            st["current_confirmed"] = False
            st["current_since"] = None
        save_state(st)
        print(json.dumps({"ok": True, "removed": name}, ensure_ascii=False))

def cmd_clean_tmp(args):
    removed = []
    for fname in _list_leftover_auth_tmp():
        p = CODEX_HOME / fname
        if not p.is_symlink() and p.is_file():
            p.unlink()
            removed.append(fname)
    if removed:
        _fsync_dir(CODEX_HOME)
    print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False))

def cmd_clear_error(args):
    if read_pending() is not None:
        print(json.dumps({"ok": False, "message": "存在未完成记录，请先执行人工恢复"},
                         ensure_ascii=False))
        sys.exit(2)
    clear_last_error()
    print(json.dumps({"ok": True}, ensure_ascii=False))

def cmd_launchd(args):
    action = args.action
    plist_path = _launchd_plist_path()
    skip = (os.environ.get("CODEX_SWITCHER_SKIP_LAUNCHCTL") == "1")
    uid = os.getuid()
    if action == "status":
        print(json.dumps({"ok": True, "launchd": _launchd_status()}, ensure_ascii=False))
        return
    if action == "install":
        interval = args.interval
        if not _is_int(interval) or not (60 <= interval <= 86400):
            raise ValidationError("巡检间隔必须是 60～86400 之间的整数秒")
        script_path = args.script or str(Path(__file__).resolve())
        if not Path(script_path).exists():
            raise ValidationError(f"巡检脚本不存在：{script_path}")
        HOME_DIR.mkdir(parents=True, exist_ok=True)
        log_path = str(HOME_DIR / "watch.log")
        python_bin = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
        plist_data = {
            "Label": SERVICE,
            "ProgramArguments": [python_bin, script_path, "watch"],
            "StartInterval": interval,
            "RunAtLoad": True,
            "StandardOutPath": log_path,
            "StandardErrorPath": log_path,
        }
        _atomic_write_bytes(plist_path, plistlib.dumps(plist_data), mode=0o644)
        if not skip:
            subprocess.run(["launchctl", "bootout", f"gui/{uid}/{SERVICE}"],
                           capture_output=True, text=True, timeout=10)
            r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)],
                               capture_output=True, text=True, timeout=10)
            if r.returncode != 0:
                r2 = subprocess.run(["launchctl", "load", "-w", str(plist_path)],
                                    capture_output=True, text=True, timeout=10)
                if r2.returncode != 0:
                    raise CommandError(f"launchd 加载失败（错误码 launchd_load_{r2.returncode}）",
                                       f"launchd_load_{r2.returncode}")
        print(json.dumps({"ok": True, "launchd": _launchd_status()}, ensure_ascii=False))
        return
    if action == "uninstall":
        if not skip:
            r = subprocess.run(["launchctl", "bootout", f"gui/{uid}/{SERVICE}"],
                               capture_output=True, text=True, timeout=10)
            if r.returncode != 0 and plist_path.exists():
                subprocess.run(["launchctl", "unload", "-w", str(plist_path)],
                               capture_output=True, text=True, timeout=10)
        if plist_path.exists():
            plist_path.unlink()
        print(json.dumps({"ok": True, "launchd": _launchd_status()}, ensure_ascii=False))
        return
    raise ValidationError(f"未知 launchd 操作：{action}")

def _trim_watch_log(max_lines=2000, max_bytes=1_048_576):
    """防止 watch.log 长期运行无限膨胀；原子保留末尾 max_lines 行。"""
    log_path = HOME_DIR / "watch.log"
    try:
        if not log_path.exists():
            return
        size = log_path.stat().st_size
        if size <= max_bytes:
            with log_path.open("rb") as fh:
                lines_count = fh.read().count(b"\n")
            if lines_count <= 2500:
                return
        with log_path.open("rb") as fh:
            fh.seek(max(0, size - max_bytes))
            text = fh.read().decode("utf-8", errors="replace")
        keep = "\n".join(text.splitlines()[-max_lines:]) + "\n"
        _atomic_write_bytes(log_path, keep.encode("utf-8"), mode=0o600)
    except OSError:
        pass

def cmd_logs(args):
    log_path = HOME_DIR / "watch.log"
    if getattr(args, "clear", False):
        try:
            HOME_DIR.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(log_path, b"", mode=0o600)
            print(json.dumps({"ok": True, "cleared": True, "path": str(log_path),
                              "exists": True, "lines": []}, ensure_ascii=False))
            return
        except OSError as e:
            raise SwitcherError(f"清空日志失败（{type(e).__name__} errno={e.errno}）", code="log_clear_error")
    lines_n = max(1, min(2000, int(args.lines)))
    if not log_path.exists():
        print(json.dumps({"ok": True, "path": str(log_path), "exists": False, "lines": []},
                         ensure_ascii=False))
        return
    try:
        with log_path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 512_000))
            text = fh.read().decode("utf-8", errors="replace")
        all_lines = text.splitlines()
        print(json.dumps({"ok": True, "path": str(log_path), "exists": True,
                          "lines": all_lines[-lines_n:]}, ensure_ascii=False))
    except OSError as e:
        raise SwitcherError(f"读取日志失败（{type(e).__name__} errno={e.errno}）", code="log_read_error")

def main(argv=None):
    p = argparse.ArgumentParser(description="Codex 多账号切换 + 点火")
    sub = p.add_subparsers(dest="cmd", required=True)
    ap = sub.add_parser("add"); ap.add_argument("name")
    ap.add_argument("--plan", default="")
    ap.add_argument("--force-rebind", action="store_true",
                    help="别名已绑定另一账号时显式确认重绑（清空旧额度窗口）")
    sub.add_parser("list")
    sub.add_parser("status")
    sub.add_parser("switch").add_argument("name")
    sub.add_parser("switch-best", help="一键切换到当前最优可用备用号")
    wt = sub.add_parser("watch")
    wt.add_argument("--force-online", action="store_true",
                    help="忽略备用号 online_quota 冷却间隔，立即全量刷新")
    sub.add_parser("refresh-current", help="高频轻量刷新当前活跃号（免 Keychain）")
    ig = sub.add_parser("ignite")
    ig.add_argument("name", nargs="?")
    ig.add_argument("--force", action="store_true")
    ig.add_argument("--fail-on-error", action="store_true",
                    help="未成功点火时以非零退出码返回（供 GUI 区分成败）")
    ri = sub.add_parser("reset-ignite", help="清除指定账号或全部账号的点火退避计数")
    ri.add_argument("name", nargs="?")
    rc = sub.add_parser("recover", help="人工恢复：确认当前登录后解除 pending")
    rc.add_argument("name", nargs="?")
    rc.add_argument("--register", action="store_true",
                    help="把当前登录登记为该账号名")
    rc.add_argument("--force-rebind", action="store_true")
    rc.add_argument("--clear-no-login", action="store_true",
                    help="确认无登录文件时清当前号并解除 pending")
    sub.add_parser("ui-state", help="输出供可视化面板使用的 JSON 状态（只读、不含凭证）")
    uc = sub.add_parser("update-config", help="从 stdin 读取 JSON 更新 config.json")
    uc.add_argument("--json-stdin", action="store_true", required=True)
    sp = sub.add_parser("set-plan", help="更新账号套餐标注")
    sp.add_argument("name")
    sp.add_argument("--plan", default="")
    rm = sub.add_parser("remove", help="从 Keychain 与台账删除账号")
    rm.add_argument("name")
    rm.add_argument("--force", action="store_true")
    sub.add_parser("clean-tmp", help="清理 ~/.codex/.auth.*.tmp 残留临时文件")
    sub.add_parser("clear-error", help="清除非 pending 的最近失败记录")
    ld = sub.add_parser("launchd", help="管理 LaunchAgent 后台定时巡检")
    ld.add_argument("action", choices=["status", "install", "uninstall"])
    ld.add_argument("--interval", type=int, default=300)
    ld.add_argument("--script", default="")
    lg = sub.add_parser("logs", help="读取 watch.log 末尾日志")
    lg.add_argument("--lines", type=int, default=200)
    lg.add_argument("--clear", action="store_true", help="清空 watch.log")
    sam = sub.add_parser("set-account-meta", help="更新账号套餐/分组/备注/轮换保护")
    sam.add_argument("name")
    sam.add_argument("--plan", default=None)
    sam.add_argument("--group", default=None)
    sam.add_argument("--note", default=None)
    sam.add_argument("--auto-switch", choices=["on", "off"], default=None)
    sam.add_argument("--pinned", choices=["on", "off"], default=None)
    hs = sub.add_parser("history", help="读取脱敏额度趋势与切换事件统计")
    hs.add_argument("--hours", type=int, default=168)
    hs.add_argument("--limit", type=int, default=400)
    sub.add_parser("export-diag", help="导出不含任何凭证的脱敏诊断 JSON")
    sub.add_parser("export-profile", help="导出脱敏配置与账号标签备份")
    ip = sub.add_parser("import-profile", help="从 stdin 导入脱敏配置备份")
    ip.add_argument("--json-stdin", action="store_true", required=True)
    args = p.parse_args(argv)
    if args.cmd in ("ui-state", "update-config", "clean-tmp", "clear-error",
                    "launchd", "logs", "history", "export-diag", "refresh-current",
                    "export-profile", "import-profile"):
        try:
            {"ui-state": cmd_ui_state, "update-config": cmd_update_config,
             "clean-tmp": cmd_clean_tmp, "clear-error": cmd_clear_error,
             "launchd": cmd_launchd, "logs": cmd_logs,
             "history": cmd_history, "export-diag": cmd_export_diag,
             "refresh-current": cmd_refresh_current,
             "export-profile": cmd_export_profile,
             "import-profile": cmd_import_profile}[args.cmd](args)
        except (SwitcherError, ValueError, OSError) as e:
            if args.cmd == "update-config":
                write_last_error("config_update", e)
            else:
                write_last_error(args.cmd, e)
            print(f"错误: {_safe_message(args.cmd, e)}", file=sys.stderr)
            sys.exit(2)
        return
    kc = Keychain()
    try:
        st = load_state()
        {"add": cmd_add, "list": cmd_list, "status": cmd_status,
         "switch": cmd_switch, "switch-best": cmd_switch_best, "watch": cmd_watch,
         "ignite": cmd_ignite, "reset-ignite": cmd_reset_ignite, "recover": cmd_recover,
         "set-plan": cmd_set_plan, "set-account-meta": cmd_set_account_meta,
         "remove": cmd_remove}[args.cmd](kc, st, args)
    except (SwitcherError, ValueError, OSError) as e:
        if not isinstance(e, LockBusyError):
            write_last_error(args.cmd, e)
        print(f"错误: {_safe_message(args.cmd, e)}", file=sys.stderr)
        sys.exit(2)

if __name__ == "__main__":
    main()
