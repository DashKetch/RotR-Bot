import logging

import discord
from discord.ext import commands, tasks

from core import log, stamp
from sheet import db


def describe(i):
    parts = []
    for name, value in dict(i.namespace).items():
        ident = f" ({value.id})" if hasattr(value, "id") else ""
        parts.append(f"{name}={value}{ident}")
    return ", ".join(parts)[:500]


class Logs(commands.Cog):
    def __init__(self, bot):
        self.bot, self.queue = bot, []
        self.flush.add_exception_type(Exception)

    async def cog_load(self):
        self.flush.start()

    async def cog_unload(self):
        self.flush.cancel()
        await self.write()

    async def write(self):
        """One sheet write for everything queued, to stay inside Google's limits."""
        items = self.queue[:]
        if items:
            await db.append_many("Command Log", items)
            del self.queue[:len(items)]

    @tasks.loop(seconds=30)
    async def flush(self):
        await self.write()

    async def command(self, i, result):
        name = i.command.qualified_name if i.command else "unknown"
        args, where = describe(i), i.guild.name if i.guild else "DM"
        logging.info("%s (%s) in %s: /%s %s -> %s", i.user, i.user.id, where, name, args, result)
        self.queue.append({"Date": stamp(), "User ID": i.user.id, "User": str(i.user), "Server": where,
                           "Command": name, "Arguments": args, "Result": result[:300]})
        await log(i.client, f"/{name}", f"{i.user.mention} in {where}\n{args}\n{result[:1000]}", "commands")

    @commands.Cog.listener()
    async def on_app_command_completion(self, i, command):
        await self.command(i, "OK")

    @commands.Cog.listener()
    async def on_app_failed(self, i, text):
        await self.command(i, f"Failed: {text}")

    @commands.Cog.listener()
    async def on_member_join(self, member):
        await log(self.bot, "Member joined", f"{member.mention} joined {member.guild.name}\n"
                  f"Account created {member.created_at:%Y-%m-%d}", "members")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await log(self.bot, "Member left", f"{member.mention} ({member}) left {member.guild.name}", "members")

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user):  # also catches bans made by hand
        await log(self.bot, "Member banned", f"{user.mention} ({user}) was banned in {guild.name}", "members")


async def setup(bot):
    await bot.add_cog(Logs(bot))
