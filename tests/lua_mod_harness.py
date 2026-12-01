# -*- coding: utf-8 -*-
"""离线跑一遍 mods/ETBDGLab/scripts/main.lua：用 lupa 造一套假的 UE4SS 环境。

验证「清理后的文件还能不能正确产出事件」：稳住整条链路（写文件、JSON 形状、状态机）。
  1. 活着但没掉血   -> 不报持续伤害
  2. 理智在掉       -> env on
  3. 不再掉         -> env off（续期到期）
  4. IsDead 翻 true -> death（且死亡会先收掉持续伤害）
  5. 死亡期间       -> 不重复触发
"""

import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LUA = os.path.join(ROOT, "mods", "ETBDGLab", "scripts", "main.lua")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, ".local", "pylib"))
sys.stdout.reconfigure(encoding="utf-8")

import lupa  # noqa: E402

tmp = tempfile.mkdtemp(prefix="etb_mod_")
os.environ["LOCALAPPDATA"] = tmp
saved = os.path.join(tmp, "EscapeTheBackrooms", "Saved")
os.makedirs(saved, exist_ok=True)
EVENTS = os.path.join(saved, "etb_dghub_events.jsonl")

lua = lupa.LuaRuntime(unpack_returned_tuples=True, encoding=None)
with open(os.path.join(HERE, "ue4ss_stub.lua"), "r", encoding="utf-8") as fh:
    lua.execute(fh.read())
with open(LUA, "r", encoding="utf-8") as fh:
    lua.execute(fh.read())

glob = lua.globals()
if not glob._LOOP:
    raise SystemExit("LoopAsync 没被调用，Lua 没进入轮询")


def text_of(v):
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)


def events():
    if not os.path.exists(EVENTS):
        return []
    with open(EVENTS, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def envs(on):
    return [e for e in events() if e["ev"] == "env" and bool(e.get("on")) is on]


def deaths():
    return [e for e in events() if e["ev"] == "death"]


def wait(cond, max_ticks=80):
    for _ in range(max_ticks):
        if cond():
            return True
        glob._LOOP()
    return cond()


ok = True


def check(name, cond, detail=""):
    global ok
    print(("  [ OK ] " if cond else "  [FAIL] ") + name + (("  " + detail) if detail else ""))
    if not cond:
        ok = False


print("启动日志：")
for line in glob._LOGS.values():
    print("  " + text_of(line).strip())
glob._LOGS = lua.table()

wait(lambda: False, 30)  # 静默期 PAWN_SETTLE_TICKS(20) + 一次读取节流
check("进关卡后不误报（还没掉血）", envs(True) == [] and deaths() == [])

glob._PAWN.Sanity = 99.5
check("理智下降触发 env on", wait(lambda: len(envs(True)) >= 1, 20),
      json.dumps(envs(True)[:1], ensure_ascii=False))

check("停止受伤后 env off", wait(lambda: len(envs(False)) >= 1, 40))

glob._PAWN.Sanity = 90.0
wait(lambda: False, 4)
glob._PAWN.IsDead = True
check("死亡上升沿产出 death", wait(lambda: len(deaths()) >= 1, 40),
      json.dumps(deaths()[:1], ensure_ascii=False))
check("death 带 src=IsDead", bool(deaths()) and deaths()[0].get("src") == "IsDead")
before = len(deaths())
wait(lambda: False, 20)
check("死亡状态不重复触发", len(deaths()) == before)
check("死亡会把持续伤害收掉", len(envs(False)) >= 2)

print("日志尾部：")
for line in list(glob._LOGS.values())[-6:]:
    print("  " + text_of(line).strip())

print()
print("结果：%s" % ("ALL PASSED" if ok else "有失败项"))
sys.exit(0 if ok else 1)
