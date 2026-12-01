# -*- coding: utf-8 -*-
"""用 lupa 预编译 Lua 脚本，装进游戏前抓语法错。"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYPATH = os.path.join(ROOT, ".local", "pylib")
if PYPATH not in sys.path:
    sys.path.insert(0, PYPATH)


def collect(argv):
    if argv:
        return argv
    found = []
    for base, _, files in os.walk(os.path.join(ROOT, "mods")):
        for name in files:
            if name.endswith(".lua"):
                found.append(os.path.join(base, name))
    return sorted(found)


def main(argv):
    try:
        import lupa
    except ImportError:
        print("缺少 lupa：%s 下没有，先下载 wheel 解压进去" % PYPATH)
        return 2

    files = collect(argv)
    if not files:
        print("没找到 .lua 文件")
        return 2

    lua = lupa.LuaRuntime()
    print("检查器：lupa %s / %s" % (lupa.__version__, lua.eval("_VERSION")))
    bad = 0
    for path in files:
        with open(path, "r", encoding="utf-8") as handle:
            source = handle.read()
        try:
            lua.compile(source, path)
        except Exception as exc:
            bad += 1
            print("  [FAIL] %s\n         %s" % (path, str(exc).replace("\n", " ")))
        else:
            print("  [ OK ] %s  (%d 行)" % (path, source.count("\n") + 1))
    print()
    print("结果：%s" % ("全都过" if not bad else "%d 个文件有语法错" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
