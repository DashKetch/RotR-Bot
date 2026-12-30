import json
import time

import aiohttp

import config

CLOUD = f"https://apis.roblox.com/cloud/v2/universes/{config.UNIVERSE_ID}"


class Fail(Exception):
    """An error whose message is safe to show the user."""


async def _request(method, url, cloud=False, group=False, **kwargs):
    headers = {}
    if cloud or group:
        name = "ROBLOX_GROUP_API" if group else "ROBLOX_API"
        key = getattr(config, name, "None")
        if key in ("", "None"):
            raise Fail(f"{name} is not set in config.py.")
        headers["x-api-key"] = key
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


_roles = {}  # group_id -> (time, roles)
GROUPS = "https://apis.roblox.com/cloud/v2/groups"


async def group_roles(group_id):
    """[{id, name, rank}], cached for a minute."""
    cached = _roles.get(group_id)
    if cached and time.monotonic() - cached[0] < 60:
        return cached[1]
    out, params = [], {"maxPageSize": 20}
    while True:
        data = await _request("GET", f"{GROUPS}/{int(group_id)}/roles", group=True, params=params)
        out += [{"id": str(r["id"]), "name": r["displayName"], "rank": r.get("rank", 0)} for r in data["groupRoles"]]
        if not data.get("nextPageToken"):
            break
        params["pageToken"] = data["nextPageToken"]
    _roles[group_id] = (time.monotonic(), out)
    return out


def chain(roles):
    """Real roles, lowest first. Separators are dropped; Special Roles are flagged 'extra'."""
    section, out = "", []
    for r in sorted(roles, key=lambda r: -r["rank"]):
        if r["name"].startswith("---"):
            section = r["name"].lower()
        elif r["rank"] > 0:
            out.append({**r, "extra": "special" in section})
    return out[::-1]


async def member_roles(group_id, user_id):
    """Set of role IDs the user holds, or None if they aren't in the group."""
    data = await _request("GET", f"{GROUPS}/{int(group_id)}/memberships", group=True,
                          params={"filter": f"user == 'users/{int(user_id)}'"})
    if not data.get("groupMemberships"):
        return None
    member = data["groupMemberships"][0]
    held = {path.split("/")[-1] for path in member.get("roles") or [member["role"]]}
    ranks = chain(await group_roles(group_id))
    return held | {ranks[0]["id"]} if ranks else held  # everyone has the base role


async def all_members(group_id):
    """{user_id: set of role IDs} for the whole group."""
    out, params = {}, {"maxPageSize": 100}
    while True:
        data = await _request("GET", f"{GROUPS}/{int(group_id)}/memberships", group=True, params=params)
        for m in data.get("groupMemberships", []):
            out[m["user"].split("/")[-1]] = {p.split("/")[-1] for p in m.get("roles") or [m["role"]]}
        if not data.get("nextPageToken"):
            return out
        params["pageToken"] = data["nextPageToken"]


async def set_role(group_id, user_id, role_id, add=True):
    action = "assignRole" if add else "unassignRole"
    await _request("POST", f"{GROUPS}/{int(group_id)}/memberships/{int(user_id)}:{action}", group=True,
                   json={"role": f"groups/{group_id}/roles/{role_id}"})


async def join_requests(group_id, user_id=None):
    """[(request_id, user_id)]"""
    params = {"maxPageSize": 20}
    if user_id:
        params["filter"] = f"user == 'users/{int(user_id)}'"
    data = await _request("GET", f"{GROUPS}/{int(group_id)}/join-requests", group=True, params=params)
    return [(r["path"].split("/")[-1], r["user"].split("/")[-1]) for r in data.get("groupJoinRequests", [])]


async def answer_request(group_id, request_id, accept):
    action = "accept" if accept else "decline"
    await _request("POST", f"{GROUPS}/{int(group_id)}/join-requests/{request_id}:{action}", group=True, json={})


async def user_groups(user_id):
    """Every group the user is in (public endpoint, no key needed)."""
    data = await _request("GET", f"https://groups.roblox.com/v2/users/{int(user_id)}/groups/roles")
    return [(g["group"]["name"], g["role"]["name"]) for g in data["data"]]


async def about(user_id):
    """Profile About text. The public users endpoint stopped returning it in August 2026."""
    data = await _request("GET", f"https://apis.roblox.com/cloud/v2/users/{int(user_id)}", cloud=True)
    return data.get("about", "")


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
