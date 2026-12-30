import random

import discord
from discord import app_commands
from discord.ext import commands

import roblox
from core import (active_bans, allowed, approved, auto_role_ids, gate, log, need, outranks, player, refresh_ban, reply,
                  save_player, stamp, sync_member, try_group_sync,
                  unit_roles, setting)
from roblox import Fail
from sheet import db

# words only: Roblox tends to filter numbers in profile descriptions
WORDS = "apple river cloud stone maple tiger ocean candle forest rocket silver garden planet meadow".split()


async def check_link(roblox_id, discord_id):
    other = await db.find("Players", **{"Roblox ID": roblox_id})
    if other and other["Discord ID"] != str(discord_id):
        raise Fail("That Roblox account is already linked to another Discord account.")
    if any(b["Type"] == "Community" for b in await active_bans(roblox_id=roblox_id)):
        raise Fail("That Roblox account is community banned.")


class Confirm(discord.ui.View):
    def __init__(self, roblox_id, name, code):
        super().__init__(timeout=600)
        self.roblox_id, self.name, self.code = roblox_id, name, code

    @discord.ui.button(label="I've added it", style=discord.ButtonStyle.success)
    async def confirm(self, i, button):
        await i.response.defer(ephemeral=True, thinking=True)
        try:
            text = await roblox.about(self.roblox_id)
            if self.code not in " ".join(text.lower().split()):  # ignore capitals and line breaks
                raise Fail("I can't see the words in your About section yet. Save it and try again.")
            await check_link(self.roblox_id, i.user.id)
            await save_player(i.user.id, Roblox_ID=self.roblox_id, Roblox_Name=self.name, Verified_At=stamp())
            await refresh_ban(i.user.id)
            problems = await try_group_sync(i.user.id)
            problems += await sync_member(i.client, i.user.id)
        except Fail as e:
            return await reply(i, str(e))
        self.stop()
        if await approved(await player(i.user.id)):
            title, text = "Verified", f"Verified as **{self.name}**."
        else:
            group_id = await setting("main_group")
            title = "Linked, waiting for group"
            text = (f"Linked to **{self.name}**. Join the group to finish: https://www.roblox.com/groups/{group_id}\n"
                    "Your role arrives within 2 minutes of joining, or run /update.")
        await log(i.client, title, f"{i.user.mention} is **{self.name}** ({self.roblox_id})", "members")
        await reply(i, "\n".join([f"{text} You can remove the words now.", *problems]))


class Members(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(description="Link your Roblox account")
    @app_commands.guild_only()
    async def verify(self, i, username: str):
        await gate(i)
        roblox_id, name = await roblox.user_by_name(username)
        await check_link(roblox_id, i.user.id)
        code = " ".join(random.sample(WORDS, 6))
        await i.followup.send(f"Put these words in the **About** section of **{name}**'s Roblox profile, "
                              f"then press the button:\n```{code}```", view=Confirm(roblox_id, name, code))

    @app_commands.command(description="Unlink a Roblox account")
    @app_commands.guild_only()
    async def unverify(self, i, member: discord.Member = None):
        await gate(i)
        target = member or i.user
        if target != i.user:
            await need(i, "unverify others")
            await outranks(i, target.id)
        if not (await player(target.id)).get("Roblox ID"):
            raise Fail("Not verified.")
        stale = await auto_role_ids() | set((await unit_roles()).values())
        await save_player(target.id, Roblox_ID="", Roblox_Name="", Verified_At="", Group_Rank="", Group_Roles="")
        await refresh_ban(target.id)
        problems = await sync_member(i.client, target.id, stale)
        for guild in i.client.guilds:
            if m := guild.get_member(target.id):
                try:
                    await m.edit(nick=None)
                except discord.HTTPException:
                    pass
        await reply(i, "\n".join(["Unlinked.", *problems]))

    @app_commands.command(description="Refresh all group ranks, divisions and Discord roles")
    @app_commands.guild_only()
    async def update(self, i, member: discord.Member = None):
        await gate(i)
        target = member or i.user
        if target != i.user:
            await need(i, "update others")
        data, problems = await player(target.id), []
        if data.get("Roblox ID"):
            await save_player(target.id, Roblox_Name=(await roblox.user(data["Roblox ID"]))["name"])
            problems = await try_group_sync(target.id)
        problems += await sync_member(i.client, target.id)
        now = await player(target.id)
        summary = " | ".join(f"{k}: {now[k]}" for k in ("Group Rank", "Division", "Extra Divisions", "Subdivisions", "Faction", "Extra Factions") if now.get(k))
        await reply(i, "\n".join(["Updated.", summary, *problems]))

    @app_commands.command(description="View a player's record")
    async def profile(self, i, member: discord.User = None):
        await gate(i, private=False)
        target = member or i.user
        data = await player(target.id)
        medals = await db.rows("Player Medals", **{"Discord ID": target.id})
        embed = discord.Embed(title=target.display_name)
        for key in ("Roblox Name", "Group Rank", "Division", "Division Rank", "Extra Divisions", "Subdivisions", "Faction", "Rank", "Extra Factions", "XP", "Status", "Ban"):
            embed.add_field(name=key, value=data.get(key) or "None")
        embed.add_field(name="Medals", value=", ".join(m["Medal"] for m in medals)[:1024] or "None", inline=False)
        await i.followup.send(embed=embed)

    @app_commands.command(description="Set KOS / AOS / VIP status")
    @app_commands.choices(status=[app_commands.Choice(name=s, value=s) for s in ("None", "KOS", "AOS", "VIP")])
    async def status(self, i, member: discord.User, status: str):
        await gate(i)
        await save_player(member.id, Status="" if status == "None" else status)
        await reply(i, f"{member.mention} status: {status}")

    @app_commands.command(description="Add or subtract XP")
    async def xp(self, i, member: discord.User, amount: app_commands.Range[int, -100000, 100000]):
        await gate(i)
        total = max(0, int((await player(member.id)).get("XP") or 0) + amount)
        await save_player(member.id, XP=total)
        await reply(i, f"{member.mention} now has {total} XP.")

    @app_commands.command(description="List the commands you can use")
    async def help(self, i):
        await gate(i)
        lines = []
        for cmd in i.client.tree.walk_commands():
            if isinstance(cmd, app_commands.Command) and await allowed(i, cmd.qualified_name):
                args = " ".join(f"<{p.name}>" if p.required else f"[{p.name}]" for p in cmd.parameters)
                lines.append(f"`/{cmd.qualified_name} {args}`: {cmd.description}")
        pages = [""]
        for line in sorted(lines):
            if len(pages[-1]) + len(line) > 1900:
                pages.append("")
            pages[-1] += line + "\n"
        for page in pages:
            await i.followup.send(page or "No commands available.", ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if any(b["Type"] == "Community" for b in await active_bans(member.id)):
            return await member.ban(reason="Community ban", delete_message_seconds=0)
        await sync_member(self.bot, member.id)  # gives the unverified or verified role


async def setup(bot):
    await bot.add_cog(Members(bot))
