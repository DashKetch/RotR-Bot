import re
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

import roblox
from core import active_bans, gate, log, outranks, player, refresh_ban, reply, stamp, strip_ranks
from roblox import Fail
from sheet import db

Reason = app_commands.Range[str, 1, 400]
UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}


def seconds(text):
    if text.lower() in ("perm", "permanent"):
        return 0
    match = re.fullmatch(r"(\d{1,4})([mhdw])", text.lower())
    if not match or not int(match[1]):
        raise Fail("Duration looks like 30m, 12h, 7d, 2w or perm.")
    return int(match[1]) * UNITS[match[2]]


async def record(i, action, discord_id, roblox_id, reason):
    case = await db.log_case({"Date": stamp(), "Action": action, "Discord ID": discord_id,
                              "Roblox ID": roblox_id, "Moderator ID": i.user.id, "Reason": reason})
    target = f"<@{discord_id}>" if discord_id else f"Roblox user {roblox_id}"
    await log(i.client, f"Case {case}: {action}", f"{target}\nBy {i.user.mention}\n{reason}")
    return case


async def add_ban(i, kind, discord_id, roblox_id, reason, length=0):
    case = await record(i, f"{kind} ban", discord_id, roblox_id, reason)
    await db.append("Bans", {"Case": case, "Type": kind, "Discord ID": discord_id, "Roblox ID": roblox_id,
                             "Moderator ID": i.user.id, "Reason": reason, "Date": stamp(),
                             "Expires": stamp(length) if length else "", "Active": "Yes"})
    if discord_id:
        await refresh_ban(discord_id)


async def everywhere(client, action):
    done, failed = 0, []
    for guild in client.guilds:
        try:
            done += bool(await action(guild))
        except discord.HTTPException:
            failed.append(guild.name)
    return f"Applied in {done} server(s)." + (f" Failed in: {', '.join(failed)}" if failed else "")


async def game(roblox_id, active, reason, length=0):
    try:
        await roblox.set_ban(roblox_id, active, reason, length)
        return f"Game {'ban' if active else 'unban'} applied."
    except Exception as e:  # report it, but keep the Discord action and record
        return f"Game {'ban' if active else 'unban'} FAILED: {e}"


async def resolve(i, username, user):
    """(discord_id or '', roblox_id) from a Roblox username or a verified Discord user."""
    if username:
        roblox_id, _ = await roblox.user_by_name(username)
        linked = await db.find("Players", **{"Roblox ID": roblox_id})
        discord_id = int(linked["Discord ID"]) if linked else ""
    elif user:
        discord_id, roblox_id = user.id, (await player(user.id)).get("Roblox ID")
    else:
        raise Fail("Give a Roblox username or a Discord user.")
    if discord_id:
        await outranks(i, discord_id)
    if not roblox_id:
        raise Fail("They aren't verified. Use their Roblox username.")
    return discord_id, roblox_id


async def dm(user, text):
    try:
        await user.send(text)
    except discord.HTTPException:
        pass


class Bans(commands.GroupCog, group_name="ban"):
    @app_commands.command(name="game", description="Ban from the game only, temporary or permanent")
    async def game_ban(self, i, duration: str, reason: Reason, username: str = "", user: discord.User = None):
        await gate(i)
        length = seconds(duration)
        discord_id, roblox_id = await resolve(i, username, user)
        if any(b["Type"] == "Community" for b in await active_bans(discord_id, roblox_id)):
            raise Fail("They already have a community ban.")
        await roblox.set_ban(roblox_id, True, reason, length)
        await db.update_where("Bans", {"Type": "Game", "Roblox ID": roblox_id, "Active": "Yes"}, {"Active": "No"})
        await add_ban(i, "Game", discord_id, roblox_id, reason, length)
        await reply(i, f"Game banned ({duration}).")

    @app_commands.command(description="Lift a game ban")
    async def liftgame(self, i, reason: Reason, username: str = "", user: discord.User = None):
        await gate(i)
        discord_id, roblox_id = await resolve(i, username, user)
        if any(b["Type"] == "Community" for b in await active_bans(discord_id, roblox_id)):
            raise Fail("They have a community ban. Use /ban liftcommunity.")
        await roblox.set_ban(roblox_id, False, reason)
        await db.update_where("Bans", {"Type": "Game", "Roblox ID": roblox_id, "Active": "Yes"}, {"Active": "No"})
        await record(i, "Game unban", discord_id, roblox_id, reason)
        if discord_id:
            await refresh_ban(discord_id)
        await reply(i, "Game ban lifted.")

    @app_commands.command(description="Permanently ban from every server and the game")
    async def community(self, i, user: discord.User, reason: Reason, roblox_username: str = ""):
        await gate(i)
        await outranks(i, user.id)
        roblox_id = (await player(user.id)).get("Roblox ID", "")
        if not roblox_id and roblox_username:
            roblox_id, _ = await roblox.user_by_name(roblox_username)
        await add_ban(i, "Community", user.id, roblox_id, reason)  # recorded first, so rejoins are caught
        await dm(user, f"You were community banned: {reason}")

        async def act(guild):
            await guild.ban(user, reason=reason, delete_message_seconds=0)
            return True
        lines = [await everywhere(i.client, act)]
        lines.append(await game(roblox_id, True, reason) if roblox_id else "No Roblox account known, so no game ban.")
        if roblox_id:
            lines.append(await strip_ranks(roblox_id))
        await reply(i, "\n".join(lines))

    @app_commands.command(description="Lift a community ban")
    async def liftcommunity(self, i, user: discord.User, reason: Reason):
        await gate(i)
        bans = [b for b in await active_bans(user.id) if b["Type"] == "Community"]
        if not bans:
            raise Fail("No active community ban.")

        async def act(guild):
            try:
                await guild.unban(user, reason=reason)
                return True
            except discord.NotFound:
                return False
        lines = [await everywhere(i.client, act)]
        for roblox_id in {b["Roblox ID"] for b in bans if b["Roblox ID"]}:
            result = await game(roblox_id, False, reason)
            lines.append(result)
            if "FAILED" not in result:
                await db.update_where("Bans", {"Roblox ID": roblox_id, "Active": "Yes"}, {"Active": "No"})
        if not any("FAILED" in x for x in lines):
            await db.update_where("Bans", {"Discord ID": user.id, "Active": "Yes"}, {"Active": "No"})
        else:
            lines.append("Ban still marked active. Run this again once the game unban works.")
        await refresh_ban(user.id)
        await record(i, "Community unban", user.id, bans[-1]["Roblox ID"], reason)
        await reply(i, "\n".join(lines))


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.expire.add_exception_type(Exception)  # retry after sheet hiccups

    async def cog_load(self):
        self.expire.start()

    async def cog_unload(self):
        self.expire.cancel()

    @tasks.loop(minutes=5)
    async def expire(self):
        """Roblox lifts temporary bans itself; this keeps the sheet in step."""
        for ban in await db.rows("Bans", Active="Yes"):
            if ban["Expires"] and ban["Expires"] <= stamp():
                await db.update_where("Bans", {"Case": ban["Case"]}, {"Active": "No"})
                if ban["Discord ID"]:
                    await refresh_ban(ban["Discord ID"])

    @expire.before_loop
    async def before_expire(self):
        await self.bot.wait_until_ready()

    async def _start(self, i, user):
        await gate(i)
        await outranks(i, user.id)

    @app_commands.command(description="Warn a user")
    @app_commands.guild_only()
    async def warn(self, i, user: discord.User, reason: Reason):
        await self._start(i, user)
        case = await record(i, "Warn", user.id, "", reason)
        await dm(user, f"You were warned: {reason}")
        await reply(i, f"Warned (case {case}).")

    @app_commands.command(description="Kick from all servers")
    @app_commands.guild_only()
    async def kick(self, i, user: discord.User, reason: Reason):
        await self._start(i, user)
        await dm(user, f"You were kicked: {reason}")

        async def act(guild):
            if member := guild.get_member(user.id):
                await member.kick(reason=reason)
                return True
        result = await everywhere(i.client, act)
        await record(i, "Kick", user.id, "", reason)
        await reply(i, result)

    @app_commands.command(description="Time out in all servers (0 removes it)")
    @app_commands.guild_only()
    async def timeout(self, i, user: discord.User, minutes: app_commands.Range[int, 0, 40320], reason: Reason):
        await self._start(i, user)

        async def act(guild):
            if member := guild.get_member(user.id):
                await member.timeout(timedelta(minutes=minutes) if minutes else None, reason=reason)
                return True
        result = await everywhere(i.client, act)
        await record(i, f"Timeout {minutes}m", user.id, "", reason)
        await reply(i, result)

    @app_commands.command(description="Background check: record, bans and past actions")
    @app_commands.guild_only()
    async def check(self, i, user: discord.User):
        await gate(i)
        data = await player(user.id)
        rows = await db.rows("Moderation Log", **{"Discord ID": user.id})
        lines = [f"**{user}** | Discord account created {user.created_at:%Y-%m-%d}"]
        if data.get("Roblox ID"):
            profile = await roblox.user(data["Roblox ID"])
            lines.append(f"Roblox: {profile['name']} ({data['Roblox ID']}), created {profile['created'][:10]}")
            known = {r["Case"] for r in rows}
            rows += [r for r in await db.rows("Moderation Log", **{"Roblox ID": data["Roblox ID"]}) if r["Case"] not in known]
            try:
                groups = await roblox.user_groups(data["Roblox ID"])
                shown = "; ".join(f"{name} ({role})" for name, role in groups[:10])
                lines.append(f"Groups ({len(groups)}): {shown[:600]}")
            except Fail as e:
                lines.append(f"Couldn't read groups: {e}")
        else:
            lines.append("Not verified.")
        lines.append(f"Division: {data.get('Division') or 'None'} | Faction: {data.get('Faction') or 'None'} | "
                     f"Subdivisions: {data.get('Subdivisions') or 'None'} | Status: {data.get('Status') or 'None'}")
        for b in await active_bans(user.id, data.get("Roblox ID")):
            lines.append(f"ACTIVE {b['Type']} ban, expires {b['Expires'] or 'never'}")
        rows.sort(key=lambda r: int(r["Case"] or 0), reverse=True)
        lines += [f"#{r['Case']} {r['Action']} ({r['Date'][:10]}): {r['Reason'][:120]}" for r in rows[:10]]
        await reply(i, "\n".join(lines))


async def setup(bot):
    await bot.add_cog(Bans())
    await bot.add_cog(Moderation(bot))
