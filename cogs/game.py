from discord import app_commands
from discord.ext import commands

import roblox
from core import gate, log, reply
from roblox import Fail


class Game(commands.GroupCog, group_name="game"):
    @app_commands.command(description="List live servers")
    async def servers(self, i):
        await gate(i)
        live = await roblox.servers()
        now = i.created_at.timestamp()
        lines = [f"{len(live)} server(s), {sum(len(s['players']) for _, s in live)} player(s)"]
        for job, s in live:
            who = ", ".join(p["name"] for p in s["players"])
            lines.append(f"`{job}` | up {int(now - s['started']) // 60}m | {len(s['players'])}: {who}")
        await reply(i, "\n".join(lines))

    @app_commands.command(description="Find which server a player is in")
    async def find(self, i, username: str):
        await gate(i)
        for job, s in await roblox.servers():
            if any(p["name"].casefold() == username.casefold() for p in s["players"]):
                return await reply(i, f"{username} is in `{job}`")
        await reply(i, "Not in any live server.")

    @app_commands.command(description="Shut down one server (its ID) or 'all'")
    async def shutdown(self, i, server_id: str):
        await gate(i)
        server_id = server_id.strip().strip("`")
        if server_id != "all" and server_id not in [j for j, _ in await roblox.servers()]:
            raise Fail("No live server with that ID.")
        await roblox.publish({"action": "shutdown", "job": server_id})
        await log(i.client, "Server shutdown", f"{i.user.mention} shut down `{server_id}`")
        await reply(i, "Shutdown sent. Check /game servers in a minute.")


async def setup(bot):
    await bot.add_cog(Game())
