import json

import aiohttp

import config

CLOUD = f"https://apis.roblox.com/cloud/v2/universes/{config.UNIVERSE_ID}"


class Fail(Exception):
    """An error whose message is safe to show the user."""


async def _request(method, url, cloud=False, **kwargs):
    headers = {}
    if cloud:
        if config.ROBLOX_API in ("", "None"):
            raise Fail("No Roblox API key is set in config.py.")
        headers["x-api-key"] = config.ROBLOX_API
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        async with session.request(method, url, headers=headers, **kwargs) as res:
            if res.status >= 400:
                raise Fail(f"Roblox returned {res.status}: {(await res.text())[:300]}")
            return await res.json(content_type=None) or {}


async def user_by_name(name):
    data = await _request("POST", "https://users.roblox.com/v1/usernames/users",
                          json={"usernames": [name], "excludeBannedUsers": True})
    if not data["data"]:
        raise Fail(f"No Roblox user called `{name}`.")
    return data["data"][0]["id"], data["data"][0]["name"]


async def user(user_id):
    return await _request("GET", f"https://users.roblox.com/v1/users/{int(user_id)}")


async def group_ranks(user_id):
    """{group_id: rank number} for every group the user is in."""
    data = await _request("GET", f"https://groups.roblox.com/v2/users/{int(user_id)}/groups/roles")
    return {str(g["group"]["id"]): g["role"]["rank"] for g in data["data"]}


async def set_ban(user_id, active, reason, seconds=0):
    url = f"{CLOUD}/user-restrictions/{int(user_id)}"
    restriction = {"active": active}
    if active:  # no duration means permanent
        restriction |= {"privateReason": reason, "displayReason": reason, "excludeAltAccounts": False}
        if seconds:
            restriction["duration"] = f"{seconds}s"
    await _request("PATCH", url, cloud=True, params={"updateMask": "gameJoinRestriction"},
                   json={"gameJoinRestriction": restriction})
    # a key without write access can "succeed" and change nothing, so read it back
    now = await _request("GET", url, cloud=True)
    if now.get("gameJoinRestriction", {}).get("active", False) != active:
        raise Fail("Game ban did not apply. Check the API key has user-restriction write access.")


async def publish(data):
    await _request("POST", f"{CLOUD}:publishMessage", cloud=True,
                   json={"topic": "RoRBot", "message": json.dumps(data)})


async def servers():
    """[(job_id, {started, players: [{id, name}]})], written by roblox/RoRBridge.server.lua"""
    out, params = [], {"maxPageSize": 100}
    while True:
        data = await _request("GET", f"{CLOUD}/memory-store/sorted-maps/RoRServers/items", cloud=True, params=params)
        for item in data.get("items") or data.get("memoryStoreSortedMapItems") or []:
            value = item["value"]
            players = value.get("players") or []  # an empty Luau table may arrive as {}
            out.append((item["id"], {**value, "players": list(players)}))
        if not data.get("nextPageToken"):
            return out
        params["pageToken"] = data["nextPageToken"]
