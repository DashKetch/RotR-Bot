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
                "faction setrank|faction kick|faction leave|faction view|division view|server verifiedrole",
    "mod": "unverify others|update others|status|warn|kick|timeout|check|ban game|ban liftgame|"
           "medal award|medal remove|division assign|division remove|game servers|game find|server list|"
           "group roles|group requests|group accept|group decline|autorole list",
    "admin": "xp|ban community|ban liftcommunity|medal create|medal edit|medal delete|division create|"
             "division delete|division addrank|division delrank|game shutdown|faction override|"
             "server register|settings logchannel|settings show|permissions list|group link|group setrank|"
             "group promote|group demote|group removerole|autorole add|autorole remove|autorole match",
    "owner": "settings staffrole|permissions set|permissions allow|permissions unallow",
}
DEFAULTS = {cmd: level for level, cmds in _BY_LEVEL.items() for cmd in cmds.split("|")}
LOCKED = set(_BY_LEVEL["owner"].split("|"))  # can't be changed, so you can't lock yourself out


def stamp(seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M UTC")


def ids(text):
    return {int(x) for x in re.findall(r"\d+", str(text))}


async def setting(key):
    row = await db.find("Bot Settings", **{"Server ID": config.MAIN_GUILD_ID, "Key": key})
    return int(row["Value"]) if row and row["Value"].isdigit() else None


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


async def allowed(i, command=None):
    command = command or i.command.qualified_name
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


async def group_sync(discord_id):
    """Reads Roblox group roles into the player's record. sync_member then applies them."""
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

    linked = [d for d in await db.rows("Factions", Type="Division") if d["Group ID"]]
    for d in linked:
        held = await roblox.member_roles(d["Group ID"], uid)
        if held is None:
            if data.get("Division") == d["Name"]:  # left that division's group
                fields |= {"Division": "", "Division Rank": ""}
            continue
        numbers = {str(r["rank"]) for r in await roblox.group_roles(d["Group ID"]) if r["id"] in held}
        ranks = sorted((r for r in await db.rows("Ranks", Faction=d["Name"]) if r["Group Rank"] in numbers),
                       key=lambda r: int(r["Group Rank"]))
        fields |= {"Division": d["Name"], "Division Rank": ranks[-1]["Rank"] if ranks else ""}
        break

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
    groups = [d["Group ID"] for d in await db.rows("Factions", Type="Division") if d["Group ID"]]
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


async def sync_member(client, discord_id, stale=()):
    """Applies nickname and roles in every server. Returns a list of problems."""
    data, problems = await player(discord_id), []
    groups, ranks = await db.rows("Factions"), await db.rows("Ranks")
    managed = set(stale).union(*(ids(r["Role ID"]) for r in groups + ranks))
    wanted = set()
    if data.get("Roblox ID"):  # never strip hand-given roles from unverified members
        held = ids(data.get("Group Roles", ""))
        auto = await db.rows("Auto Roles")
        managed |= await auto_role_ids()
        wanted = wanted.union(*(ids(a["Role ID"]) for a in auto if ids(a["Group Role ID"]) & held))
    for group_col, rank_col in (("Faction", "Rank"), ("Division", "Division Rank")):
        name = (data.get(group_col) or "").casefold()
        rank = (data.get(rank_col) or "").casefold()
        wanted = wanted.union(*(ids(g["Role ID"]) for g in groups if g["Name"].casefold() == name),
                              *(ids(r["Role ID"]) for r in ranks
                                if (r["Faction"].casefold(), r["Rank"].casefold()) == (name, rank)))

    for guild in client.guilds:
        member = guild.get_member(discord_id)
        if not member:
            continue
        server = await db.find("Servers", **{"Server ID": guild.id}) or {}
        verified = guild.get_role(int(server.get("Verified Role ID") or 0))
        add = [r for r in map(guild.get_role, wanted) if r]
        remove = [r for r in map(guild.get_role, managed - wanted) if r]
        if verified:
            (add if data.get("Roblox ID") else remove).append(verified)
        try:
            if add := [r for r in add if r not in member.roles]:
                await member.add_roles(*add)
            if remove := [r for r in remove if r in member.roles]:
                await member.remove_roles(*remove)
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
