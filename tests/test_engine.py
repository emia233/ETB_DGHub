# -*- coding: utf-8 -*-
"""引擎层自检：不连 DGHub、不需要设备，纯标准库。

  python tests/test_engine.py
"""

import asyncio
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STEP = 0.05


def load_plugin():
    spec = importlib.util.spec_from_file_location("etb_dghub_main", os.path.join(ROOT, "main.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plugin = load_plugin()


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class FakeLink:
    def __init__(self):
        self.frames = []            # [(channel, pct)]
        self.ops = []               # 所有下发的 op，按顺序
        self.sent = 0
        self.failed = 0
        self.connected = False
        self.device_type = ""

    async def send(self, payload):
        self.ops.append(payload)
        if payload.get("op") == "set_strength":
            self.frames.append((payload["channel"], payload["pct"]))
        self.sent += 1
        return True

    async def log(self, level, message):
        return True

    async def status(self, fields):
        return True

    def values(self, channel="a"):
        return [pct for ch, pct in self.frames if ch == channel]

    def triggers(self):
        return [op for op in self.ops if op.get("op") == "trigger"]

    def pulses(self):
        return [op for op in self.ops if op.get("op") == "pulse"]

    def reset(self):
        self.frames.clear()
        self.ops.clear()


def make_engine(**over):
    cfg = plugin.Config()
    cfg.apply(over)
    clock = FakeClock()
    link = FakeLink()
    return plugin.Engine(cfg, link, now_fn=clock), clock, link


async def drive(engine, clock, seconds, step=STEP):
    end = clock.t + seconds
    while clock.t < end:
        clock.advance(step)
        await engine.tick()


class CurveTest(unittest.TestCase):
    def test_value_at(self):
        engine, _clock, _link = make_engine(m=30, n=10, s=0.8, t=2.0)
        self.assertAlmostEqual(engine.total_s(), 2.8, places=6)
        self.assertAlmostEqual(engine.value_at(-1), 10.0)
        self.assertAlmostEqual(engine.value_at(0), 10.0)
        self.assertAlmostEqual(engine.value_at(0.4), 20.0, places=6)
        self.assertAlmostEqual(engine.value_at(0.8), 30.0, places=6)
        self.assertAlmostEqual(engine.value_at(2.7), 30.0, places=6)
        self.assertAlmostEqual(engine.value_at(2.9), 0.0)

    def test_zero_rise_goes_straight_to_m(self):
        engine, _clock, _link = make_engine(m=30, n=10, s=0, t=1.0)
        self.assertAlmostEqual(engine.total_s(), 1.0)
        self.assertAlmostEqual(engine.value_at(0.0), 30.0)
        self.assertAlmostEqual(engine.value_at(0.99), 30.0)
        self.assertAlmostEqual(engine.value_at(1.0), 0.0)


class DeathTest(unittest.TestCase):
    def test_ramp_hold_and_zero(self):
        engine, clock, link = make_engine(m=30, n=10, s=0.8, t=2.0, channel="both")

        async def run():
            engine.on_death("Smiler")
            await drive(engine, clock, 0.8)
            rise = link.values("a")
            await drive(engine, clock, 2.1)
            return rise

        rise = asyncio.run(run())
        self.assertEqual(rise[0], 10)                         # 起始就是 n
        self.assertEqual(rise[-1], 30)                        # 爬到 m
        self.assertEqual(rise, sorted(rise))                  # 单调不降
        self.assertTrue(all(10 <= v <= 30 for v in rise))
        self.assertEqual(link.values("b"), link.values("a"))  # AB 同值
        self.assertEqual(link.values("a")[-1], 0)             # 收尾归零
        self.assertEqual(engine.mode, "idle")

    def test_retrigger_while_dying_restarts_curve(self):
        engine, clock, link = make_engine(m=30, n=10, s=0.8, t=2.0)

        async def run():
            engine.on_death("a")
            await drive(engine, clock, 1.5)
            engine.on_death("b")            # 新的死亡事件：重新从 n 开始
            await drive(engine, clock, 0.1)
            return list(link.values("a"))

        values = asyncio.run(run())
        self.assertIn(30, values)
        self.assertLess(values[-1], 30)     # 重开后又回到低位


class EnvTest(unittest.TestCase):
    def test_env_on_off(self):
        engine, clock, link = make_engine(e=15)

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.2)
            on_values = list(link.values("a"))
            engine.on_env(False, "")
            await drive(engine, clock, 0.2)
            return on_values

        on_values = asyncio.run(run())
        self.assertEqual(on_values[0], 15)
        self.assertEqual(link.values("a")[-1], 0)
        self.assertEqual(engine.mode, "idle")

    def test_env_expires_without_heartbeat(self):
        engine, clock, link = make_engine(e=15)

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 1.0)
            await drive(engine, clock, 1.0)     # 超过 ENV_STALE_S=1.5 且没续期
            return list(link.values("a"))

        values = asyncio.run(run())
        self.assertEqual(values[0], 15)
        self.assertEqual(values[-1], 0)

    def test_death_beats_env_then_env_recovers(self):
        engine, clock, link = make_engine(m=30, n=10, s=0.8, t=2.0, e=15)

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.3)
            engine.on_death("Smiler")
            engine.on_env(True, "steam")        # 死亡期间的持续伤害应被忽略
            self.assertEqual(engine.mode, "dying")
            await drive(engine, clock, 3.0)
            after_death = engine.mode
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.2)
            return after_death

        after_death = asyncio.run(run())
        self.assertEqual(after_death, "idle")
        self.assertEqual(engine.mode, "env")
        self.assertEqual(link.values("a")[-1], 15)

    def test_env_disabled(self):
        engine, clock, link = make_engine(env_enabled=False)
        engine.on_env(True, "steam")
        asyncio.run(drive(engine, clock, 0.2))
        self.assertEqual([v for v in link.values("a") if v], [])


class ChannelTest(unittest.TestCase):
    def test_single_channel_keeps_other_side_at_zero(self):
        engine, clock, link = make_engine(channel="b")

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.2)

        asyncio.run(run())
        # 选 B：A 也要显式发 0（DGHub 里有一条通道从没被命令过，手机端会整条丢）
        self.assertEqual(link.values("b")[0], 15)
        self.assertEqual(link.values("a"), [0])


class ConfigTest(unittest.TestCase):
    def test_coerce_and_clamp(self):
        cfg = plugin.Config()
        cfg.apply({"m": "45", "n": 150, "e": -5, "s": "0.5", "t": 3,
                   "channel": "B", "events_path": r"%LOCALAPPDATA%\x.jsonl"})
        self.assertEqual(cfg["m"], 45)
        self.assertEqual(cfg["n"], 100)
        self.assertEqual(cfg["e"], 0)
        self.assertAlmostEqual(cfg["s"], 0.5)
        self.assertEqual(cfg["channel"], "b")
        self.assertIn("AppData", plugin.expand_path(cfg["events_path"]))

    def test_bad_value_keeps_default(self):
        cfg = plugin.Config()
        cfg.apply({"m": "不是数字"})
        self.assertEqual(cfg["m"], plugin.DEFAULTS["m"])

    def test_empty_events_path_falls_back_to_default(self):
        cfg = plugin.Config()
        cfg.apply({"events_path": "   "})
        self.assertEqual(cfg["events_path"], plugin.DEFAULTS["events_path"])


class ChannelBothTest(unittest.TestCase):
    def test_default_is_both_channels(self):
        engine, clock, link = make_engine()

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.2)

        asyncio.run(run())
        self.assertEqual(link.values("a"), link.values("b"))
        self.assertEqual(link.values("a")[0], 15)


class ChannelFallbackTest(unittest.TestCase):
    def test_unknown_channel_falls_back_to_both(self):
        cfg = plugin.Config()
        cfg.apply({"channel": "ab"})
        self.assertEqual(cfg["channel"], "both")
        cfg.apply({"channel": "A"})
        self.assertEqual(cfg["channel"], "a")


class WakeTest(unittest.TestCase):
    """App 冷掉时会丢纯强度，所以静默太久要先播一记波形把它叫醒，再由 set_strength 下发强度。"""

    def _engine(self, **over):
        engine, clock, link = make_engine(**over)
        engine.wake_after_s = 5.0
        return engine, clock, link

    def test_cold_start_pushes_strength_then_wakes(self):
        engine, clock, link = self._engine(e=15)

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.1)

        asyncio.run(run())
        ops = [op.get("op") for op in link.ops]
        self.assertEqual(ops, ["set_strength", "set_strength", "pulse"])   # 先给强度，再播波形
        self.assertEqual(link.values("a")[0], 15)
        self.assertEqual(link.values("b")[0], 15)
        pulse = link.pulses()[0]
        self.assertEqual(pulse["preset"], "CS2-受伤")
        self.assertEqual(pulse["channel"], "both")
        self.assertEqual(engine.wakes, 1)

    def test_no_wake_when_recently_active(self):
        engine, clock, link = self._engine(e=15)
        engine.last_out_at = clock.t                         # 刚下发过

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 3.0)                  # 3 秒 < 5 秒阈值

        asyncio.run(run())
        self.assertEqual(link.pulses(), [])
        self.assertEqual(link.values("a")[0], 15)

    def test_hold_does_not_repeat_wake(self):
        engine, clock, link = self._engine(e=15)
        engine.last_out_at = clock.t - 10.0                  # 静默很久了

        async def run():
            for _ in range(60):                              # 3 秒，一直维持同一个值
                engine.on_env(True, "steam")
                await drive(engine, clock, 0.05)

        asyncio.run(run())
        self.assertEqual(len(link.pulses()), 1)              # 只有起步那一下
        self.assertEqual(link.values("a")[-1], 15)

    def test_second_episode_wakes_again(self):
        engine, clock, link = self._engine(e=15)
        engine.wake_after_s = 1.0

        async def run():
            engine.on_env(True, "steam")                     # 第一段
            await drive(engine, clock, 0.2)
            engine.on_env(False, "")
            await drive(engine, clock, 3.0)                  # 静默超过阈值
            engine.on_env(True, "steam")                     # 第二段
            await drive(engine, clock, 0.2)

        asyncio.run(run())
        self.assertEqual(len(link.pulses()), 2)

    def test_idle_never_wakes(self):
        engine, clock, link = self._engine()

        async def run():
            await drive(engine, clock, 3.0)                  # 一直待机，pct=0

        asyncio.run(run())
        self.assertEqual(link.pulses(), [])

    def test_death_always_wakes(self):
        """死亡那一发不赌 App 冷不冷：刚有输出也要打波形。"""
        engine, clock, link = self._engine()
        engine.last_out_at = clock.t                         # 像刚播完持续伤害

        async def run():
            await drive(engine, clock, 0.1)                  # 先空跑几拍
            engine.on_death("IsDead")                        # 立刻死亡
            await drive(engine, clock, 0.1)

        asyncio.run(run())
        self.assertEqual(len(link.pulses()), 1)

    def test_reconnect_resends_strength_and_wakes(self):
        engine, clock, link = self._engine(e=15)

        async def run():
            engine.on_env(True, "steam")
            await drive(engine, clock, 0.1)
            link.reset()
            engine.reset_link_output()
            await drive(engine, clock, 0.05)

        asyncio.run(run())
        self.assertEqual(link.values("a"), [15])
        self.assertEqual(link.values("b"), [15])
        self.assertEqual(len(link.pulses()), 1)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    unittest.main(verbosity=2)
