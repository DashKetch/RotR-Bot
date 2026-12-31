import re
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands

import config
import roblox
from roblox import Fail
from sheet import db

LEVELS = {"everyone": 0, "mod": 1, "admin": 2, "owner": 3}
TIERS = ("mod", "admin", "owner")
DANGEROUS = discord.Permissions(administrator=True, manage_guild=True, manage_roles=True,
                                manage_channels=True, ban_members=True, kick_members=True,
                                moderate_members=True, manage_webhooks=True, mention_everyone=True)

# Defaults only. Change them in the Permissions tab or with /permissions.
_BY_LEVEL = {
    "everyone": "verify|unverify|update|profile|help|medal list|medal view|faction create|faction delete|"
                "faction transfer|faction linkserver|faction addrank|faction delrank|faction invite|"
                "faction setrank|faction kick|faction leave|faction view|division view|subdivision view|"
                "server verifiedrole",
    "mod": "unverify others|update others|status|warn|kick|timeout|check|ban game|ban liftgame|medal award|"
           "medal remove|division assign|division remove|subdivision assign|subdivision remove|game servers|"
           "game find|server list|group roles|group requests|group accept|group decline|autorole list",
    "admin": "xp|ban community|ban liftcommunity|medal create|medal edit|medal delete|division create|"
             "division edit|division delete|division addrank|division delrank|subdivision create|"
             "subdivision edit|subdivision delete|subdivision addrank|subdivision delrank|readroles|"
             "game shutdown|faction override|server register|settings logchannel|settings show|"
             "permissions list|group link|group setrank|group promote|group demote|group removerole|"
             "autorole add|autorole remove|autorole match",
    "owner": "settings staffrole|permissions set|permissions allow|permissions unallow",
}
DEFAULTS = {cmd: level for level, cmds in _BY_LEVEL.items() for cmd in cmds.split("|")}
LOCKED = set(_BY_LEVEL["owner"].split("|"))  # can't be changed, so you can't lock yourself out


def stamp(seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M UTC")


def ids(text):
    return {int(x) for x in re.findall(r"\d+", str(text))}


async def server_setting(guild_id, key):
    row = await db.find("Bot Settings", **{"Server ID": guild_id, "Key": key})
    return int(row["Value"]) if row and row["Value"].isdigit() else None


async def setting(key):
    return await server_setting(config.MAIN_GUILD_ID, key)


async def set_setting(key, value):
    await db.upsert("Bot Settings", {"Server ID": config.MAIN_GUILD_ID, "Key": key}, {"Value": value})


def main_member(client, user_id):
    guild = client.get_guild(config.MAIN_GUILD_ID)
    return guild and guild.get_member(user_id)


async def tier(client, user_id):
    """Staff level, always read from the main server so other servers can't grant it."""
    member = main_member(client, user_id)
    if not member:
        return 0
    if member.id == member.guild.owner_id or member.guild_permissions.administrator:
        return 3
    roles = {r.id for r in member.roles}
    for name in reversed(TIERS):
        if await setting(f"{name}_role") in roles:
            return LEVELS[name]
    return 0


DEV_ROLE_ID = getattr(config, "DEV_ROLE_ID", 1587081366221095025)
DEV_GROUPS = ("log", "bug", "todo")


async def is_dev(client, user_id):
    """Holds the developer role or any role above it."""
    role_id = await setting("dev_role") or DEV_ROLE_ID
    for guild in client.guilds:
        if role := guild.get_role(role_id):
            member = guild.get_member(user_id)
            return bool(member) and (member.id == guild.owner_id or member.top_role >= role)
    return False


async def allowed(i, command=None):
    command = command or i.command.qualified_name
    if command.split()[0] in DEV_GROUPS:  # developer role only, even for bot owners
        return await is_dev(i.client, i.user.id)
    level, extra = DEFAULTS.get(command, "owner"), set()
    if command not in LOCKED and (row := await db.find("Permissions", Command=command)):
        level = row["Level"].strip().lower()
        extra = ids(row["Allowed Roles"])
    if await tier(i.client, i.user.id) >= LEVELS.get(level, 3):  # typos fall back to owner
        return True
    member = main_member(i.client, i.user.id)
    return bool(member and extra & {r.id for r in member.roles})


async def need(i, command=None):
    if not await allowed(i, command):
        raise Fail("You don't have permission to do that.")


async def gate(i, private=True):
    """Every command starts here: acknowledge, then check permission."""
    await i.response.defer(ephemeral=private)
    await need(i)


async def outranks(i, target_id):
    if target_id in (i.client.user.id, i.user.id):
        raise Fail("You can't do that to that account.")
    theirs = await tier(i.client, target_id)
    if theirs and theirs >= await tier(i.client, i.user.id):
        raise Fail("You can't do that to someone at or above your staff level.")


async def safe_role(role):
    """Stops auto-assigned roles from being used to hand out powers."""
    if not role:
        return
    blocked = {await setting(f"{n}_role") for n in TIERS}
    for row in await db.rows("Permissions"):
        blocked |= ids(row["Allowed Roles"])
    if role.id in blocked or role.permissions.value & DANGEROUS.value or not role.is_assignable():
        raise Fail(f"{role.name} is a privileged role, or is above my highest role.")


async def player(discord_id):
    return await db.find("Players", **{"Discord ID": discord_id}) or {}


async def save_player(discord_id, **fields):
    await db.upsert("Players", {"Discord ID": discord_id}, {k.replace("_", " "): v for k, v in fields.items()})


async def active_bans(discord_id=None, roblox_id=None):
    return [b for b in await db.rows("Bans", Active="Yes")
            if (discord_id and b["Discord ID"] == str(discord_id))
            or (roblox_id and b["Roblox ID"] == str(roblox_id))]


async def refresh_ban(discord_id):
    data = await player(discord_id)
    kinds = {b["Type"] for b in await active_bans(discord_id, data.get("Roblox ID"))}
    value = "Community" if "Community" in kinds else "Game" if kinds else ""
    if value != data.get("Ban", ""):
        await save_player(discord_id, Ban=value)


KINDS = {"Faction": ("Faction", "Rank", "Extra Factions"),
         "Division": ("Division", "Division Rank", "Extra Divisions")}


def pairs(text):
    """{unit: rank} from a cell like 'Name: Rank; Other'."""
    out = {}
    for part in text.split(";"):
        name, _, rank = part.partition(":")
        if name.strip():
            out[name.strip()] = rank.strip()
    return out


def subs_of(data):
    return pairs(data.get("Subdivisions", ""))


def units_in(data, kind):
    """Every faction or division the player is in, main one first."""
    name_col, rank_col, extra_col = KINDS[kind]
    main = {data[name_col]: data.get(rank_col, "")} if data.get(name_col) else {}
    return main | pairs(data.get(extra_col, ""))


def cells(kind, units):
    name_col, rank_col, extra_col = KINDS[kind]
    items = list(units.items())
    name, rank = items[0] if items else ("", "")
    return {name_col: name, rank_col: rank, extra_col: subs_text(dict(items[1:]))}


def subs_text(subs):
    return "; ".join(f"{name}: {rank}" if rank else name for name, rank in subs.items())


def units_of(data):
    """{unit name (lowercase): rank} for every faction, division and subdivision."""
    units = units_in(data, "Faction") | units_in(data, "Division") | subs_of(data)
    return {name.casefold(): rank for name, rank in units.items()}


async def can_multi(data):
    """Anyone ranked above Management Intern may be in several factions and divisions."""
    main = await setting("main_group")
    if not main:
        return False
    ranks = roblox.chain(await roblox.group_roles(main))
    intern = next((r for r in ranks if r["name"].casefold() == "management intern"), None)
    held = {p.strip() for p in data.get("Group Roles", "").split(",")}
    return bool(intern) and any(r["rank"] > intern["rank"] and r["id"] in held for r in ranks)


async def approved(data):
    """Linked, and in the main group if one is set."""
    return bool(data.get("Roblox ID")) and (not await setting("main_group") or bool(data.get("Group Roles")))


async def ranks_of(unit):
    """Rank names, highest first: from the Roblox group if there is one, else the Ranks column."""
    if unit["Group ID"]:
        return [r["name"] for r in roblox.chain(await roblox.group_roles(unit["Group ID"]))[::-1]]
    return [r.strip() for r in unit["Ranks"].split(";") if r.strip()]


async def unit_roles():
    """{unit name (lowercase): main server role ID} for divisions and subdivisions."""
    return {r["Linked To"].casefold(): int(r["Role ID"]) for r in await db.rows("Servers")
            if r["Type"] in ("Division", "Subdivision") and r["Role ID"].isdigit()}


async def group_rank_name(group_id, uid):
    """None if not in the group, else their highest rank there."""
    held = await roblox.member_roles(group_id, uid)
    if held is None:
        return None
    ranks = [r for r in roblox.chain(await roblox.group_roles(group_id)) if r["id"] in held and not r["extra"]]
    return ranks[-1]["name"] if ranks else ""


async def group_sync(discord_id):
    """Reads every linked Roblox group into the player's record. sync_member then applies it."""
    data = await player(discord_id)
    uid = data.get("Roblox ID")
    if not uid:
        return
    fields = {}
    if main := await setting("main_group"):
        held = await roblox.member_roles(main, uid) or set()
        ranks = [r for r in roblox.chain(await roblox.group_roles(main)) if r["id"] in held and not r["extra"]]
        if len(ranks) > 1:
            held = held - {ranks[0]["id"]}  # Cadet only while they hold no higher rank
        fields["Group Roles"] = ", ".join(sorted(held))
        fields["Group Rank"] = ranks[-1]["name"] if ranks else ""

    current = units_in(data, "Division")
    multi = await can_multi(data | fields)
    grouped = sorted((d for d in await db.rows("Factions", Type="Division") if d["Group ID"]),
                     key=lambda d: d["Name"] != data.get("Division"))  # main division first
    found = {}
    for d in grouped:
        rank = await group_rank_name(d["Group ID"], uid)
        if rank is not None:
            found[d["Name"]] = rank
            if not multi:
                break
    linked = {d["Name"] for d in grouped}
    if multi:
        units = {n: found.get(n, r) for n, r in current.items() if n not in linked or n in found} | found
    else:
        extras = {n: r for n, r in current.items() if n != data.get("Division") and n not in found}
        keep = data.get("Division")
        main_unit = found or ({keep: current[keep]} if keep and keep not in linked else {})
        units = main_unit | extras
    if units != current:
        fields |= cells("Division", units)

    subs = subs_of(data)
    for d in await db.rows("Factions", Type="Subdivision"):
        if d["Group ID"]:
            rank = await group_rank_name(d["Group ID"], uid)
            if rank is None:
                subs.pop(d["Name"], None)
            else:
                subs[d["Name"]] = rank
    fields["Subdivisions"] = subs_text(subs)

    if any(str(data.get(k, "")) != v for k, v in fields.items()):
        await db.upsert("Players", {"Discord ID": discord_id}, fields)


async def try_group_sync(discord_id):
    """Like group_sync, but returns problems instead of failing the whole command."""
    try:
        await group_sync(discord_id)
        return []
    except Fail as e:
        return [f"Group sync failed: {e}"]


async def auto_role_ids():
    return set().union(*(ids(a["Role ID"]) for a in await db.rows("Auto Roles")))


async def strip_ranks(roblox_id):
    """Removes all group roles and pending join requests. API keys can't kick or group-ban."""
    groups = [d["Group ID"] for d in await db.rows("Factions") if d["Group ID"] and d["Type"] != "Faction"]
    if main := await setting("main_group"):
        groups.insert(0, main)
    removed, failed = 0, []
    for group_id in groups:
        try:
            ranks = roblox.chain(await roblox.group_roles(group_id))
            held = await roblox.member_roles(group_id, roblox_id)
            for r in ranks[1:]:
                if held and r["id"] in held:
                    await roblox.set_role(group_id, roblox_id, r["id"], add=False)
                    removed += 1
            for request_id, _ in await roblox.join_requests(group_id, roblox_id):
                await roblox.answer_request(group_id, request_id, accept=False)
        except Fail as e:
            failed.append(f"group {group_id}: {e}")
    if not groups:
        return "No groups linked."
    return (f"Removed {removed} group role(s). Kick or ban them from the group on Roblox by hand."
            + (f" Problems: {'; '.join(failed)}" if failed else ""))


async def sync_member(client, discord_id, stale=(), left=()):
    """Applies nickname and roles in every server. Returns a list of problems.

    stale: main server role IDs to take off. left: units they were just removed from.
    """
    data, problems = await player(discord_id), []
    verified_player = bool(data.get("Roblox ID"))
    mine, left = units_of(data), {x.casefold() for x in left}
    by_unit = await unit_roles()
    main_wanted = {rid for name, rid in by_unit.items() if name in mine}
    main_managed = set(stale)
    if verified_player:  # never strip hand-given roles from unverified members
        held = ids(data.get("Group Roles", ""))
        auto = await db.rows("Auto Roles")
        main_managed |= set(by_unit.values()) | await auto_role_ids()
        main_wanted = main_wanted.union(*(ids(a["Role ID"]) for a in auto if ids(a["Group Role ID"]) & held))
    units = {u["Server ID"]: u for u in await db.rows("Factions") if u["Server ID"]}

    for guild in client.guilds:
        member = guild.get_member(discord_id)
        if not member:
            continue
        add, remove = set(), set()
        if guild.id == config.MAIN_GUILD_ID:
            add = {r for r in map(guild.get_role, main_wanted) if r}
            remove = {r for r in map(guild.get_role, main_managed - main_wanted) if r}
        elif unit := units.get(str(guild.id)):  # rank roles here are matched by name
            name = unit["Name"].casefold()
            if name in mine or name in left:
                try:
                    ranks = {r.casefold() for r in await ranks_of(unit)}
                except Fail as e:
                    ranks = set()
                    problems.append(str(e))
                rank = mine.get(name, "").casefold()
                for role in guild.roles:
                    if role.name.casefold() == rank and rank:
                        if unit["Type"] == "Faction" and role.permissions.value & DANGEROUS.value:
                            problems.append(f"Didn't give {role.name}: it has staff permissions.")
                        else:
                            add.add(role)
                    elif role.name.casefold() in ranks:
                        remove.add(role)
        ok = await approved(data)
        for key, wanted in (("verified_role", ok), ("unverified_role", not ok)):
            if role := guild.get_role(await server_setting(guild.id, key) or 0):
                (add if wanted else remove).add(role)
        try:
            if new := [r for r in add if r not in member.roles]:
                await member.add_roles(*new)
            if gone := [r for r in remove - add if r in member.roles]:
                await member.remove_roles(*gone)
            if data.get("Roblox Name") and member.nick != data["Roblox Name"]:
                await member.edit(nick=data["Roblox Name"])
        except discord.HTTPException:
            problems.append(f"Couldn't fully update in {guild.name} (my role may be too low).")
    return problems


async def log(client, action, text, kind="moderation"):
    """'commands' and 'members' logs only post if they have their own channel."""
    key = "log_channel" if kind == "moderation" else f"log_channel_{kind}"
    channel = client.get_channel(await setting(key) or 0)
    if channel:
        await channel.send(embed=discord.Embed(title=action, description=text[:4000]).set_footer(text=stamp()))


async def reply(i, text):
    await i.followup.send(text[:2000] or "Nothing to show.")


def names(tab, **match):
    async def complete(i, current):
        rows = await db.rows(tab, **match)
        return [app_commands.Choice(name=r["Name"], value=r["Name"])
                for r in rows if current.casefold() in r["Name"].casefold()][:25]
    return complete
