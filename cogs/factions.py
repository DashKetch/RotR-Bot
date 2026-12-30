import discord
from discord import app_commands
from discord.ext import commands

import config
from core import (allowed, can_multi, cells, gate, log, names, player, ranks_of, reply, safe_role, subs_of,
                  subs_text, sync_member, unit_roles, units_in)
from roblox import Fail
from sheet import db

# Divisions, Subdivisions and player-run Factions share the Factions tab.
Name = app_commands.Range[str, 1, 40]
Text = app_commands.Range[str, 1, 200]


async def get(kind, name):
    row = await db.find("Factions", Name=name, Type=kind)
    if not row:
        raise Fail(f"No {kind.lower()} with that name.")
    return row


async def owned(i, name=None):
    """The faction the user may manage: their own, or any named one for staff."""
    if name:
        row = await get("Faction", name)
        if row["Owner ID"] == str(i.user.id) or await allowed(i, "faction override"):
            return row
        raise Fail("You don't own that faction.")
    row = await db.find("Factions", **{"Owner ID": i.user.id, "Type": "Faction"})
    if not row:
        raise Fail("You don't own a faction.")
    return row


def check_name(name):
    if ";" in name or ":" in name:
        raise Fail("Names can't contain ; or :")


async def add_unit(name, kind, **extra):
    check_name(name)
    if await db.find("Factions", Name=name):
        raise Fail("A faction or division already has that name.")
    await db.append("Factions", {"Name": name, "Type": kind, **extra})


async def set_role(i, kind, name, role):
    """The main server role that shows membership of a division or subdivision."""
    if not role:
        return
    if role.guild.id != config.MAIN_GUILD_ID:
        raise Fail("Run this in the main server to attach a role.")
    await safe_role(role)
    await db.upsert("Servers", {"Linked To": name, "Type": kind}, {"Role ID": role.id})


async def match_rank(unit, rank):
    if not rank:
        return ""
    if unit["Group ID"]:
        raise Fail("Ranks here come from the Roblox group. Change them there, then /update.")
    found = next((r for r in await ranks_of(unit) if r.casefold() == rank.casefold()), None)
    if not found:
        raise Fail("No such rank.")
    return found


async def members_of(kind, name):
    """[(row, rank)] for everyone in the unit."""
    out = []
    for row in await db.rows("Players"):
        units = subs_of(row) if kind == "Subdivision" else units_in(row, kind)
        if name in units:
            out.append((row, units[name]))
    return out


async def set_member(i, kind, user_id, unit="", rank="", drop=""):
    """Add to `unit`, or with no unit take them out of `drop` (everything if blank)."""
    data = await player(user_id)
    old = units_in(data, kind)
    units = dict(old)
    if unit:
        if units and unit not in units and not await can_multi(data):
            units = {}  # only one allowed, so this is a transfer
        units[unit] = rank
    elif drop:
        if units.pop(drop, None) is None:
            raise Fail("They aren't in that one.")
    else:
        units = {}
    gone = [n for n in old if n not in units]
    roles = await unit_roles()
    stale = {roles.get(n.casefold()) for n in gone} - {None}
    await db.upsert("Players", {"Discord ID": user_id}, cells(kind, units))
    await log(i.client, f"{kind} change", f"{i.user.mention} <@{user_id}>: {unit or 'removed ' + ', '.join(gone)} {rank}")
    return await sync_member(i.client, user_id, stale, gone)


async def set_sub(i, user_id, name, rank="", remove=False):
    subs = subs_of(await player(user_id))
    stale = set()
    if remove:
        if subs.pop(name, None) is None:
            raise Fail("They aren't in that subdivision.")
        stale = {(await unit_roles()).get(name.casefold())} - {None}
    else:
        subs[name] = rank
    await db.upsert("Players", {"Discord ID": user_id}, {"Subdivisions": subs_text(subs)})
    await log(i.client, "Subdivision change", f"{i.user.mention} {'removed' if remove else 'set'} <@{user_id}>: {name} {rank}")
    return await sync_member(i.client, user_id, stale, [name] if remove else [])


async def delete_unit(i, kind, unit):
    name = unit["Name"]
    members = await members_of(kind, name)
    stale = {(await unit_roles()).get(name.casefold())} - {None}
    for row, _ in members:
        if kind == "Subdivision":
            subs = subs_of(row)
            subs.pop(name, None)
            changes = {"Subdivisions": subs_text(subs)}
        else:
            units = units_in(row, kind)
            units.pop(name, None)
            changes = cells(kind, units)
        await db.upsert("Players", {"Discord ID": row["Discord ID"]}, changes)
        await sync_member(i.client, int(row["Discord ID"]), stale, [name])
    await db.delete("Factions", Name=name)
    await db.delete("Servers", **{"Linked To": name})
    await log(i.client, f"{kind} deleted", f"{i.user.mention} deleted {name}")


async def add_rank(unit, rank, position):
    check_name(rank)
    if unit["Group ID"]:
        raise Fail("Ranks here come from the Roblox group.")
    ranks = [r for r in await ranks_of(unit) if r.casefold() != rank.casefold()]
    ranks.insert(position - 1 if position else len(ranks), rank)
    await db.upsert("Factions", {"Name": unit["Name"]}, {"Ranks": "; ".join(ranks)})


async def del_rank(i, kind, unit, rank):
    ranks = await ranks_of(unit)
    keep = [r for r in ranks if r.casefold() != rank.casefold()]
    if unit["Group ID"] or len(keep) == len(ranks):
        raise Fail("No such rank to delete.")
    await db.upsert("Factions", {"Name": unit["Name"]}, {"Ranks": "; ".join(keep)})
    for row, held in await members_of(kind, unit["Name"]):
        if held.casefold() == rank.casefold():
            if kind == "Subdivision":
                await set_sub(i, int(row["Discord ID"]), unit["Name"])
            else:
                await set_member(i, kind, int(row["Discord ID"]), unit["Name"])


async def view_unit(i, kind, name):
    await gate(i, private=False)
    if not name:
        rows = await db.rows("Factions", Type=kind)
        return await reply(i, "\n".join(f"**{r['Name']}**: {r['Description']}" for r in rows))
    row = await get(kind, name)
    count = len(await members_of(kind, row["Name"]))
    owner = f"\nOwner: <@{row['Owner ID']}>" if row["Owner ID"] else ""
    await reply(i, f"**{row['Name']}** ({count} members){owner}\n{row['Description']}\n"
                   + "\n".join(f"- {r}" for r in await ranks_of(row)))


class Invite(discord.ui.View):
    def __init__(self, faction, member_id):
        super().__init__(timeout=86400)
        self.faction, self.member_id = faction, member_id

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success)
    async def join(self, i, button):
        if i.user.id != self.member_id:
            return await i.response.send_message("This invite isn't for you.", ephemeral=True)
        await i.response.defer(ephemeral=True, thinking=True)
        data = await player(i.user.id)
        if data.get("Faction") and not await can_multi(data):
            return await reply(i, "Leave your current faction first, then press Join again.")
        if not await db.find("Factions", Name=self.faction, Type="Faction"):
            return await reply(i, "That faction no longer exists.")
        self.stop()
        await set_member(i, "Faction", i.user.id, self.faction)
        await reply(i, f"You joined {self.faction}.")


class Faction(commands.GroupCog, group_name="faction"):
    @app_commands.command(description="Found your own faction")
    async def create(self, i, name: Name, description: Text):
        await gate(i)
        data = await player(i.user.id)
        if not data.get("Roblox ID") or (data.get("Faction") and not await can_multi(data)):
            raise Fail("You need to be verified and not already in a faction.")
        if await db.find("Factions", **{"Owner ID": i.user.id}):
            raise Fail("You already own a faction.")
        await add_unit(name, "Faction", **{"Description": description, "Owner ID": i.user.id})
        await set_member(i, "Faction", i.user.id, name)
        await reply(i, f"Created {name}. Run /faction linkserver inside your Discord server.")

    @app_commands.command(description="Delete a faction you own")
    @app_commands.autocomplete(faction=names("Factions", Type="Faction"))
    async def delete(self, i, faction: str):
        await gate(i)
        await delete_unit(i, "Faction", await owned(i, faction))
        await reply(i, "Deleted.")

    @app_commands.command(description="Give your faction to another member of it")
    async def transfer(self, i, member: discord.User):
        await gate(i)
        row = await owned(i)
        if row["Name"] not in units_in(await player(member.id), "Faction"):
            raise Fail("They must be in your faction.")
        if await db.find("Factions", **{"Owner ID": member.id}):
            raise Fail("They already own a faction.")
        await db.upsert("Factions", {"Name": row["Name"]}, {"Owner ID": member.id})
        await reply(i, f"{member.mention} now owns {row['Name']}.")

    @app_commands.command(description="Connect this Discord server to your faction")
    @app_commands.guild_only()
    async def linkserver(self, i):
        await gate(i)
        row = await owned(i)
        server = await db.find("Servers", **{"Server ID": i.guild_id}) or {}
        if (i.guild_id == config.MAIN_GUILD_ID or not i.user.guild_permissions.administrator
                or server.get("Type") in ("Division", "Subdivision", "Other")
                or server.get("Linked To", row["Name"]) not in ("", row["Name"])):
            raise Fail("Run this as an administrator of your own, unused faction server.")
        await db.upsert("Factions", {"Name": row["Name"]}, {"Server ID": i.guild_id})
        await db.upsert("Servers", {"Server ID": i.guild_id},
                        {"Name": i.guild.name, "Type": "Faction", "Linked To": row["Name"]})
        await reply(i, "Server linked. Rank roles are matched by name.")

    @app_commands.command(description="Add or move a rank (position 1 is the highest)")
    async def addrank(self, i, rank: Name, position: app_commands.Range[int, 1, 100] = None):
        await gate(i)
        await add_rank(await owned(i), rank, position)
        await reply(i, f"Saved rank {rank}. A role with the same name in your server is given to it.")

    @app_commands.command(description="Delete one of your ranks")
    async def delrank(self, i, rank: str):
        await gate(i)
        await del_rank(i, "Faction", await owned(i), rank)
        await reply(i, "Rank deleted.")

    @app_commands.command(description="Invite someone to your faction")
    async def invite(self, i, member: discord.Member):
        await gate(i)
        row = await owned(i)
        await i.channel.send(f"{member.mention}, you're invited to join **{row['Name']}**.",
                             view=Invite(row["Name"], member.id),
                             allowed_mentions=discord.AllowedMentions(users=[member]))
        await reply(i, "Invite sent.")

    @app_commands.command(description="Set the rank of one of your members")
    async def setrank(self, i, member: discord.User, rank: str):
        await gate(i)
        row = await owned(i)
        if row["Name"] not in units_in(await player(member.id), "Faction"):
            raise Fail("They aren't in your faction.")
        problems = await set_member(i, "Faction", member.id, row["Name"], await match_rank(row, rank))
        await reply(i, "\n".join(["Rank set.", *problems]))

    @app_commands.command(description="Remove a member from your faction")
    async def kick(self, i, member: discord.User):
        await gate(i)
        row = await owned(i)
        if member.id == i.user.id:
            raise Fail("Pick another member of your faction.")
        await set_member(i, "Faction", member.id, drop=row["Name"])
        await reply(i, "Removed.")

    @app_commands.command(description="Leave a faction")
    @app_commands.autocomplete(faction=names("Factions", Type="Faction"))
    async def leave(self, i, faction: str = ""):
        await gate(i)
        mine = units_in(await player(i.user.id), "Faction")
        if not mine:
            raise Fail("You aren't in a faction.")
        if not faction and len(mine) > 1:
            raise Fail("You're in several, so name the one to leave.")
        name = (await get("Faction", faction or next(iter(mine))))["Name"]
        if await db.find("Factions", **{"Owner ID": i.user.id, "Name": name}):
            raise Fail("Owners must /faction transfer or /faction delete first.")
        await set_member(i, "Faction", i.user.id, drop=name)
        await reply(i, "You left.")

    @app_commands.command(description="List factions, or show one")
    @app_commands.autocomplete(faction=names("Factions", Type="Faction"))
    async def view(self, i, faction: str = ""):
        await view_unit(i, "Faction", faction)


async def create_official(i, kind, name, description, role, group_id):
    await gate(i)
    if group_id and not group_id.isdigit():
        raise Fail("The group ID is just a number.")
    if role:
        await safe_role(role)
    await add_unit(name, kind, **{"Description": description, "Group ID": group_id})
    await set_role(i, kind, name, role)
    await reply(i, f"Created {name}.")


async def edit_official(i, kind, name, role, group_id):
    await gate(i)
    unit = await get(kind, name)
    if group_id:
        if group_id.lower() != "none" and not group_id.isdigit():
            raise Fail("The group ID is a number, or 'none'.")
        await db.upsert("Factions", {"Name": unit["Name"]}, {"Group ID": "" if group_id.lower() == "none" else group_id})
    await set_role(i, kind, unit["Name"], role)
    await reply(i, "Saved.")


class Division(commands.GroupCog, group_name="division"):
    @app_commands.command(description="Create an official division (one per player)")
    async def create(self, i, name: Name, description: Text, role: discord.Role = None, group_id: str = ""):
        await create_official(i, "Division", name, description, role, group_id)

    @app_commands.command(description="Change a division's main server role or group ID")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def edit(self, i, division: str, role: discord.Role = None, group_id: str = ""):
        await edit_official(i, "Division", division, role, group_id)

    @app_commands.command(description="Delete a division")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def delete(self, i, division: str):
        await gate(i)
        await delete_unit(i, "Division", await get("Division", division))
        await reply(i, "Deleted.")

    @app_commands.command(description="Add or move a rank (only without a Roblox group)")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def addrank(self, i, division: str, rank: Name, position: app_commands.Range[int, 1, 100] = None):
        await gate(i)
        await add_rank(await get("Division", division), rank, position)
        await reply(i, f"Saved rank {rank}.")

    @app_commands.command(description="Delete a division rank")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def delrank(self, i, division: str, rank: str):
        await gate(i)
        await del_rank(i, "Division", await get("Division", division), rank)
        await reply(i, "Rank deleted.")

    @app_commands.command(description="Put a player in a division")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def assign(self, i, member: discord.User, division: str, rank: str = ""):
        await gate(i)
        unit = await get("Division", division)
        problems = await set_member(i, "Division", member.id, unit["Name"], await match_rank(unit, rank))
        await reply(i, "\n".join([f"Assigned to {unit['Name']}.", *problems]))

    @app_commands.command(description="Remove a player from a division (all if none named)")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def remove(self, i, member: discord.User, division: str = ""):
        await gate(i)
        name = (await get("Division", division))["Name"] if division else ""
        await set_member(i, "Division", member.id, drop=name)
        await reply(i, "Removed.")

    @app_commands.command(description="List divisions, or show one")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def view(self, i, division: str = ""):
        await view_unit(i, "Division", division)


class Subdivision(commands.GroupCog, group_name="subdivision"):
    @app_commands.command(description="Create a subdivision (players can be in any number)")
    async def create(self, i, name: Name, description: Text, role: discord.Role = None, group_id: str = ""):
        await create_official(i, "Subdivision", name, description, role, group_id)

    @app_commands.command(description="Change a subdivision's main server role or group ID")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def edit(self, i, subdivision: str, role: discord.Role = None, group_id: str = ""):
        await edit_official(i, "Subdivision", subdivision, role, group_id)

    @app_commands.command(description="Delete a subdivision")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def delete(self, i, subdivision: str):
        await gate(i)
        await delete_unit(i, "Subdivision", await get("Subdivision", subdivision))
        await reply(i, "Deleted.")

    @app_commands.command(description="Add or move a rank (only without a Roblox group)")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def addrank(self, i, subdivision: str, rank: Name, position: app_commands.Range[int, 1, 100] = None):
        await gate(i)
        await add_rank(await get("Subdivision", subdivision), rank, position)
        await reply(i, f"Saved rank {rank}.")

    @app_commands.command(description="Delete a subdivision rank")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def delrank(self, i, subdivision: str, rank: str):
        await gate(i)
        await del_rank(i, "Subdivision", await get("Subdivision", subdivision), rank)
        await reply(i, "Rank deleted.")

    @app_commands.command(description="Add a player to a subdivision")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def assign(self, i, member: discord.User, subdivision: str, rank: str = ""):
        await gate(i)
        unit = await get("Subdivision", subdivision)
        problems = await set_sub(i, member.id, unit["Name"], await match_rank(unit, rank))
        await reply(i, "\n".join([f"Added to {unit['Name']}.", *problems]))

    @app_commands.command(description="Remove a player from a subdivision")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def remove(self, i, member: discord.User, subdivision: str):
        await gate(i)
        await set_sub(i, member.id, (await get("Subdivision", subdivision))["Name"], remove=True)
        await reply(i, "Removed.")

    @app_commands.command(description="List subdivisions, or show one")
    @app_commands.autocomplete(subdivision=names("Factions", Type="Subdivision"))
    async def view(self, i, subdivision: str = ""):
        await view_unit(i, "Subdivision", subdivision)


async def setup(bot):
    for cog in (Faction(), Division(), Subdivision()):
        await bot.add_cog(cog)
