--[[
    ETB × DG-LAB 事件端：只把「死亡 / 持续伤害」的事实写成事件行，网络与强度控制全在 Python 侧。
    事件文件每行一个 JSON，同时往 UE4SS.log 打兜底标记行。
    按键：F5 手动开关持续伤害 / F6 诊断 / F7 手动打一发死亡事件
]]

-- ==== 可改配置 ============================================================
-- 事件文件默认落在游戏自己的 Saved 目录（%LOCALAPPDATA%\EscapeTheBackrooms\Saved），
-- 换机器、换盘符都不用改；想放别处就把 EVENTS_PATH_OVERRIDE 填成绝对路径。
-- 必须与 DGHub 插件（plugins\etb_dghub）里 events_path 指向同一个文件。
local EVENTS_NAME       = "etb_dghub_events.jsonl"
local EVENTS_PATH_OVERRIDE = ""
-- 过渡期想新旧两套一起用：填旧文件名 "etb_dglab_events.jsonl"，事件会再写一份到同一个目录。
-- 空字符串 = 不镜像。
local EVENTS_MIRROR_NAME = ""

local function saved_events_path(name)
    local base = nil
    local ok = pcall(function() base = os.getenv("LOCALAPPDATA") end)
    if not ok or base == nil or base == "" then
        return name                  -- 兜底：当前工作目录
    end
    return base .. "\\EscapeTheBackrooms\\Saved\\" .. name
end

local EVENTS_PATH = (EVENTS_PATH_OVERRIDE ~= "") and EVENTS_PATH_OVERRIDE or saved_events_path(EVENTS_NAME)
local EVENTS_MIRROR_PATH = (EVENTS_MIRROR_NAME ~= "") and saved_events_path(EVENTS_MIRROR_NAME) or ""
local POLL_MS     = 50                                          -- 采样间隔
local PAWN_CLASS  = "BPCharacter_Demo_C"                        -- 玩家 Pawn 类
local DEBUG       = true

-- 持续伤害：只认一条线索——Pawn 上名字像「受伤/理智」的数值字段正在下降。
-- 蒸汽、细菌水池、红药水、笑魇都走这一条，命中就续 ENV_HOLD_MS，掉完就结束。
local ENV_PROBE     = true
local ENV_HOLD_MS   = 700        -- 受伤标志有效期：到期没再掉就结束
local ENV_READ_MS   = 200        -- 数值读取节流
local ENV_EMIT_MS   = 200        -- 受伤期间续发 env 事件的间隔
local ENV_DROP_MIN  = 0.01       -- 单次下降超过它才算受伤（滤掉抖动）
local ENV_KW_LIMIT  = 12         -- 最多跟踪多少个字段
local ENV_KEYWORDS  = {
    "sanity", "insan", "oxygen", "health", "damage", "hurt", "injur", "wound",
    "bleed", "drown", "water", "steam", "toxic", "poison", "burn", "fear",
    "pain", "radiat", "stamina", "liquid",
}

-- 缓存 Controller，全量扫描最多每 PAWN_SCAN_MS 一次（遍历对象数组最容易踩到已销毁对象）
local PAWN_SCAN_MS     = 500
local PAWN_SCAN_TICKS  = math.floor((PAWN_SCAN_MS + POLL_MS - 1) / POLL_MS)
-- ==========================================================================

local MOD = "[ETB_DGLAB]"

local last_dead = false
local missing_logged = false
local tick = 0                   -- 采样计数，1 个 tick 约等于 POLL_MS

-- ---------------------------------------------------------------------------
-- 工具
-- ---------------------------------------------------------------------------

local function log(text)
    if DEBUG then
        print(MOD .. " " .. tostring(text) .. "\n")
    end
end

-- os 库在某些 UE4SS 构建里不一定开着，取时间全部走安全包装
local function now_text()
    local ok, value = pcall(function() return os.date("%Y-%m-%dT%H:%M:%S") end)
    if ok and type(value) == "string" then
        return value
    end
    return ""
end

local function now_unix()
    local ok, value = pcall(function() return os.time() end)
    if ok and value ~= nil then
        return value
    end
    return 0
end

-- 死亡事件：所有事件都走这个写入口；EVENTS_MIRROR_PATH 非空时再写一份（过渡期新旧两套并存用）
local function write_event_line(line)
    local ok, err = pcall(function()
        local handle = io.open(EVENTS_PATH, "a")
        if not handle then
            error("io.open failed")
        end
        handle:write(line)
        handle:close()
        if EVENTS_MIRROR_PATH ~= "" then
            local mirror = io.open(EVENTS_MIRROR_PATH, "a")
            if mirror then
                mirror:write(line)
                mirror:close()
            end
        end
    end)
    return ok, err
end

-- src 只是给人看的来源线索（IsDead / HasBeenKilled / keybind），插件不靠它判断
local function append_event(name, src)
    local line = string.format('{"ev":"%s","t":"%s","src":"%s"}\n', name, now_text(), src)
    local ok, err = write_event_line(line)
    print(MOD .. " ETB_DEATH " .. tostring(now_unix()) .. " " .. tostring(name) .. " " .. tostring(src) .. "\n")
    if not ok then
        log("写事件文件失败（靠日志标记兜底）：" .. tostring(err))
    end
    return ok
end

-- 持续伤害事件：on=true 表示「现在正在受伤」，on=false 表示结束
local function emit_env(on, cause)
    local flag = "false"
    if on then
        flag = "true"
    end
    local ok, err = write_event_line(string.format('{"ev":"env","t":"%s","on":%s,"cause":"%s"}\n',
        now_text(), flag, tostring(cause or "")))
    print(MOD .. " ETB_ENV " .. (on and "on" or "off") .. " " .. tostring(cause or "") .. "\n")
    if not ok then
        log("写持续伤害事件失败：" .. tostring(err))
    end
    return ok
end

local function read_bool(obj, name)
    if obj == nil then
        return nil
    end
    local ok, value = pcall(function() return obj[name] end)
    if ok and type(value) == "boolean" then
        return value
    end
    local ok2, value2 = pcall(function() return obj["Get" .. name](obj) end)
    if ok2 and type(value2) == "boolean" then
        return value2
    end
    return nil
end

local function is_local_controller(pc)
    local ok, value = pcall(function() return pc:IsLocalController() end)
    if ok and value ~= nil then
        return value
    end
    return true
end

local function is_valid(obj)
    if obj == nil then
        return false
    end
    local ok, value = pcall(function() return obj:IsValid() end)
    if ok and value ~= nil then
        return value
    end
    return true
end

-- ---------------------------------------------------------------------------
-- 找本地玩家的 Pawn
-- ---------------------------------------------------------------------------

-- 形如 "BlueprintGeneratedClass /Game/...BPCharacter_Demo_C"；前缀无所谓，只用来做包含匹配与日志
local function class_path_of(obj)
    local ok, cls = pcall(function() return obj:GetClass():GetFullName() end)
    if ok and type(cls) == "string" then
        return cls
    end
    return ""
end

-- 菜单/观战/死亡后都会换成 DefaultPawn 之类，这里只认真正的玩家角色类
local function is_player_pawn(obj)
    if not is_valid(obj) then
        return false
    end
    return string.find(class_path_of(obj), PAWN_CLASS, 1, true) ~= nil
end

local pc_cache = nil             -- 本地 PlayerController（常规路径只走它，不遍历对象数组）
local next_scan_tick = 0         -- 下一次允许全量扫描的 tick（节流）
local last_scan_note = ""

local function pawn_from_controller(pc)
    if not is_valid(pc) then
        return nil
    end
    local pawn = nil
    pcall(function() pawn = pc.Pawn end)
    if is_player_pawn(pawn) then
        return pawn
    end
    return nil
end

local function find_pawn()
    -- 0) 缓存路径：只读 pc.Pawn，完全不碰 FindAllOf
    if pc_cache ~= nil then
        if is_valid(pc_cache) then
            local pawn = pawn_from_controller(pc_cache)
            if pawn ~= nil then
                return pawn, "缓存Controller.Pawn"
            end
        else
            pc_cache = nil
        end
    end
    -- 没缓存 or 缓存失效才扫描，而且节流（死亡/切图期间更不该频繁遍历）
    if tick < next_scan_tick then
        return nil, nil
    end
    next_scan_tick = tick + PAWN_SCAN_TICKS
    last_scan_note = "scan@t" .. tostring(tick)

    -- 1) 本地 PlayerController 的 Pawn（必须过玩家类校验，别把 DefaultPawn 当成玩家）
    local ok, controllers = pcall(function() return FindAllOf("PlayerController") end)
    if ok and controllers then
        for _, pc in ipairs(controllers) do
            if is_local_controller(pc) and pawn_from_controller(pc) ~= nil then
                pc_cache = pc
                return pawn_from_controller(pc), "PlayerController.Pawn(" .. last_scan_note .. ")"
            end
        end
    end
    -- 2) 兜底：按玩家类找（联机时场上会有好几个同类 Pawn，挑 Controller 是本地的那一个）
    local ok2, chars = pcall(function() return FindAllOf(PAWN_CLASS) end)
    if ok2 and chars then
        for _, ch in ipairs(chars) do
            if is_valid(ch) then
                local okc, ctrl = pcall(function() return ch.Controller end)
                if okc and is_valid(ctrl) and is_local_controller(ctrl) then
                    pc_cache = ctrl
                    return ch, "FindAllOf+本地Controller(" .. last_scan_note .. ")"
                end
            end
        end
        if #chars == 1 and is_valid(chars[1]) then
            return chars[1], "FindAllOf(" .. PAWN_CLASS .. ")(" .. last_scan_note .. ")"
        end
    end
    return nil, nil
end

local function read_state(pawn)
    local dead = read_bool(pawn, "IsDead")
    if dead == nil then
        dead = read_bool(pawn, "bIsDead")
    end
    local killed = read_bool(pawn, "HasBeenKilled")
    return dead, killed
end

-- ---------------------------------------------------------------------------
-- 持续伤害探测（蒸汽 / 细菌水池 / 红药水 / 笑魇在场）：字段在掉就算受伤
-- ---------------------------------------------------------------------------

local env_on = false
local env_until = 0              -- 到这个 tick 还没再探测到受伤就结束
local env_cause = ""
local env_emit_at = 0
local env_manual = false         -- F5 手动开关（不进球也能测电击侧）
local env_read_at = -1000000     -- 上次读取的 tick（ENV_READ_MS 节流）

local env_entries = nil          -- 被跟踪的字段：{ {obj=Pawn, name="字段名"}, ... }
local env_obj = nil              -- 字段表属于哪个 Pawn（完整名）
local env_last = {}              -- 字段名 -> 上次读数

local function env_ticks(ms)
    local n = math.floor((ms + POLL_MS - 1) / POLL_MS)
    if n < 1 then
        n = 1
    end
    return n
end

local function is_numeric_prop(prop)
    local ok, yes = pcall(function()
        return prop:IsA(PropertyTypes.FloatProperty)
            or prop:IsA(PropertyTypes.IntProperty)
            or prop:IsA(PropertyTypes.DoubleProperty)
    end)
    return ok and yes
end

local function read_number(obj, name)
    if not is_valid(obj) then
        return nil
    end
    local ok, value = pcall(function() return obj[name] end)
    if ok and type(value) == "number" then
        return value
    end
    local ok2, value2 = pcall(function() return obj["Get" .. name](obj) end)
    if ok2 and type(value2) == "number" then
        return value2
    end
    return nil
end

local function env_scan(pawn)
    env_entries = {}
    local name = nil
    pcall(function() name = pawn:GetFullName() end)
    local cls = nil
    pcall(function() cls = pawn:GetClass() end)
    local depth = 0
    local seen = {}
    while is_valid(cls) and depth < 6 and #env_entries < ENV_KW_LIMIT do
        pcall(function()
            cls:ForEachProperty(function(prop)
                if #env_entries >= ENV_KW_LIMIT then
                    return
                end
                local okn, pname = pcall(function() return prop:GetFName():ToString() end)
                if not okn or pname == nil or pname == "" or seen[pname] then
                    return
                end
                local low = string.lower(pname)
                local hit = false
                for _, key in ipairs(ENV_KEYWORDS) do
                    if string.find(low, key, 1, true) ~= nil then
                        hit = true
                    end
                end
                if not hit or not is_numeric_prop(prop) then
                    return
                end
                seen[pname] = true
                env_entries[#env_entries + 1] = { obj = pawn, name = pname }
            end)
        end)
        depth = depth + 1
        local okc, sup = pcall(function() return cls:GetSuperStruct() end)
        if not okc or not is_valid(sup) then
            break
        end
        cls = sup
    end
    env_obj = name
    env_last = {}
    if #env_entries > 0 then
        local names = {}
        for _, e in ipairs(env_entries) do
            names[#names + 1] = e.name
        end
        log(string.format("持续伤害：跟踪 %d 个数值字段 %s", #env_entries, table.concat(names, ",")))
    else
        log("持续伤害：没找到名字像受伤的数值字段")
    end
end

local function env_drop_cache(reason)
    log("持续伤害：缓存作废（" .. reason .. "），下个 tick 重新认")
    env_entries = nil
    env_obj = nil
    env_last = {}
end

local function env_reset(cause)
    env_until = 0
    env_cause = ""
    if env_on and not env_manual then
        env_on = false
        emit_env(false, cause or "reset")
    end
end

-- 只认一条线索：被跟踪的数值正在下降
local function env_probe(pawn)
    if not ENV_PROBE then
        return
    end
    if (tick - env_read_at) >= env_ticks(ENV_READ_MS) then
        env_read_at = tick
        if is_valid(pawn) then
            local name = nil
            pcall(function() name = pawn:GetFullName() end)
            if env_entries == nil or name ~= env_obj then
                pcall(env_scan, pawn)
            end
            local alive = true
            for _, e in ipairs(env_entries or {}) do
                if not is_valid(e.obj) then
                    alive = false
                    break
                end
            end
            if not alive then
                pcall(env_drop_cache, "字段表里有已销毁对象")
            else
                local worst = nil
                for _, e in ipairs(env_entries or {}) do
                    local value = read_number(e.obj, e.name)
                    if value ~= nil then
                        local prev = env_last[e.name]
                        if prev ~= nil and (prev - value) > ENV_DROP_MIN then
                            worst = string.format("%s %.2f->%.2f", e.name, prev, value)
                        end
                        env_last[e.name] = value
                    end
                end
                if worst ~= nil then
                    env_until = tick + env_ticks(ENV_HOLD_MS)
                    env_cause = worst
                end
            end
        end
    end
    local active = env_manual or (tick <= env_until)
    if active ~= env_on then
        env_on = active
        env_emit_at = tick + env_ticks(ENV_EMIT_MS)
        emit_env(active, env_cause)
        log(string.format("[t%d] 持续伤害 %s（cause=%s）", tick, active and "开始" or "结束", tostring(env_cause)))
    elseif active and tick >= env_emit_at then
        env_emit_at = tick + env_ticks(ENV_EMIT_MS)
        emit_env(true, env_cause)
    end
end

-- ---------------------------------------------------------------------------
-- 采样
-- ---------------------------------------------------------------------------

local sticky_pawn = nil          -- 死亡瞬间 Controller 会脱钩，留住最后那个角色，别漏掉上升沿
local last_pawn_name = nil
-- 换角色 / 换关卡后的静默期：切图时对象正在销毁，这段时间不读属性
local PAWN_SETTLE_TICKS = 20        -- 20 tick x 50ms = 1s
local pawn_settle_until = 0

local function sample()
    tick = tick + 1
    local pawn, how = find_pawn()
    if pawn == nil then
        -- 掉线/脱钩时用最近认到的 Pawn 兜一下（必须先 is_valid）
        if is_valid(sticky_pawn) and is_player_pawn(sticky_pawn) then
            pawn = sticky_pawn
            how = "sticky"
        end
    end
    if pawn == nil then
        if not missing_logged then
            log("还没找到玩家 Pawn（在菜单里？等进了关卡再看）")
            missing_logged = true
        end
        last_dead = false
        return
    end
    missing_logged = false
    if not is_valid(pawn) then
        return
    end
    sticky_pawn = pawn

    -- 换了角色 / 换关卡就清空字段缓存，旧对象已被销毁
    local pawn_name = nil
    pcall(function() pawn_name = pawn:GetFullName() end)
    if pawn_name ~= last_pawn_name then
        last_pawn_name = pawn_name
        pawn_settle_until = tick + PAWN_SETTLE_TICKS
        env_drop_cache("换了角色/关卡")
    end

    local dead, killed = read_state(pawn)
    local now_dead = (dead == true) or (killed == true)
    local settling = tick < pawn_settle_until

    -- 持续伤害只在活着且不在静默期时探测
    if not now_dead and not settling then
        pcall(env_probe, pawn)
    end

    if now_dead and not last_dead then
        local src = (dead == true) and "IsDead" or "HasBeenKilled"
        log(string.format("[t%d] 检测到死亡上升沿（%s，来源 %s）", tick, src, tostring(how)))
        -- 死亡优先：先收掉持续伤害
        pcall(env_reset, "death")
        append_event("death", src)
    elseif not now_dead and last_dead then
        log(string.format("[t%d] 死亡状态解除（复活/重开）", tick))
    end
    last_dead = now_dead
end

-- ---------------------------------------------------------------------------
-- 启动
-- ---------------------------------------------------------------------------

log("事件端启动，事件文件 = " .. EVENTS_PATH .. "，采样 " .. POLL_MS .. "ms")
if EVENTS_MIRROR_PATH ~= "" then
    log("同时镜像写一份到 = " .. EVENTS_MIRROR_PATH .. "（过渡期新旧两套并存）")
end
if not string.find(EVENTS_PATH, ":") then
    log("警告：事件文件不是绝对路径（本机系统里读不到 LOCALAPPDATA？），"
        .. "它会落在游戏进程的当前目录，Python 侧多半找不到。请把 EVENTS_PATH_OVERRIDE 填成绝对路径。")
end
log("Pawn 类 = " .. PAWN_CLASS .. "，持续伤害探测 = " .. tostring(ENV_PROBE)
    .. "（只看 Pawn 自己的字段，掉超过 " .. tostring(ENV_DROP_MIN) .. " 才算受伤）")

local ok_loop, loop_err = pcall(function()
    if type(LoopAsync) ~= "function" then
        error("当前 UE4SS 没有 LoopAsync，请换成含该 API 的版本")
    end
    local first = true
    LoopAsync(POLL_MS, function()
        if first then
            first = false
            log("LoopAsync 已就绪")
        end
        ExecuteInGameThread(sample)
        return false            -- 返回 true 才会停
    end)
end)
if not ok_loop then
    log("启动轮询失败：" .. tostring(loop_err))
end

-- F6：被跟踪的字段 + 现值（判断到底哪个字段在掉）
local function log_env(pawn)
    if env_entries == nil and is_valid(pawn) then
        pcall(env_scan, pawn)
    end
    log(string.format("持续伤害：跟踪 %d 个字段（掉超过 %.2f 才算受伤，续 %.2fs）",
        #(env_entries or {}), ENV_DROP_MIN, ENV_HOLD_MS / 1000.0))
    for _, e in ipairs(env_entries or {}) do
        local value = read_number(e.obj, e.name)
        log(string.format("  %s = %s", e.name,
            value ~= nil and string.format("%.4f", value) or "<读不到>"))
    end
end
local ok_f6, err_f6 = pcall(function()
    RegisterKeyBind(Key.F6, function()
        ExecuteInGameThread(function()
            local pawn, how = find_pawn()
            if pawn == nil then
                pawn = sticky_pawn
                how = "sticky"
            end
            if not is_valid(pawn) then
                log("诊断：找不到 Pawn")
                return
            end
            local dead, killed = read_state(pawn)
            log(string.format("[t%d] 诊断：pawn=%s 类=%s 来源=%s IsDead=%s HasBeenKilled=%s",
                tick, pawn:GetFullName(), class_path_of(pawn), tostring(how),
                tostring(dead), tostring(killed)))
            pcall(log_env, pawn)
        end)
    end)
end)
if not ok_f6 then
    log("F6 热键注册失败（不影响其它功能）：" .. tostring(err_f6))
end

-- F5：手动开关持续伤害（不用真去泡毒水也能测电击侧）
local ok_f5, err_f5 = pcall(function()
    RegisterKeyBind(Key.F5, function()
        ExecuteInGameThread(function()
            env_manual = not env_manual
            log("持续伤害手动" .. (env_manual and "开启" or "关闭") .. "（F5）")
        end)
    end)
end)
if not ok_f5 then
    log("F5 热键注册失败（不影响其它功能）：" .. tostring(err_f5))
end

-- F7：手动触发一次（不用真死也能测联动）
local ok_f7, err_f7 = pcall(function()
    RegisterKeyBind(Key.F7, function()
        log("手动触发（F7）")
        append_event("death", "keybind")
    end)
end)
if not ok_f7 then
    log("F7 热键注册失败（可用控制台 fire 测）：" .. tostring(err_f7))
end
