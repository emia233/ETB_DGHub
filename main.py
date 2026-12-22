# -*- coding: utf-8 -*-
"""逃离后室 —— DGHub 外部插件。

只做两件事：读游戏侧模组写出的事件文件，把「死亡曲线 / 持续伤害」换算成本插件的强度层，
通过 set_strength 推给 DGHub。

刻意不做的：
  * 平时不发波形——波形交给手机 App 里用户自选。唯一的例外是 App 冷掉时的一记
    唤醒 pulse（见 WAKE_PRESET），它不改强度，只是让 App 重新开始执行强度命令。
  * 不做连接、扫码、设备上限——全归 DGHub 与手机 App。
"""

import asyncio
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

STEP_S = 0.05          # 强度刷新间隔：20 Hz
POLL_S = 0.02          # 事件文件轮询间隔
ENV_STALE_S = 1.5      # 持续伤害心跳超时：这么久没收到续期就归零
STATUS_EVERY_S = 1.0   # 状态卡刷新间隔
MAX_PCT = 100

WAKE_PRESET = "CS2-受伤"   # 唤醒波形，实测 5 帧 = 0.5 秒
WAKE_AFTER_S = 5.0          # 距上次有强度超过这么久，重新开始输出时先播一记唤醒波形

DEFAULTS = {
    "m": 30,            # 死亡最大强度（百分比）
    "n": 10,            # 缓死初始强度
    "e": 15,            # 持续伤害强度
    "s": 0.8,           # 上升时间（秒）
    "t": 2.0,           # 死亡保持（秒）
    "channel": "both",  # a / b / both
    "events_path": "%LOCALAPPDATA%\\EscapeTheBackrooms\\Saved\\etb_dghub_events.jsonl",
    "env_enabled": True,
    "debug": False,
}

# 手机端 App 在没有波形播放时会把 set_strength 静默丢掉（实测静默 40~60 秒后进入该状态），
# 收到一条波形命令才会醒来执行挂起的强度。所以 0 -> 非零 的那一下先下发强度、再播一记短波形。



def expand_path(path):
    if not path:
        return ""
    return os.path.expanduser(os.path.expandvars(path))


def clamp(value, low, high):
    return max(low, min(high, value))


class Config:
    """DGHub 推下来的扁平配置。缺字段就用默认值，类型尽量救回来。"""

    def __init__(self):
        self.v = dict(DEFAULTS)

    def apply(self, data):
        for key, raw in (data or {}).items():
            if key in DEFAULTS:
                self.v[key] = self._coerce(key, raw)

    def _coerce(self, key, raw):
        try:
            if key in ("m", "n", "e"):
                return int(clamp(round(float(raw)), 0, MAX_PCT))
            if key in ("s", "t"):
                return clamp(float(raw), 0.0, 300.0)
            if key in ("env_enabled", "debug"):
                if isinstance(raw, str):
                    return raw.strip().lower() in ("1", "true", "yes", "on")
                return bool(raw)
            if key == "channel":
                value = str(raw).strip().lower()
                return value if value in ("a", "b", "both") else "both"
            if key == "events_path":
                value = str(raw or "").strip()
                return value or DEFAULTS["events_path"]
        except (TypeError, ValueError):
            return DEFAULTS[key]
        return raw

    def __getitem__(self, key):
        return self.v[key]


class Link:
    """到 DGHub 的一条 WS，发送失败不要炸掉主循环。"""

    def __init__(self, ws):
        self.ws = ws
        self.sent = 0
        self.failed = 0
        self.connected = False          # 手机/设备是否连着（device_info）
        self.device_type = ""

    async def send(self, payload):
        try:
            await self.ws.send(json.dumps(payload, ensure_ascii=False))
            self.sent += 1
            return True
        except Exception as exc:                                    # noqa: BLE001
            self.failed += 1
            print("[etb_dghub] 发送失败（已发 %d 帧，失败 %d 次）：%r"
                  % (self.sent, self.failed, exc), file=sys.stderr)
            return False

    async def log(self, level, message):
        await self.send({"op": "log", "level": level, "message": message})

    async def status(self, fields):
        await self.send({"op": "status", "fields": fields})


class Engine:
    """死亡曲线 + 持续伤害，合成一条输出（同一时刻只有一个值）。"""

    def __init__(self, cfg, link, now_fn=time.monotonic):
        self.cfg = cfg
        self.link = link
        self.now = now_fn
        self.mode = "idle"          # idle / env / dying
        self.env_until = 0.0
        self.death_t0 = None
        self.last_sent = {}         # channel -> int
        self.first_frame = False
        self.deaths = 0
        self.envs = 0
        self.last_out_at = 0.0      # 上次真正下发强度/唤醒的时间
        self.wakes = 0
        self.active = False         # 上一拍是否在输出（用来只在 0→非零 时打火石）
        self.wake_after_s = WAKE_AFTER_S
        self.last_pct = -1          # 上一拍的强度，只在变化时打一行日志便于排错
        self.force_wake = False     # 死亡那一发强制打波形

    # ---- 参数 ----
    def channels(self):
        return ("a", "b") if self.cfg["channel"] == "both" else (self.cfg["channel"],)

    def total_s(self):
        return max(0.0, self.cfg["s"]) + max(0.0, self.cfg["t"])

    def value_at(self, u):
        m = float(self.cfg["m"])
        n = float(self.cfg["n"])
        rise = max(0.0, self.cfg["s"])
        hold = max(0.0, self.cfg["t"])
        if rise <= 0.0:
            return m if 0.0 <= u < hold else 0.0
        if u <= 0.0:
            return n
        if u < rise:
            return n + (m - n) * (u / rise)
        if u < rise + hold:
            return m
        return 0.0

    # ---- 事件 ----
    def on_death(self, cause=""):
        self.mode = "dying"
        self.death_t0 = self.now()
        self.env_until = 0.0
        self.deaths += 1
        self.first_frame = True             # 第一帧直接给起始强度，别被采样延迟吃掉
        self.force_wake = True              # 死亡一定要播一记波形，别赌 App 是不是冷的

    def on_env(self, active, cause=""):
        if self.mode == "dying":
            return False                    # 死亡期间持续伤害一律让位
        if not self.cfg["env_enabled"]:
            return False
        if active:
            if self.mode != "env":
                self.envs += 1
            self.mode = "env"
            self.env_until = self.now() + ENV_STALE_S
        elif self.mode == "env":
            self.mode = "idle"
            self.env_until = 0.0
        return True

    def desired(self, now):
        if self.mode == "dying":
            if self.first_frame:
                self.first_frame = False
                return self.value_at(0.0)
            u = now - (self.death_t0 or now)
            if u >= self.total_s():
                self.mode = "idle"
                self.death_t0 = None
                return 0.0
            return self.value_at(u)
        if self.mode == "env":
            if now <= self.env_until:
                return float(self.cfg["e"])
            self.mode = "idle"
        return 0.0

    # ---- 输出 ----
    def need_wake(self, now, pct):
        """从「没有输出」重新开始输出时，先播一记波形把 App 叫醒。

        实测：手机 App 在没有任何波形播放时，会把纯强度命令静默丢掉；但只要强度
        已经停在某个非零值上，它可以一直保持（实测 90 秒不掉）。所以只在
        0 → 非零 的那一下打火石，持续输出途中不再打扰。死亡那一发无论静默多久都打。
        """
        if pct <= 0 or self.active:
            return False
        if getattr(self, "force_wake", False):
            return True
        return (now - self.last_out_at) >= max(1.0, self.wake_after_s)

    async def push(self, now, pct):
        """把强度发给每个启用通道；没用到的通道显式发 0。值没变就不重复发。

        DGHub 的 V4 下发里只要有一条通道从没被插件命令过，手机端就会整条命令都不
        执行（实测「仅 A」无效、「A+B」正常，且可复现），所以两条通道都命令。
        """
        for channel in ("a", "b"):
            value = pct if channel in self.channels() else 0
            if self.last_sent.get(channel) == value:
                continue
            if await self.link.send({"op": "set_strength", "channel": channel, "pct": value}):
                self.last_sent[channel] = value
                if value > 0:
                    self.last_out_at = now

    async def wake(self, now, idle_s):
        """播一记波形把手机 App 戳醒（不改强度，强度已经在它前面下发过了）。"""
        ok = await self.link.send({
            "op": "pulse",
            "preset": WAKE_PRESET,
            "channel": "both",
        })
        if ok:
            self.last_out_at = now
            self.wakes += 1
            if self.cfg["debug"]:
                await self.link.log("debug", "静默 %.0fs，播唤醒波形 %s" % (idle_s, WAKE_PRESET))
        return ok

    async def tick(self):
        now = self.now()
        pct = int(clamp(round(self.desired(now)), 0, MAX_PCT))
        idle_s = now - self.last_out_at
        wake = self.need_wake(now, pct)     # 必须在 push 之前判：push 会刷新 last_out_at
        if pct != self.last_pct and self.cfg["debug"]:
            await self.link.log(
                "debug", "输出 %d%% → %d%%（距上次有强度 %.1fs%s）"
                % (self.last_pct, pct, idle_s, "，会打唤醒波形" if wake else "")
            )
        self.last_pct = pct
        await self.push(now, pct)           # 强度先下去
        if wake:
            await self.wake(now, idle_s)    # 再用波形把 App 戳醒
            self.force_wake = False
        self.active = pct > 0

    def reset_link_output(self):
        """设备重新连上：清掉「已发过」的记忆，下一拍重发并重新唤醒。"""
        self.last_sent.clear()
        self.active = False
        self.last_out_at = -1.0e9

    def describe(self):
        if self.mode == "dying":
            return "死亡 %.0f%%" % self.cfg["m"]
        if self.mode == "env":
            return "持续伤害 %.0f%%" % self.cfg["e"]
        return "待机"


class EventReader:
    """tail 事件文件；启动时从末尾开始，不重放历史（否则一开就电人）。"""

    def __init__(self, path):
        self.path = expand_path(path)
        self.offset = None
        self.pending = ""

    def _reset_to_end(self):
        try:
            self.offset = os.path.getsize(self.path)
        except OSError:
            self.offset = 0
        self.pending = ""

    def poll(self):
        if not self.path:
            return []
        if self.offset is None:
            self._reset_to_end()
            return []
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.offset:              # 被截断/重建
            self.offset = 0
            self.pending = ""
        if size == self.offset:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                chunk = fh.read(size - self.offset)
                self.offset += len(chunk)
        except OSError:
            return []
        text = self.pending + chunk.decode("utf-8", "replace")
        lines = text.split("\n")
        self.pending = lines.pop()          # 末行可能没写完，留到下次
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out


class Plugin:
    def __init__(self, link, cfg):
        self.link = link
        self.cfg = cfg
        self.engine = Engine(cfg, link)
        self.reader = EventReader(cfg["events_path"])
        self.last_event = "—"
        self.events_seen = 0

    # ---- 游戏事件 ----
    def handle_event(self, ev):
        name = str(ev.get("ev") or ev.get("event") or "").lower()
        cause = str(ev.get("cause") or ev.get("src") or "")
        self.events_seen += 1
        if name in ("death", "die", "killed", "executed", "executed_death"):
            self.engine.on_death(cause)
            self.last_event = "死亡(%s)" % (cause or "未知")
            return True
        if name in ("env", "env_on", "damage", "hurt"):
            active = ev.get("on")
            if active is None:
                active = name != "env_off"
            self.engine.on_env(bool(active), cause)
            self.last_event = ("持续伤害开(%s)" if active else "持续伤害关(%s)") % (cause or "未知")
            return True
        if name == "env_off":
            self.engine.on_env(False, cause)
            self.last_event = "持续伤害关(%s)" % (cause or "未知")
            return True
        return False

    # ---- 后台循环 ----
    async def tick_loop(self):
        while True:
            await self.engine.tick()
            await asyncio.sleep(STEP_S)

    async def reader_loop(self):
        while True:
            for ev in self.reader.poll():
                if self.handle_event(ev) and self.cfg["debug"]:
                    await self.link.log("info", "事件：%s" % json.dumps(ev, ensure_ascii=False))
            await asyncio.sleep(POLL_S)

    async def status_loop(self):
        while True:
            steps = [
                {"key": "plugin", "title": "插件进程", "state": "ok",
                 "detail": "已连上 DGHub，事件文件：%s" % (self.reader.path or "未配置")},
                {"key": "device", "title": "手机 / 设备",
                 "state": "ok" if self.link.connected else "pending",
                 "detail": ("已连接（%s）" % (self.link.device_type or "未知型号")) if self.link.connected else "等待手机端连接",
                 "hint": "在 DGHub 里扫码连接郊狼 App"},
                {"key": "source", "title": "游戏事件",
                 "state": "ok" if self.events_seen else "idle",
                 "detail": ("已收到 %d 条（死亡 %d / 受伤 %d），最近：%s"
                            % (self.events_seen, self.engine.deaths, self.engine.envs, self.last_event))
                           if self.events_seen else "尚未收到游戏数据",
                 "hint": "确认已装 UE4SS 与模组，并进入过一局游戏"},
            ]
            await self.link.status({
                "display_status": self.engine.describe(),
                "startup_check": {"title": "逃离后室", "steps": steps},
            })
            await asyncio.sleep(STATUS_EVERY_S)


def load_manifest():
    path = os.path.join(HERE, "manifest.json")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    env_id = os.environ.get("DGHUB_PLUGIN_ID")
    if env_id and data.get("id") != env_id:
        print("[etb_dghub] manifest.id=%r 与目录 id=%r 不一致，以目录为准" % (data.get("id"), env_id),
              file=sys.stderr)
        data["id"] = env_id
    return data


async def main():
    try:
        import websockets
    except ImportError:  # 正常由 DGHub 的 --plugin-runner 提供
        print("[etb_dghub] 缺少 websockets，请通过 DGHub 启动本插件", file=sys.stderr)
        return 2

    host = os.environ.get("DGHUB_HOST", "127.0.0.1")
    port = os.environ.get("DGHUB_PORT", "5678")
    token = os.environ.get("DGHUB_TOKEN", "")
    manifest = load_manifest()
    uri = "ws://%s:%s/ws/plugin?token=%s" % (host, port, token)

    async with websockets.connect(uri, ping_interval=None) as ws:
        link = Link(ws)
        cfg = Config()
        plugin = Plugin(link, cfg)

        await link.send({"op": "hello", "token": token, "manifest": manifest})

        tasks = [asyncio.create_task(plugin.tick_loop()),
                 asyncio.create_task(plugin.reader_loop()),
                 asyncio.create_task(plugin.status_loop())]
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                op = str(msg.get("op") or "")
                if op == "hello_ack":
                    if not msg.get("accepted"):
                        await link.log("error", "握手被拒绝：%s" % (msg.get("reason") or "未知"))
                        return 1
                    await link.log("info", "已连上 DGHub（SDK %s），事件文件：%s"
                                   % (msg.get("sdk_version"), plugin.reader.path))
                elif op == "config":
                    cfg.apply(msg.get("data") or {})
                    await link.log("info", "配置：m=%s%% n=%s%% e=%s%% s=%ss t=%ss 通道=%s"
                                   % (cfg["m"], cfg["n"], cfg["e"], cfg["s"], cfg["t"],
                                      "AB 双通道" if cfg["channel"] == "both"
                                      else cfg["channel"].upper() + " 通道"))
                elif op == "config_changed":
                    key = msg.get("key")
                    cfg.apply({key: msg.get("value")})
                    if key == "events_path":
                        plugin.reader = EventReader(cfg["events_path"])
                    if key == "env_enabled" and not cfg["env_enabled"]:
                        plugin.engine.on_env(False, "disabled")
                    if cfg["debug"]:
                        await link.log("debug", "配置变更：%s=%s" % (key, msg.get("value")))
                elif op == "device_info":
                    was_connected = link.connected
                    link.connected = bool(msg.get("connected"))
                    link.device_type = msg.get("device_type") or ""
                    if was_connected != link.connected:
                        plugin.engine.reset_link_output()
                    if cfg["debug"]:
                        await link.log("info", "设备：%s %s（上限 A=%s B=%s）"
                                       % ("已连接" if link.connected else "未连接", link.device_type,
                                          msg.get("max_strength_a"), msg.get("max_strength_b")))
                elif op == "ping":
                    await link.send({"op": "pong", "t": msg.get("t")})
                elif op == "pong":
                    pass
                elif op == "stop":
                    break
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for channel in ("a", "b"):
                await link.send({"op": "set_strength", "channel": channel, "pct": 0})
            try:
                await ws.close()
            except Exception:                                       # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)
