import discord
from discord import app_commands
from discord.ext import commands

import config
from core import (DEFAULTS, LEVELS, LOCKED, TIERS, allowed, gate, ids, reply, safe_role, set_setting)
from roblox import Fail
from sheet import db

LEVEL_CHOICES = [app_commands.Choice(name=x.title(), value=x) for x in LEVELS]


async def command_names(i, current):
    return [app_commands.Choice(name=c, value=c) for c in sorted(DEFAULTS)
            if current.lower() in c and c not in LOCKED][:25]


async def permission_row(command):
    if command not in DEFAULTS or command in LOCKED:
        raise Fail("That command's permission can't be changed, or it doesn't exist.")
    return await db.find("Permissions", Command=command) or {"Level": DEFAULTS[command], "Allowed Roles": ""}


class Settings(commands.GroupCog, group_name="settings"):
    @app_commands.command(description="Set a staff role (run in main server)")
    @app_commands.choices(level=[app_commands.Choice(name=t.title(), value=t) for t in TIERS])
    async def staffrole(self, i, level: str, role: discord.Role):
        await gate(i)
        if i.guild_id != config.MAIN_GUILD_ID or role.is_default():
            raise Fail("Pick a real role, in the main server.")
        await set_setting(f"{level}_role", role.id)
        await reply(i, f"{level.title()} role set to {role.mention}.")

    @app_commands.command(description="Set the log channel (run in main server)")
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in ("moderation", "commands", "members")])
    async def logchannel(self, i, channel: discord.TextChannel, kind: str = "moderation"):
        await gate(i)
        if i.guild_id != config.MAIN_GUILD_ID:
            raise Fail("Run this in the main server.")
        await set_setting("log_channel" if kind == "moderation" else f"log_channel_{kind}", channel.id)
        await reply(i, f"{kind.title()} logs go to {channel.mention}.")

    @app_commands.command(description="Show bot settings")
    async def show(self, i):
        await gate(i)
        await reply(i, "\n".join(f"{r['Key']}: {r['Value']}" for r in await db.rows("Bot Settings")) or "No settings yet.")


class Permissions(commands.GroupCog, group_name="permissions"):
    @app_commands.command(name="set", description="Set the level needed for a command")
    @app_commands.autocomplete(command=command_names)
    @app_commands.choices(level=LEVEL_CHOICES)
    async def set_level(self, i, command: str, level: str):
        await gate(i)
        await permission_row(command)
        await db.upsert("Permissions", {"Command": command}, {"Level": level})
        await reply(i, f"`{command}` now needs: {level}.")

    @app_commands.command(description="Also let a main-server role use a command")
    @app_commands.autocomplete(command=command_names)
    async def allow(self, i, command: str, role: discord.Role):
        await self._role(i, command, role, True)

    @app_commands.command(description="Remove a role added with /permissions allow")
    @app_commands.autocomplete(command=command_names)
    async def unallow(self, i, command: str, role: discord.Role):
        await self._role(i, command, role, False)

    async def _role(self, i, command, role, add):
        await gate(i)
        if i.guild_id != config.MAIN_GUILD_ID or role.is_default():
            raise Fail("Pick a real role, in the main server. Use /permissions set for everyone.")
        row = await permission_row(command)
        roles = ids(row["Allowed Roles"]) | {role.id} if add else ids(row["Allowed Roles"]) - {role.id}
        await db.upsert("Permissions", {"Command": command},
                        {"Level": row["Level"], "Allowed Roles": ", ".join(map(str, roles))})
        await reply(i, f"{'Added' if add else 'Removed'} {role.mention} for `{command}`.")

    @app_commands.command(name="list", description="Show who can use each command")
    async def show_all(self, i):
        await gate(i)
        rows = {r["Command"]: r for r in await db.rows("Permissions")}
        lines = []
        for command, default in sorted(DEFAULTS.items()):
            row = rows.get(command, {})
            roles = " ".join(f"<@&{x}>" for x in ids(row.get("Allowed Roles", "")))
            lines.append(f"{command}: {row.get('Level') or default} {roles}")
        await reply(i, "\n".join(lines))


class Server(commands.GroupCog, group_name="server"):
    @app_commands.command(description="Register this server as a division, subdivision or other server")
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in ("Division", "Subdivision", "Other")])
    async def register(self, i, kind: str, linked_to: str = ""):
        await gate(i)
        if i.guild_id == config.MAIN_GUILD_ID:
            raise Fail("This is the main server.")
        if kind == "Other":
            await db.upsert("Servers", {"Server ID": i.guild_id}, {"Name": i.guild.name, "Type": kind})
        else:
            row = await db.find("Factions", Name=linked_to, Type=kind)
            if not row:
                raise Fail(f"Put an existing {kind.lower()}'s name in linked_to.")
            await db.upsert("Factions", {"Name": row["Name"]}, {"Server ID": i.guild_id})
            await db.upsert("Servers", {"Linked To": row["Name"], "Type": kind},
                            {"Server ID": i.guild_id, "Name": i.guild.name})
        await reply(i, f"Registered as {kind}.")

    @app_commands.command(description="Set the role given on verifying, and the one taken away")
    @app_commands.guild_only()
    async def verifiedrole(self, i, role: discord.Role, unverified_role: discord.Role = None):
        await gate(i)
        owns = await db.find("Factions", **{"Server ID": i.guild_id, "Owner ID": i.user.id})
        # "everyone" may run this command, so require faction owner or staff here
        if not owns and not await allowed(i, "server register"):
            raise Fail("Only this server's faction owner or staff can do that.")
        if role == unverified_role:
            raise Fail("Pick two different roles.")
        text = []
        for key, value in (("verified_role", role), ("unverified_role", unverified_role)):
            if value:
                await safe_role(value)
                await db.upsert("Bot Settings", {"Server ID": i.guild_id, "Key": key}, {"Value": value.id})
                text.append(f"{key.replace('_', ' ')}: {value.mention}")
        await reply(i, "Saved " + ", ".join(text))

    @app_commands.command(name="list", description="List connected servers")
    async def show_all(self, i):
        await gate(i)
        rows = {r["Server ID"]: r for r in await db.rows("Servers")}
        lines = []
        for g in i.client.guilds:
            r = rows.get(str(g.id), {})
            kind = "Main" if g.id == config.MAIN_GUILD_ID else r.get("Type") or "Unregistered"
            lines.append(f"{g.name}: {kind} {r.get('Linked To', '')}")
        await reply(i, "\n".join(lines))


async def setup(bot):
    for cog in (Settings(), Permissions(), Server()):
        await bot.add_cog(cog)
