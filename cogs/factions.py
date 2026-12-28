import discord
from discord import app_commands
from discord.ext import commands

import config
from core import allowed, gate, ids, log, names, player, reply, safe_role, sync_member
from roblox import Fail
from sheet import db

# Divisions (official, staff-run) and Factions (player-run) share the Factions and Ranks tabs.
COLS = {"Faction": ("Faction", "Rank"), "Division": ("Division", "Division Rank")}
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


async def add_group(name, kind, **extra):
    if await db.find("Factions", Name=name):
        raise Fail("A faction or division already has that name.")
    await db.append("Factions", {"Name": name, "Type": kind, **extra})


async def delete_group(i, kind, row):
    group_col, rank_col = COLS[kind]
    ranks = await db.rows("Ranks", Faction=row["Name"])
    stale = set().union(*(ids(r["Role ID"]) for r in [row, *ranks]))
    members = await db.rows("Players", **{group_col: row["Name"]})
    await db.delete("Factions", Name=row["Name"])
    await db.delete("Ranks", Faction=row["Name"])
    await db.update_where("Servers", {"Linked To": row["Name"]}, {"Type": "", "Linked To": ""})
    await db.update_where("Players", {group_col: row["Name"]}, {group_col: "", rank_col: ""})
    for m in members:
        await sync_member(i.client, int(m["Discord ID"]), stale)
    await log(i.client, f"{kind} deleted", f"{i.user.mention} deleted {row['Name']}")


async def del_rank(i, kind, row, rank):
    group_col, rank_col = COLS[kind]
    match = {"Faction": row["Name"], "Rank": rank}
    stale = set().union(*(ids(r["Role ID"]) for r in await db.rows("Ranks", **match)))
    members = await db.rows("Players", **{group_col: row["Name"], rank_col: rank})
    if not await db.delete("Ranks", **match):
        raise Fail("No such rank.")
    await db.update_where("Players", {group_col: row["Name"], rank_col: rank}, {rank_col: ""})
    for m in members:
        await sync_member(i.client, int(m["Discord ID"]), stale)


async def set_member(i, kind, user_id, group="", rank=""):
    group_col, rank_col = COLS[kind]
    if group and rank:
        row = await db.find("Ranks", Faction=group, Rank=rank)
        if not row:
            raise Fail("No such rank.")
        rank = row["Rank"]
    await db.upsert("Players", {"Discord ID": user_id}, {group_col: group, rank_col: rank})
    await log(i.client, f"{kind} change", f"{i.user.mention} set <@{user_id}> to {group or 'none'} {rank}")
    return await sync_member(i.client, user_id)


class Invite(discord.ui.View):
    def __init__(self, faction, member_id):
        super().__init__(timeout=86400)
        self.faction, self.member_id = faction, member_id

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success)
    async def join(self, i, button):
        if i.user.id != self.member_id:
            return await i.response.send_message("This invite isn't for you.", ephemeral=True)
        await i.response.defer(ephemeral=True, thinking=True)
        if (await player(i.user.id)).get("Faction"):
            return await reply(i, "Leave your current faction first, then press Join again.")
        if not await db.find("Factions", Name=self.faction, Type="Faction"):
            return await reply(i, "That faction no longer exists.")
        self.stop()
        await set_member(i, "Faction", i.user.id, self.faction)
        await reply(i, f"You joined {self.faction}.")


async def view_group(i, kind, name):
    await gate(i, private=False)
    if not name:
        rows = await db.rows("Factions", Type=kind)
        return await reply(i, "\n".join(f"**{r['Name']}**: {r['Description']}" for r in rows))
    row = await get(kind, name)
    ranks = sorted(await db.rows("Ranks", Faction=name), key=lambda r: int(r["Order"] or 0), reverse=True)
    count = len(await db.rows("Players", **{COLS[kind][0]: name}))
    owner = f"\nOwner: <@{row['Owner ID']}>" if row["Owner ID"] else ""
    await reply(i, f"**{row['Name']}** ({count} members){owner}\n{row['Description']}\n"
                   + "\n".join(f"- {r['Rank']}" for r in ranks))


class Faction(commands.GroupCog, group_name="faction"):
    @app_commands.command(description="Found your own faction")
    async def create(self, i, name: Name, description: Text):
        await gate(i)
        data = await player(i.user.id)
        if not data.get("Roblox ID") or data.get("Faction"):
            raise Fail("You need to be verified and not already in a faction.")
        await add_group(name, "Faction", **{"Description": description, "Owner ID": i.user.id})
        await set_member(i, "Faction", i.user.id, name)
        await reply(i, f"Created {name}. Run /faction linkserver inside your Discord server.")

    @app_commands.command(description="Delete a faction you own")
    @app_commands.autocomplete(faction=names("Factions", Type="Faction"))
    async def delete(self, i, faction: str):
        await gate(i)
        await delete_group(i, "Faction", await owned(i, faction))
        await reply(i, "Deleted.")

    @app_commands.command(description="Give your faction to another member of it")
    async def transfer(self, i, member: discord.User):
        await gate(i)
        row = await owned(i)
        if (await player(member.id)).get("Faction") != row["Name"]:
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
                or server.get("Type") in ("Division", "Other") or server.get("Linked To", row["Name"]) not in ("", row["Name"])):
            raise Fail("Run this as an administrator of your own, unused faction server.")
        await db.upsert("Factions", {"Name": row["Name"]}, {"Server ID": i.guild_id})
        await db.upsert("Servers", {"Server ID": i.guild_id},
                        {"Name": i.guild.name, "Type": "Faction", "Linked To": row["Name"]})
        await reply(i, "Server linked.")

    @app_commands.command(description="Add or edit a rank (role must be from your faction server)")
    async def addrank(self, i, rank: Name, order: int, role: discord.Role = None):
        await gate(i)
        row = await owned(i)
        if role and str(role.guild.id) != row["Server ID"]:
            raise Fail("Run this in your linked faction server to attach a role.")
        await safe_role(role)
        await db.upsert("Ranks", {"Faction": row["Name"], "Rank": rank},
                        {"Order": order, "Role ID": role.id if role else ""})
        await reply(i, f"Saved rank {rank}.")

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
        if (await player(member.id)).get("Faction") != row["Name"]:
            raise Fail("They aren't in your faction.")
        problems = await set_member(i, "Faction", member.id, row["Name"], rank)
        await reply(i, "\n".join(["Rank set.", *problems]))

    @app_commands.command(description="Remove a member from your faction")
    async def kick(self, i, member: discord.User):
        await gate(i)
        row = await owned(i)
        if member.id == i.user.id or (await player(member.id)).get("Faction") != row["Name"]:
            raise Fail("Pick another member of your faction.")
        await set_member(i, "Faction", member.id)
        await reply(i, "Removed.")

    @app_commands.command(description="Leave your faction")
    async def leave(self, i):
        await gate(i)
        if not (await player(i.user.id)).get("Faction"):
            raise Fail("You aren't in a faction.")
        if await db.find("Factions", **{"Owner ID": i.user.id}):
            raise Fail("Owners must /faction transfer or /faction delete first.")
        await set_member(i, "Faction", i.user.id)
        await reply(i, "You left.")

    @app_commands.command(description="List factions, or show one")
    @app_commands.autocomplete(faction=names("Factions", Type="Faction"))
    async def view(self, i, faction: str = ""):
        await view_group(i, "Faction", faction)


class Division(commands.GroupCog, group_name="division"):
    @app_commands.command(description="Create an official division")
    async def create(self, i, name: Name, description: Text, role: discord.Role = None, group_id: str = ""):
        await gate(i)
        await safe_role(role)
        await add_group(name, "Division", **{"Description": description, "Role ID": role.id if role else "",
                                             "Group ID": group_id})
        await reply(i, f"Created {name}.")

    @app_commands.command(description="Delete a division")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def delete(self, i, division: str):
        await gate(i)
        await delete_group(i, "Division", await get("Division", division))
        await reply(i, "Deleted.")

    @app_commands.command(description="Add or edit a division rank")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def addrank(self, i, division: str, rank: Name, order: int, role: discord.Role = None,
                      group_rank: app_commands.Range[int, 1, 255] = None):
        await gate(i)
        await safe_role(role)
        name = (await get("Division", division))["Name"]
        await db.upsert("Ranks", {"Faction": name, "Rank": rank},
                        {"Order": order, "Role ID": role.id if role else "", "Group Rank": group_rank or ""})
        await reply(i, f"Saved rank {rank} in {name}.")

    @app_commands.command(description="Delete a division rank")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def delrank(self, i, division: str, rank: str):
        await gate(i)
        await del_rank(i, "Division", await get("Division", division), rank)
        await reply(i, "Rank deleted.")

    @app_commands.command(description="Put a player in a division and rank")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def assign(self, i, member: discord.User, division: str, rank: str = ""):
        await gate(i)
        name = (await get("Division", division))["Name"]
        problems = await set_member(i, "Division", member.id, name, rank)
        await reply(i, "\n".join([f"Assigned to {name}.", *problems]))

    @app_commands.command(description="Remove a player from their division")
    async def remove(self, i, member: discord.User):
        await gate(i)
        await set_member(i, "Division", member.id)
        await reply(i, "Removed.")

    @app_commands.command(description="List divisions, or show one")
    @app_commands.autocomplete(division=names("Factions", Type="Division"))
    async def view(self, i, division: str = ""):
        await view_group(i, "Division", division)


async def setup(bot):
    await bot.add_cog(Faction())
    await bot.add_cog(Division())
