PropertyTypes = {
  FloatProperty = "FloatProperty", IntProperty = "IntProperty",
  DoubleProperty = "DoubleProperty", BoolProperty = "BoolProperty",
}
_PAWN = { IsDead = false, HasBeenKilled = false, Sanity = 100.0 }
_PC = nil
_LOGS = {}
_LOOP = nil
_KEYS = {}

local CLASS = {}
function CLASS:GetFullName()
  return "BlueprintGeneratedClass /Game/Game/BPCharacter_Demo.BPCharacter_Demo_C"
end
function CLASS:GetSuperStruct() return nil end
function CLASS:ForEachProperty(cb)
  local props = {
    { name = "IsDead", kind = "BoolProperty" },
    { name = "HasBeenKilled", kind = "BoolProperty" },
    { name = "Sanity", kind = "FloatProperty" },
  }
  for _, p in ipairs(props) do
    cb({
      GetFName = function() return { ToString = function() return p.name end } end,
      IsA = function(_, k) return k == p.kind end,
    })
  end
end

function _PAWN:GetFullName() return "BPCharacter_Demo_C_2147481000" end
function _PAWN:GetClass() return CLASS end
function _PAWN:IsValid() return true end

_PC = { IsLocalController = function() return true end }
_PC.Pawn = _PAWN

function FindAllOf(cls)
  if cls == "PlayerController" then
    return { _PC }
  end
  return { _PAWN }
end

function ExecuteInGameThread(fn) fn() end
function LoopAsync(ms, cb) _LOOP = cb end
function RegisterKeyBind(key, fn) _KEYS[key] = fn end
Key = { F5 = "F5", F6 = "F6", F7 = "F7" }
function print(t) _LOGS[#_LOGS + 1] = tostring(t) end
