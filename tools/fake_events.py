# -*- coding: utf-8 -*-
"""假事件源：不装游戏也能验证 DGHub 插件。

  python tools/fake_events.py death [死因]
  python tools/fake_events.py env on|off [原因]
  python tools/fake_events.py envloop 5          # 持续 5 秒，每 0.2 秒续期一次
  python tools/fake_events.py path               # 打印事件文件路径

事件格式与游戏模组写出的完全一样，插件分不清真假。
"""

import json
import os
import sys
import time

DEFAULT_PATH = r"%LOCALAPPDATA%\EscapeTheBackrooms\Saved\etb_dghub_events.jsonl"


def events_path():
    return os.path.expandvars(os.environ.get("ETB_EVENTS_PATH", DEFAULT_PATH))


def emit(obj):
    path = events_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    print("-> %s" % json.dumps(obj, ensure_ascii=False))


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def main(argv):
    cmd = (argv[1] if len(argv) > 1 else "").lower()
    arg = argv[2] if len(argv) > 2 else ""

    if cmd == "path":
        print(events_path())
        return 0
    if cmd == "death":
        emit({"ev": "death", "t": now(), "src": "fake", "cause": arg or "fake"})
        return 0
    if cmd == "env":
        on = arg.lower() != "off"
        emit({"ev": "env", "t": now(), "on": on, "cause": (argv[3] if len(argv) > 3 else "steam") if on else ""})
        return 0
    if cmd == "envloop":
        seconds = float(arg or 5)
        end = time.monotonic() + seconds
        emit({"ev": "env", "t": now(), "on": True, "cause": "steam"})
        while time.monotonic() < end:
            time.sleep(0.2)
            emit({"ev": "env", "t": now(), "on": True, "cause": "steam"})
        emit({"ev": "env", "t": now(), "on": False, "cause": ""})
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
