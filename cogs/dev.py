import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from core import DEV_ROLE_ID, gate, reply, set_setting, setting, stamp
from roblox import Fail
from sheet import dev

Title = app_commands.Range[str, 1, 200]
Long = app_commands.Range[str, 1, 4000]


def choices(*names):
    return [app_commands.Choice(name=n, value=n) for n in names]


PRIORITY = choices("Low", "Medium", "High", "Critical")
BUG_STATUS = choices("Open", "In Progress", "Fixed", "Won't Fix")
TODO_STATUS = choices("Open", "In Progress", "Done")
CLOSED = ("Fixed", "Won't Fix", "Done")


async def start(i):
    await gate(i)
    if not dev.sheets:
        raise Fail("The dev sheet isn't connected. Share it with the service account, then restart the bot.")


async def find(tab, number):
    row = await dev.find(tab, ID=number)
    if not row:
        raise Fail(f"Nothing in {tab} with ID {number}.")
    return row


# seeded into the master sheet's Bot Settings tab on first start, then read from there
SETTINGS = {"dev_role": DEV_ROLE_ID, "dev_log_channel": 1587983663264563371,
            "dev_todo_channel": 1587983972191699004, "dev_release_channel": 1586533704963072121,
            "dev_bug_channel": 1587983663264563371}
KINDS = {"changes": "dev_log_channel", "todo": "dev_todo_channel", "releases": "dev_release_channel",
         "bugs": "dev_bug_channel"}


async def channel_for(client, key):
    channel = client.get_channel(await setting(key) or SETTINGS[key])
    if not channel:
        raise Fail(f"I can't see the channel set for {key}. Check my access, or use /log channel.")
    return channel


async def publish(i, key, embed, attachments=()):
    """Posts to the channel stored under `key` and returns the message link."""
    channel = await channel_for(i.client, key)
    limit = channel.guild.filesize_limit
    if sum(a.size for a in attachments) > limit:
        raise Fail(f"Those files are over this server's {limit // 1_000_000} MB upload limit.")
    try:
        files = [await a.to_file() for a in attachments]
        image = next((f for a, f in zip(attachments, files) if (a.content_type or "").startswith("image/")), None)
        if image:
            embed.set_image(url=f"attachment://{image.filename}")
        return (await channel.send(embed=embed, files=files)).jump_url
    except discord.HTTPException as e:
        raise Fail(f"Couldn't post in {channel.mention}. I need Send Messages, Embed Links and Attach Files. ({e.status})")


async def notice(i, key, text):
    """A short record of a command. A missing channel never breaks the command itself."""
    try:
        channel = await channel_for(i.client, key)
        await channel.send(embed=discord.Embed(description=f"{i.user.mention} {text}"[:4000]))
    except (Fail, discord.HTTPException) as e:
        logging.warning("Dev log not posted: %s", e)


async def create(i, key, tab, values, embed_title, description, attachments=()):
    """Saves the row, posts it, and undoes the row if posting fails."""
    number = await dev.add_numbered(tab, "ID", {**values, "Date": stamp(), "Author": str(i.user)})
    embed = discord.Embed(title=f"{embed_title} #{number}: {values.get('Summary') or values['Title']}"[:256],
                          description=description[:4096])
    embed.set_footer(text=f"{i.user} | {stamp()}")
    try:
        link = await publish(i, key, embed, attachments)
    except Fail:
        await dev.delete(tab, ID=number)
        raise
    await dev.upsert(tab, {"ID": number}, {"Post": link})
    await reply(i, f"Saved as #{number}: {link}")


def listing(rows, text):
    return "\n".join(text(r) for r in rows) or "Nothing found."


class DevLog(commands.GroupCog, group_name="log"):
    async def cog_load(self):
        for key, value in SETTINGS.items():
            if not await setting(key):
                await set_setting(key, value)
        try:
            await asyncio.to_thread(dev.connect)
        except Exception:  # the rest of the bot should still run
            logging.exception("Couldn't open the dev sheet")

    @app_commands.command(description="Log a change, with screenshots or clips")
    async def change(self, i, summary: Title, visual1: discord.Attachment, long_description: Long = "",
                     visual2: discord.Attachment = None, visual3: discord.Attachment = None,
                     visual4: discord.Attachment = None):
        await start(i)
        files = [a for a in (visual1, visual2, visual3, visual4) if a]
        values = {"Author ID": i.user.id, "Summary": summary, "Description": long_description,
                  "Files": ", ".join(a.filename for a in files)}
        await create(i, "dev_log_channel", "Changes", values, "Change", long_description, files)

    @app_commands.command(name="list", description="Recent changes")
    async def recent(self, i, author: discord.User = None, count: app_commands.Range[int, 1, 25] = 10):
        await start(i)
        rows = await dev.rows("Changes", **({"Author ID": author.id} if author else {}))
        await notice(i, "dev_log_channel", "listed recent changes")
        await reply(i, listing(rows[::-1][:count], lambda r: f"**#{r['ID']}** {r['Summary'][:80]} ({r['Author']}, "
                                                            f"{r['Version'] or 'unreleased'})"))

    @app_commands.command(description="Show one change")
    async def view(self, i, change_id: int):
        await start(i)
        r = await find("Changes", change_id)
        await notice(i, "dev_log_channel", f"viewed change #{change_id}")
        await reply(i, f"**#{r['ID']} {r['Summary']}**\n{r['Author']} | {r['Date']} | {r['Version'] or 'unreleased'}\n"
                       f"{r['Post']}\n{r['Description'][:1500]}")

    @app_commands.command(description="Fix a change's text in the sheet")
    async def edit(self, i, change_id: int, summary: Title = None, long_description: Long = None):
        await start(i)
        await find("Changes", change_id)
        new = {k: v for k, v in (("Summary", summary), ("Description", long_description)) if v}
        if not new:
            raise Fail("Give a new summary or description.")
        await dev.upsert("Changes", {"ID": change_id}, new)
        await notice(i, "dev_log_channel", f"edited change #{change_id}\n" + "\n".join(f"{k}: {v}" for k, v in new.items()))
        await reply(i, "Updated. The original post is unchanged.")

    @app_commands.command(description="Delete a change from the sheet")
    async def delete(self, i, change_id: int):
        await start(i)
        if not await dev.delete("Changes", ID=change_id):
            raise Fail("No change with that ID.")
        await notice(i, "dev_log_channel", f"deleted change #{change_id}")
        await reply(i, "Deleted. Remove its post by hand if needed.")

    @app_commands.command(description="Group unreleased changes into a version and post patch notes")
    async def release(self, i, version: app_commands.Range[str, 1, 30], notes: Long = ""):
        await start(i)
        if await dev.rows("Changes", Version=version):
            raise Fail("That version already exists.")
        rows = await dev.rows("Changes", Version="")
        if not rows:
            raise Fail("No unreleased changes.")
        lines = "\n".join(f"- {r['Summary']} (#{r['ID']})" for r in rows)
        text = f"{notes}\n\n{lines}".strip()
        if len(text) > 4096:
            text = text[:4000] + "\n... see the sheet for the rest"
        link = await publish(i, "dev_release_channel", discord.Embed(title=f"Release {version}", description=text))
        await dev.update_where("Changes", {"Version": ""}, {"Version": version})
        await notice(i, "dev_log_channel", f"released {version}: {link}")
        await reply(i, f"Released {len(rows)} change(s): {link}")

    @app_commands.command(description="Change where a kind of dev log is posted")
    @app_commands.choices(kind=choices(*KINDS))
    async def channel(self, i, kind: str, channel: discord.TextChannel):
        await gate(i)
        await set_setting(KINDS[kind], channel.id)
        await notice(i, "dev_log_channel", f"set the {kind} channel to {channel.mention}")
        await reply(i, f"{kind.title()} go to {channel.mention}.")


class Bug(commands.GroupCog, group_name="bug"):
    @app_commands.command(description="Report a bug")
    @app_commands.choices(priority=PRIORITY)
    async def report(self, i, title: Title, details: Long, priority: str = "Medium",
                     visual: discord.Attachment = None):
        await start(i)
        values = {"Title": title, "Details": details, "Priority": priority, "Status": "Open"}
        await create(i, "dev_bug_channel", "Bugs", values, f"Bug ({priority})", details, [visual] if visual else [])

    @app_commands.command(name="list", description="Bugs, open ones by default")
    @app_commands.choices(status=BUG_STATUS)
    async def show(self, i, status: str = ""):
        await start(i)
        await notice(i, "dev_bug_channel", "listed bugs")
        rows = [r for r in await dev.rows("Bugs") if (r["Status"] == status if status else r["Status"] not in CLOSED)]
        await reply(i, listing(rows, lambda r: f"**#{r['ID']}** [{r['Priority']}, {r['Status']}] {r['Title'][:80]}"
                                              + (f" <@{r['Assignee ID']}>" if r["Assignee ID"] else "")))

    @app_commands.command(description="Change a bug's status, priority or assignee")
    @app_commands.choices(status=BUG_STATUS, priority=PRIORITY)
    async def update(self, i, bug_id: int, status: str = "", priority: str = "", assignee: discord.User = None):
        await update_item(i, "Bugs", bug_id, status, priority, assignee)


async def update_item(i, tab, number, status, priority, assignee):
    await start(i)
    await find(tab, number)
    new = {"Status": status, "Priority": priority, "Assignee ID": assignee.id if assignee else ""}
    new = {k: v for k, v in new.items() if v}
    if not new:
        raise Fail("Give something to change.")
    await dev.upsert(tab, {"ID": number}, new)
    key, label = ("dev_todo_channel", "task") if tab == "Todo" else ("dev_bug_channel", "bug")
    changes = ", ".join(f"{k}: <@{v}>" if k == "Assignee ID" else f"{k}: {v}" for k, v in new.items())
    await notice(i, key, f"updated {label} #{number}. {changes}")
    await reply(i, f"Updated #{number}.")


class Todo(commands.GroupCog, group_name="todo"):
    @app_commands.command(description="Add a task")
    @app_commands.choices(priority=PRIORITY)
    async def add(self, i, title: Title, details: Long = "", assignee: discord.User = None, priority: str = "Medium"):
        await start(i)
        values = {"Title": title, "Details": details, "Priority": priority, "Status": "Open",
                  "Assignee ID": assignee.id if assignee else ""}
        text = details + (f"\nAssigned to {assignee.mention}" if assignee else "")
        await create(i, "dev_todo_channel", "Todo", values, f"Task ({priority})", text)

    @app_commands.command(name="list", description="Open tasks")
    async def show(self, i, mine: bool = False):
        await start(i)
        await notice(i, "dev_todo_channel", "listed their tasks" if mine else "listed open tasks")
        rows = [r for r in await dev.rows("Todo") if r["Status"] not in CLOSED
                and (not mine or r["Assignee ID"] == str(i.user.id))]
        await reply(i, listing(rows, lambda r: f"**#{r['ID']}** [{r['Priority']}, {r['Status']}] {r['Title'][:80]}"
                                              + (f" <@{r['Assignee ID']}>" if r["Assignee ID"] else "")))

    @app_commands.command(description="Change a task's status, priority or assignee")
    @app_commands.choices(status=TODO_STATUS, priority=PRIORITY)
    async def update(self, i, task_id: int, status: str = "", priority: str = "", assignee: discord.User = None):
        await update_item(i, "Todo", task_id, status, priority, assignee)


async def setup(bot):
    for cog in (DevLog(), Bug(), Todo()):
        await bot.add_cog(cog)
