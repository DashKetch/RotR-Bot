import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import roblox
from core import (active_bans, gate, log, player, reply, safe_role, set_setting, setting, sync_member, tier,
                  try_group_sync)
from roblox import Fail
from sheet import db


async def group_of(unit=""):
    """(group_id, label) for a division or subdivision by name, or the main group when blank."""
    if not unit:
        group_id = await setting("main_group")
        if not group_id:
            raise Fail("No main group linked. Use /group link first.")
        return group_id, "the main group"
    row = await db.find("Factions", Name=unit)
    if not row or row["Type"] not in ("Division", "Subdivision") or not row["Group ID"]:
        raise Fail("That isn't a division or subdivision with a group ID. See /division edit.")
    return row["Group ID"], row["Name"]


async def unit_names(i, current):
    return [app_commands.Choice(name=r["Name"], value=r["Name"]) for r in await db.rows("Factions")
            if r["Type"] in ("Division", "Subdivision") and r["Group ID"]
            and current.casefold() in r["Name"].casefold()][:25]


async def group_role_names(i, current):
    try:
        group_id, _ = await group_of(getattr(i.namespace, "unit", "") or "")
    except Fail:
        return []
    ranks = roblox.chain(await roblox.group_roles(group_id))[::-1]
    return [app_commands.Choice(name=r["name"], value=r["name"])
            for r in ranks if current.casefold() in r["name"].casefold()][:25]


def by_name(ranks, name):
    role = next((r for r in ranks if r["name"].casefold() == name.casefold()), None)
    if not role:
        raise Fail("No group role with that name.")
    return role


async def target_of(member, username):
    """(discord_id or '', roblox_id, name)"""
    if username:
        roblox_id, name = await roblox.user_by_name(username)
        row = await db.find("Players", **{"Roblox ID": roblox_id})
        return (int(row["Discord ID"]) if row else ""), str(roblox_id), name
    if member:
        data = await player(member.id)
        if data.get("Roblox ID"):
            return member.id, data["Roblox ID"], data["Roblox Name"]
        raise Fail("They aren't verified. Use their Roblox username.")
    raise Fail("Give a Discord member or a Roblox username.")


def top_rank(ranks, held):
    return max((r["rank"] for r in ranks if r["id"] in held and not r["extra"]), default=0)


async def chain_of_command(i, group_id, ranks, roblox_id, *numbers):
    """You can only change people, and hand out roles, below your own group rank."""
    if await tier(i.client, i.user.id) >= 3:
        return
    mine = (await player(i.user.id)).get("Roblox ID")
    if not mine or mine == roblox_id:
        raise Fail("You need to be verified, and can't change your own rank.")
    limit = top_rank(ranks, await roblox.member_roles(group_id, mine) or set())
    if any(n >= limit for n in numbers):
        raise Fail("You can only manage people and roles below your own group rank.")


async def change(i, member, username, unit, pick, remove=False):
    """pick(ranks, held) chooses the role. Used by setrank, promote, demote and removerole."""
    await gate(i)
    group_id, label = await group_of(unit)
    discord_id, roblox_id, name = await target_of(member, username)
    held = await roblox.member_roles(group_id, roblox_id)
    if held is None:
        raise Fail(f"{name} isn't in {label}'s group.")
    ranks = roblox.chain(await roblox.group_roles(group_id))
    role = pick(ranks, held)
    if role["id"] == ranks[0]["id"] and remove:
        raise Fail("The base role can't be removed.")
    current = 0 if role["extra"] else top_rank(ranks, held)
    await chain_of_command(i, group_id, ranks, roblox_id, role["rank"], current)

    if remove:
        await roblox.set_role(group_id, roblox_id, role["id"], add=False)
    else:
        if role["id"] != ranks[0]["id"] and role["id"] not in held:
            await roblox.set_role(group_id, roblox_id, role["id"])
        if not role["extra"]:  # one military rank at a time; special roles stay
            for old in ranks[1:]:
                if old["id"] in held and old["id"] != role["id"] and not old["extra"]:
                    await roblox.set_role(group_id, roblox_id, old["id"], add=False)

    text = f"{'Removed' if remove else 'Set'} **{role['name']}** for {name} in {label}."
    problems = []
    if discord_id:
        problems = await try_group_sync(discord_id) + await sync_member(i.client, discord_id)
    await log(i.client, "Group rank", f"{i.user.mention}: {text}")
    await reply(i, "\n".join([text, *problems]))


def step(direction):
    def pick(ranks, held):
        military = [r for r in ranks if not r["extra"]]
        now = max(n for n, r in enumerate(military) if n == 0 or r["id"] in held)
        if not 0 <= now + direction < len(military):
            raise Fail("There's no rank further that way.")
        return military[now + direction]
    return pick


class Group(commands.GroupCog, group_name="group"):
    def __init__(self, bot):
        self.bot = bot
        self.refresh.add_exception_type(Exception)
        self.recruits.add_exception_type(Exception)

    async def cog_load(self):
        self.refresh.start()
        self.recruits.start()

    async def cog_unload(self):
        self.refresh.cancel()
        self.recruits.cancel()

    @tasks.loop(minutes=2)
    async def recruits(self):
        """Gives new main group members the Cadet rank, and verified ones their Discord roles."""
        if not (group_id := await setting("main_group")):
            return
        ranks = roblox.chain(await roblox.group_roles(group_id))
        cadet = next((r for r in ranks if "cadet" in r["name"].casefold()), None)
        players = {r["Roblox ID"]: r for r in await db.rows("Players") if r["Roblox ID"]}
        for uid, held in (await roblox.all_members(group_id)).items():
            # if Cadet is the group's base role, Roblox has already given it
            if cadet and cadet != ranks[0] and held <= {ranks[0]["id"]}:
                await roblox.set_role(group_id, uid, cadet["id"])
                await log(self.bot, "New recruit", f"Gave {cadet['name']} to Roblox user {uid}")
                await asyncio.sleep(1)
            row = players.get(uid)
            if row and not row.get("Group Rank"):
                discord_id = int(row["Discord ID"])
                if not await try_group_sync(discord_id):
                    await sync_member(self.bot, discord_id)
                    await log(self.bot, "Verified", f"<@{discord_id}> joined the group", "members")

    @recruits.before_loop
    async def before_recruits(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=15)
    async def refresh(self):
        """Picks up rank changes made on Roblox."""
        for row in await db.rows("Players"):
            if not row.get("Roblox ID"):
                continue
            discord_id = int(row["Discord ID"])
            if not any(g.get_member(discord_id) for g in self.bot.guilds):
                continue
            problems = await try_group_sync(discord_id)
            if problems:
                logging.warning("%s: %s", row["Roblox Name"], problems[0])
            else:
                await sync_member(self.bot, discord_id)
            await asyncio.sleep(1)

    @refresh.before_loop
    async def before_refresh(self):
        await self.bot.wait_until_ready()

    @app_commands.command(description="Set the main Roblox group")
    async def link(self, i, group_id: str):
        await gate(i)
        if not group_id.isdigit():
            raise Fail("The group ID is the number in the group's URL.")
        count = len(roblox.chain(await roblox.group_roles(group_id)))
        await set_setting("main_group", group_id)
        await reply(i, f"Linked group {group_id} with {count} roles. Next: /autorole match")

    @app_commands.command(description="List a group's roles")
    @app_commands.autocomplete(unit=unit_names)
    async def roles(self, i, unit: str = ""):
        await gate(i)
        group_id, _ = await group_of(unit)
        ranks = roblox.chain(await roblox.group_roles(group_id))[::-1]
        await reply(i, "\n".join(f"{r['rank']}: {r['name']}{' (special)' if r['extra'] else ''}" for r in ranks))

    @app_commands.command(description="Give a member a group rank or special role")
    @app_commands.autocomplete(role=group_role_names, unit=unit_names)
    async def setrank(self, i, role: str, username: str = "", member: discord.User = None, unit: str = ""):
        await change(i, member, username, unit, lambda ranks, held: by_name(ranks, role))

    @app_commands.command(description="Move a member up one group rank")
    @app_commands.autocomplete(unit=unit_names)
    async def promote(self, i, username: str = "", member: discord.User = None, unit: str = ""):
        await change(i, member, username, unit, step(1))

    @app_commands.command(description="Move a member down one group rank")
    @app_commands.autocomplete(unit=unit_names)
    async def demote(self, i, username: str = "", member: discord.User = None, unit: str = ""):
        await change(i, member, username, unit, step(-1))

    @app_commands.command(description="Remove a group role from a member")
    @app_commands.autocomplete(role=group_role_names, unit=unit_names)
    async def removerole(self, i, role: str, username: str = "", member: discord.User = None, unit: str = ""):
        await change(i, member, username, unit, lambda ranks, held: by_name(ranks, role), remove=True)

    @app_commands.command(description="List pending join requests (first 20)")
    @app_commands.autocomplete(unit=unit_names)
    async def requests(self, i, unit: str = ""):
        await gate(i)
        group_id, _ = await group_of(unit)
        names = [(await roblox.user(uid))["name"] for _, uid in await roblox.join_requests(group_id)]
        await reply(i, "\n".join(names) or "No pending requests.")

    @app_commands.command(description="Accept a join request")
    @app_commands.autocomplete(unit=unit_names)
    async def accept(self, i, username: str, unit: str = ""):
        await self._answer(i, username, unit, True)

    @app_commands.command(description="Decline a join request")
    @app_commands.autocomplete(unit=unit_names)
    async def decline(self, i, username: str, unit: str = ""):
        await self._answer(i, username, unit, False)

    async def _answer(self, i, username, unit, accept):
        await gate(i)
        group_id, label = await group_of(unit)
        roblox_id, name = await roblox.user_by_name(username)
        if accept and any(b["Type"] == "Community" for b in await active_bans(roblox_id=roblox_id)):
            raise Fail(f"{name} is community banned.")
        waiting = await roblox.join_requests(group_id, roblox_id)
        if not waiting:
            raise Fail(f"No pending request from {name}.")
        await roblox.answer_request(group_id, waiting[0][0], accept)
        text = f"{'Accepted' if accept else 'Declined'} {name} for {label}."
        await log(i.client, "Join request", f"{i.user.mention}: {text}")
        await reply(i, text)


async def assignable(i, role):
    """Owners may map privileged roles (e.g. HICOM). Everyone else gets the normal safety check."""
    if await tier(i.client, i.user.id) < 3:
        return await safe_role(role)
    if not role.is_assignable():
        raise Fail(f"{role.name} is above my highest role.")


def in_main(i):
    if i.guild_id != config.MAIN_GUILD_ID:
        raise Fail("Run this in the main server.")


class AutoRole(commands.GroupCog, group_name="autorole"):
    @app_commands.command(description="Give a Discord role to holders of a group role")
    @app_commands.autocomplete(group_role=group_role_names)
    async def add(self, i, group_role: str, role: discord.Role):
        await gate(i)
        in_main(i)
        await assignable(i, role)
        group_id, _ = await group_of()
        rank = by_name(roblox.chain(await roblox.group_roles(group_id)), group_role)
        await db.upsert("Auto Roles", {"Group ID": group_id, "Group Role ID": rank["id"]},
                        {"Group Role": rank["name"], "Role ID": role.id})
        await reply(i, f"{rank['name']} now gives {role.mention}.")

    @app_commands.command(description="Stop giving a role for a group role")
    @app_commands.autocomplete(group_role=group_role_names)
    async def remove(self, i, group_role: str):
        await gate(i)
        if not await db.delete("Auto Roles", **{"Group Role": group_role}):
            raise Fail("No auto role for that.")
        await reply(i, "Removed. Members keep the Discord role until you take it off.")

    @app_commands.command(name="list", description="Show auto roles")
    async def show_all(self, i):
        await gate(i)
        await reply(i, "\n".join(f"{a['Group Role']}: <@&{a['Role ID']}>" for a in await db.rows("Auto Roles")))

    @app_commands.command(description="Pair group roles with same-named Discord roles")
    async def match(self, i, create_missing: bool = False):
        await gate(i)
        in_main(i)
        group_id, _ = await group_of()
        done = {a["Group Role ID"] for a in await db.rows("Auto Roles", **{"Group ID": group_id})}
        new, skipped = [], []
        for rank in roblox.chain(await roblox.group_roles(group_id))[::-1]:
            if rank["id"] in done:
                continue
            role = discord.utils.find(lambda r: r.name.casefold() == rank["name"].casefold(), i.guild.roles)
            try:
                if not role and create_missing:
                    role = await i.guild.create_role(name=rank["name"], permissions=discord.Permissions.none())
                if not role:
                    raise Fail("no Discord role with that name")
                await assignable(i, role)
                new.append({"Group ID": group_id, "Group Role ID": rank["id"],
                            "Group Role": rank["name"], "Role ID": role.id})
            except (Fail, discord.HTTPException) as e:
                skipped.append(f"{rank['name']}: {e}")
        if new:
            await db.append_many("Auto Roles", new)
        await reply(i, "\n".join([f"Paired {len(new)} role(s).", *skipped]))


async def setup(bot):
    await bot.add_cog(Group(bot))
    await bot.add_cog(AutoRole())
