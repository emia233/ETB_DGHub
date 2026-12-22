# 逃离后室

把《Escape the Backrooms》的死亡与持续伤害，按各通道上限的百分比输出到 DGHub 已连接的设备（郊狼及其他 DGHub 设备通用）。

## 原理

- 游戏侧：UE4SS Lua 每 50ms 读取本地玩家 Pawn 的死亡状态，并跟踪数值字段下降判断持续伤害；把事件写成 JSONL 行。
- 插件侧：读取事件文件，换算成强度曲线（死亡：初始强度 → 爬升 → 保持 → 归零；持续伤害：保持强度），按百分比通过 DGHub 插件 WebSocket 下发。
- 平时沿用 App 自选波形；仅在从 0 起播时补一记唤醒波形。

## 使用

1. 安装 [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS/releases)：把 `dwmapi.dll` 和 `ue4ss\` 放到 `<游戏目录>\EscapeTheBackrooms\Binaries\Win64\`。

   ![Win64 目录：应有 ue4ss 文件夹和 dwmapi.dll](assets/install-1-win64.png)

2. 把 `mods\ETBDGLab` 整个文件夹复制到 `<游戏目录>\EscapeTheBackrooms\Binaries\Win64\ue4ss\Mods\ETBDGLab\`（需包含 `enabled.txt` 与 `scripts\main.lua`，目录层级不能错）。

   ![Mods 目录：出现 ETBDGLab 文件夹](assets/install-2-mods.png)

3. 将 `etb_dghub` 插件文件夹放入 DGHub 的 `plugins` 目录（或通过插件中心安装），启用后在配置面板调整强度、时间与通道，手机扫码连接设备，进入游戏即可。

**事件文件**：模组默认写到 `%LOCALAPPDATA%\EscapeTheBackrooms\Saved\etb_dghub_events.jsonl`，插件默认读同一路径。若自动识别不到，在 DGHub 插件配置 →「数据源（一般不用改）」→「事件文件」手动填写实际路径，并保证与模组写出的路径一致（模组脚本顶部 `EVENTS_PATH_OVERRIDE` 可指定绝对路径）。

**配置**：死亡最大强度、缓死初始强度、持续伤害强度（均为该通道上限的百分比）、上升时间、保持时间、使用通道（A/B/AB）、事件文件路径、持续伤害开关、调试日志。

## 许可

MIT License，见 [LICENSE](LICENSE)。
