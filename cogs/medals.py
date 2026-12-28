import discord
from discord import app_commands
from discord.ext import commands

from core import gate, log, names, reply, stamp
from roblox import Fail
from sheet import db


def check_url(url):
    if url and not url.startswith("https://"):
        raise Fail("The image must be an https:// link.")


async def get_medal(name):
    row = await db.find("Medals", Name=name)
    if not row:
        raise Fail("No medal with that name.")
    return row


class Medals(commands.GroupCog, group_name="medal"):
    @app_commands.command(description="Create a medal")
    async def create(self, i, name: app_commands.Range[str, 1, 50], description: str, image_url: str = ""):
        await gate(i)
        check_url(image_url)
        if await db.find("Medals", Name=name):
            raise Fail("That medal already exists.")
        await db.append("Medals", {"Name": name, "Description": description, "Image URL": image_url})
        await reply(i, f"Created {name}.")

    @app_commands.command(description="Edit a medal (image_url 'none' removes the image)")
    @app_commands.autocomplete(medal=names("Medals"))
    async def edit(self, i, medal: str, description: str = "", image_url: str = ""):
        await gate(i)
        row = await get_medal(medal)
        changes = {"Description": description} if description else {}
        if image_url.lower() == "none":
            changes["Image URL"] = ""
        elif image_url:
            check_url(image_url)
            changes["Image URL"] = image_url
        await db.upsert("Medals", {"Name": row["Name"]}, changes)
        await reply(i, "Saved.")

    @app_commands.command(description="Delete a medal and remove it from everyone")
    @app_commands.autocomplete(medal=names("Medals"))
    async def delete(self, i, medal: str):
        await gate(i)
        await get_medal(medal)
        await db.delete("Medals", Name=medal)
        await db.delete("Player Medals", Medal=medal)
        await reply(i, "Deleted.")

    @app_commands.command(description="Award a medal (once per player)")
    @app_commands.autocomplete(medal=names("Medals"))
    async def award(self, i, member: discord.User, medal: str):
        await gate(i)
        name = (await get_medal(medal))["Name"]
        if await db.find("Player Medals", **{"Discord ID": member.id, "Medal": name}):
            raise Fail("They already have that medal.")
        await db.append("Player Medals", {"Discord ID": member.id, "Medal": name,
                                          "Awarded By": i.user.id, "Date": stamp()})
        await log(i.client, "Medal awarded", f"{i.user.mention} gave {name} to {member.mention}")
        await reply(i, f"Awarded {name}.")

    @app_commands.command(description="Take a medal from a player")
    @app_commands.autocomplete(medal=names("Medals"))
    async def remove(self, i, member: discord.User, medal: str):
        await gate(i)
        if not await db.delete("Player Medals", **{"Discord ID": member.id, "Medal": medal}):
            raise Fail("They don't have that medal.")
        await log(i.client, "Medal removed", f"{i.user.mention} took {medal} from {member.mention}")
        await reply(i, "Removed.")

    @app_commands.command(name="list", description="List all medals")
    async def list_medals(self, i):
        await gate(i, private=False)
        await reply(i, "\n".join(f"**{m['Name']}**: {m['Description']}" for m in await db.rows("Medals")))

    @app_commands.command(description="View a medal")
    @app_commands.autocomplete(medal=names("Medals"))
    async def view(self, i, medal: str):
        await gate(i, private=False)
        row = await get_medal(medal)
        embed = discord.Embed(title=row["Name"], description=row["Description"][:4000])
        if row["Image URL"].startswith("https://"):
            embed.set_image(url=row["Image URL"])
        embed.set_footer(text=f"{len(await db.rows('Player Medals', Medal=medal))} holders")
        await i.followup.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Medals())
