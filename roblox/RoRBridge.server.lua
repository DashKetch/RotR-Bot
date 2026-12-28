--!strict
-- ServerScriptService. Reports this server to the bot and listens for commands.
local HS, MS, MSS, PL = game:GetService("HttpService"), game:GetService("MessagingService"), game:GetService("MemoryStoreService"), game:GetService("Players")

local Map = MSS:GetSortedMap("RoRServers")
local jobId: string, started: number, closing = game.JobId, os.time(), false
if jobId == "" then return end -- Studio playtest

local function kick(p: Player) p:Kick("This server was shut down by staff.") end

local function beat()
	local list = {}
	for _, p in PL:GetPlayers() do table.insert(list, { id = p.UserId, name = p.Name }) end
	local ok, err = pcall(Map.SetAsync, Map, jobId, { players = list, started = started }, 90)
	if not ok then warn(`[RoRBridge] heartbeat: {err}`) end
end

local ok, err = pcall(MS.SubscribeAsync, MS, "RoRBot", function(msg)
	local data = HS:JSONDecode(msg.Data)
	if data.action ~= "shutdown" or (data.job ~= "all" and data.job ~= jobId) then return end
	closing = true
	for _, p in PL:GetPlayers() do kick(p) end
	if data.job == "all" then task.delay(10, function() closing = false end) end
end)
if not ok then warn(`[RoRBridge] subscribe: {err}`) end

PL.PlayerAdded:Connect(function(p) if closing then kick(p) end end)
game:BindToClose(function() pcall(Map.RemoveAsync, Map, jobId) end)

while true do
	beat()
	task.wait(30)
end
