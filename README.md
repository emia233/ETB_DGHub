# 逃离后室

把《Escape the Backrooms》的死亡与持续伤害变成设备强度。连接、扫码、设备上限全交给 [DGHub](https://www.dghub.top/2.0) 与手机 App，本仓库只做两件事：

| 部分 | 路径 | 作用 |
|---|---|---|
| 游戏侧模组 | `mods/ETBDGLab/` | UE4SS Lua，判断「死了 / 正在受伤」，写事件行 |
| DGHub 插件 | `main.py` + `manifest.json` | 读事件行，按曲线换算成强度推给 DGHub |

**不发波形**，波形沿用手机 App 里你自己选的那个。强度按**各通道自己的上限**算百分比，所以 DGHub 支持什么设备就打到什么设备。

## 安装

**游戏侧**：先装好 UE4SS（`EscapeTheBackrooms\Binaries\Win64\dwmapi.dll` + `ue4ss\`），再把 `mods\ETBDGLab` 整个文件夹复制到 `<游戏目录>\EscapeTheBackrooms\Binaries\Win64\ue4ss\Mods\ETBDGLab\`，重启游戏。层级错一层，UE4SS 会静默不加载。

进关卡后 `UE4SS.log` 应出现 `[ETB_DGLAB] 事件端启动，事件文件 = …etb_dghub_events.jsonl`。游戏内按键：`F5` 手动开关持续伤害、`F6` 诊断、`F7` 手动打一发死亡。

**DGHub 侧**：把整个目录复制到 `D:\DGHub\DGHub\plugins\etb_dghub\`（或打包 zip 后在插件中心导入），启用后列表里显示为 **逃离后室**。

## 配置（DGHub 界面里改）

| 配置项 | 默认 | 含义 |
|---|---|---|
| 死亡最大强度 | 30% | 死亡曲线爬到顶的强度 |
| 缓死初始强度 | 10% | 被实体抓住 / 喝红药水那一刻的起始强度 |
| 持续伤害强度 | 15% | 蒸汽、细菌水池、笑魇在场抽理智时保持的强度 |
| 上升时间 | 0.8 s | 初始强度爬到最大强度的耗时 |
| 死亡保持时间 | 2.0 s | 爬到顶后维持多久，之后直接归零 |
| 使用通道 | AB 双通道 | 选 A / B 只给那一条强度，另一条显式发 0 |
| 事件文件 | `%LOCALAPPDATA%\EscapeTheBackrooms\Saved\etb_dghub_events.jsonl` | 与模组写出的同一路径 |
| 启用持续伤害 / 调试日志 | 开 / 关 | |

百分比是**该通道自己的上限**的百分比（A、B 上限可以不同）：上限 80 时 30% = 24，上限 200 时 30% = 60。

选单通道时另一条显式发 0 是必须的：实测只要有一条通道从没被插件命令过，手机端会把整条命令丢掉。

## 手感

```
被处决 / 红药水 / 坠落 / 烟花： 10% → 0.8s 爬到 30% → 保持 2.0s → 归零
蒸汽 / 细菌水池 / 笑魇在场：     15% 常亮，离开归零；期间死亡立刻收掉改走死亡曲线
```

模组每秒最多发一次「我还在受伤」，插件 1.5 秒收不到续期就归零——游戏崩了也不会一直电着。

**开头那一记波形**：手机 App 在没有波形播放时会把纯强度命令静默丢掉，所以从 0 重新输出时会先发一条 `pulse`（0.5 秒、不改强度）把 App 叫醒，紧接着发强度；持续输出途中不再打扰。详见 `DGHub-V4强度失效问题说明.md`。

## 已知限制

- 强度层**取最大值不相加**：和 CS2 / keyboard 等插件同时开时谁高听谁的。
- 「正在受伤」是启发式：Pawn 上名字像受伤的数值字段在下降（`ENV_KEYWORDS`），不是官方接口。
- 「被抓住那一刻」没有信号：实体处决与 `IsDead` 同帧，只能从死亡瞬间开始爬。

## 开发

```bash
python tests/test_engine.py       # 插件引擎自检：不用游戏、不用 DGHub、不用设备
python tests/lua_mod_harness.py   # 模组自检：lupa 造假 UE4SS 跑 main.lua
python tools/luacheck.py          # Lua 只编译不执行，装进游戏前先跑
python tools/fake_events.py death # 假事件源：death / env on|off / envloop 5
```

后两条需要 `lupa`，放 `.local/pylib`。手起插件：

```bash
set DGHUB_HOST=127.0.0.1 & set DGHUB_PORT=8000
set DGHUB_TOKEN=<GET /api/plugins/_session_token 拿>
python main.py
```

## 排错

| 现象 | 原因 |
|---|---|
| DGHub 里「未运行」 | 插件进程没起来，看 DGHub 日志面板 |
| 启动检查「游戏事件」一直 idle | 模组没装对（层级差一层）或事件文件路径不一致 |
| 游戏里没反应、`UE4SS.log` 无 `[ETB_DGLAB]` | UE4SS 没装对，或 `enabled.txt` 没跟着复制 |
| 强度不动 | 手机没连设备（DGHub 日志写「设备目标不可用，命令已丢弃」） |
| 冷了只能手动拨「屏蔽输出」才有强度 | 唤醒波形被 App 拒了，或 App 卡在更顽固的状态，见上节 |
| 一进关卡就电 | 事件文件堆了历史行？插件启动从末尾读，不重放 |
