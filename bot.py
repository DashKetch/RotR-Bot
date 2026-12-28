import logging

import discord
from discord import app_commands
from discord.ext import commands

import config
from core import DEFAULTS
from roblox import Fail
from sheet import db

COGS = ["members", "admin", "factions", "medals", "moderation", "game"]


class Tree(app_commands.CommandTree):
    async def on_error(self, i, error):
        cause = getattr(error, "original", error)
        if isinstance(cause, Fail):
            text = str(cause)
        else:
            logging.error("Command failed", exc_info=cause)
            text = "Something went wrong. Check the bot console."
        send = i.followup.send if i.response.is_done() else i.response.send_message
        await send(text[:2000], ephemeral=True)


class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, tree_cls=Tree,
                         allowed_mentions=discord.AllowedMentions.none())

    async def setup_hook(self):
        for cog in COGS:
            await self.load_extension(f"cogs.{cog}")
        synced = await self.tree.sync()
        logging.info("Synced %d commands for application %s", len(synced), self.application_id)
        await self.fill_permissions()

    async def on_ready(self):
        servers = ", ".join(f"{g.name} ({g.id})" for g in self.guilds) or "NONE"
        logging.info("Logged in as %s. Servers: %s", self.user, servers)

    async def fill_permissions(self):
        have = {r["Command"] for r in await db.rows("Permissions")}
        new = [{"Command": c, "Level": level} for c, level in DEFAULTS.items() if c not in have]
        if new:
            await db.append_many("Permissions", new)


if __name__ == "__main__":
    if not config.MAIN_GUILD_ID:
        raise SystemExit("Set MAIN_GUILD_ID in config.py")
    db.connect()
    Bot().run(config.DISCORD_TOKEN, root_logger=True)