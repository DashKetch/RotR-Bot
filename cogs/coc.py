import io
import json
import re
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from convert_coc import build, parse_message
from core import gate
from roblox import Fail


class Coc(commands.Cog):
    @app_commands.command(description="Turn the roles mentioned in a message into a group setup file")
    @app_commands.guild_only()
    async def readroles(self, i, message: str):
        await gate(i)
        numbers = re.findall(r"\d{15,}", message)  # a message ID or a message link
        if not numbers:
            raise Fail("Give a message ID or message link.")
        channel = i.guild.get_channel_or_thread(int(numbers[-2])) if len(numbers) > 1 else i.channel
        if not channel or not channel.permissions_for(i.user).read_message_history:
            raise Fail("You can't read that channel, or it isn't in this server.")
        try:
            found = await channel.fetch_message(int(numbers[-1]))
        except discord.HTTPException:
            raise Fail("Couldn't read that message. For another channel, paste the message link.")
        roles = [(r.id, r.name) for r in sorted(i.guild.roles, reverse=True)]
        text = "\n".join([found.content, *(e.description or "" for e in found.embeds)])
        try:
            data = build(parse_message(text, roles))
        except ValueError as e:
            raise Fail(str(e))

        raw = json.dumps(data, indent=2, ensure_ascii=False)
        path = Path("chains") / f"{found.id}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(raw, encoding="utf-8")
        preview = [data["top"], *(name for name, _ in sorted(data["roles"], key=lambda r: -r[1])), data["base"]]
        await i.followup.send(f"Saved `{path}`. Check the order:\n```\n" + "\n".join(preview)[:1700] + "\n```",
                              file=discord.File(io.BytesIO(raw.encode()), path.name))


async def setup(bot):
    await bot.add_cog(Coc())
