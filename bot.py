import logging
from logging.handlers import RotatingFileHandler

import discord
from discord import app_commands
from discord.ext import commands

import config
from core import DEFAULTS
from roblox import Fail
from sheet import db

COGS = ["members", "admin", "factions", "medals", "moderation", "game", "group", "logs", "coc", "dev"]


class Tree(app_commands.CommandTree):
    async def on_error(self, i, error):
        cause = getattr(error, "original", error)
        if isinstance(cause, Fail):
            text = str(cause)
        else:
            logging.error("Command failed", exc_info=cause)
            text = "Something went wrong. Check the bot console."
        i.client.dispatch("app_failed", i, text)
        send = i.followup.send if i.response.is_done() else i.response.send_message
        await send(text[:2000], ephemeral=True)


class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True  # for /readroles
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, tree_cls=Tree,
                         allowed_mentions=discord.AllowedMentions.none())

    synced_once = False

    async def setup_hook(self):
        for cog in COGS:
            await self.load_extension(f"cogs.{cog}")
        await self.fill_permissions()

    async def sync_guild(self, guild):
        """Per-server commands show up immediately, unlike global ones."""
        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logging.info("Synced %d commands to %s (%s)", len(synced), guild.name, guild.id)
        except discord.Forbidden:
            logging.error("No access to add commands in %s. Re-invite with the applications.commands scope.", guild.name)
        except discord.HTTPException:
            logging.exception("Command sync failed in %s", guild.name)

    async def on_ready(self):
        logging.info("Logged in as %s (application %s), in %d server(s)", self.user, self.application_id, len(self.guilds))
        if self.synced_once:  # on_ready fires again after reconnects
            return
        self.synced_once = True
        # remove older global copies so nothing is listed twice
        await self.http.bulk_upsert_global_commands(self.application_id, [])
        for guild in self.guilds:
            await self.sync_guild(guild)

    async def on_guild_join(self, guild):
        await self.sync_guild(guild)

    async def fill_permissions(self):
        have = {r["Command"] for r in await db.rows("Permissions")}
        new = [{"Command": c, "Level": level} for c, level in DEFAULTS.items() if c not in have]
        if new:
            await db.append_many("Permissions", new)


if __name__ == "__main__":
    if not config.MAIN_GUILD_ID:
        raise SystemExit("Set MAIN_GUILD_ID in config.py")
    handler = RotatingFileHandler("bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    db.connect()
    Bot().run(config.DISCORD_TOKEN, root_logger=True)
