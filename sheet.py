import asyncio
import time

import gspread
from gspread.utils import rowcol_to_a1

import config

TABS = {
    "Bot Settings": ["Server ID", "Key", "Value"],
    "Players": ["Discord ID", "Roblox ID", "Roblox Name", "Faction", "Rank", "XP", "Status", "Verified At",
                "Division", "Division Rank", "Ban", "Group Rank", "Group Roles"],
    "Auto Roles": ["Group ID", "Group Role ID", "Group Role", "Role ID"],
    "Medals": ["Name", "Description", "Image URL"],
    "Player Medals": ["Discord ID", "Medal", "Awarded By", "Date"],
    "Factions": ["Name", "Description", "Role ID", "Group ID", "Type", "Owner ID", "Server ID"],
    "Ranks": ["Faction", "Rank", "Order", "Role ID", "Group Rank"],
    "Bans": ["Case", "Type", "Discord ID", "Roblox ID", "Moderator ID", "Reason", "Date", "Expires", "Active"],
    "Servers": ["Server ID", "Name", "Type", "Linked To", "Verified Role ID"],
    "Permissions": ["Command", "Level", "Allowed Roles"],
    "Moderation Log": ["Case", "Date", "Action", "Discord ID", "Roblox ID", "Moderator ID", "Reason"],
    "Gamepasses": ["Gamepass ID", "Name"],
    "Command Log": ["Date", "User ID", "User", "Server", "Command", "Arguments", "Result"],
}
TTL = 30  # seconds before manual edits to the sheet are picked up


def _same(row, match):
    return all(str(row.get(k, "")).casefold() == str(v).casefold() for k, v in match.items())


class Store:
    def __init__(self):
        self.sheets, self.cache = {}, {}
        self.lock = asyncio.Lock()

    def connect(self):
        client = gspread.service_account(filename=config.PATH_TO_GOOGLE_CREDENTIALS,
                                         http_client=gspread.BackOffHTTPClient)  # retries rate limits
        self.sheets = {ws.title: ws for ws in client.open_by_url(config.MASTER_SHEET).worksheets()}
        missing = [t for t in TABS if t not in self.sheets]
        if missing:
            raise SystemExit(f"Missing tabs {missing}. Run: python setup_sheet.py")

    async def _load(self, tab, fresh=False):
        cached = self.cache.get(tab)
        if cached and not fresh and time.monotonic() - cached[0] < TTL:
            return cached[1], cached[2]
        values = await asyncio.to_thread(self.sheets[tab].get_all_values)
        header = values[0]
        rows = []
        for n, line in enumerate(values[1:], start=2):
            if any(line):
                rows.append({**dict(zip(header, line)), "_row": n})
        self.cache[tab] = (time.monotonic(), header, rows)
        return header, rows

    async def rows(self, tab, **match):
        async with self.lock:
            _, rows = await self._load(tab)
        return [dict(r) for r in rows if _same(r, match)]

    async def find(self, tab, **match):
        found = await self.rows(tab, **match)
        return found[0] if found else None

    async def _append(self, tab, header, values):
        line = [str(values.get(h, "")) for h in header]
        await asyncio.to_thread(self.sheets[tab].append_row, line, value_input_option="RAW", table_range="A1")
        self.cache.pop(tab, None)

    async def append(self, tab, values):
        async with self.lock:
            header, _ = await self._load(tab, fresh=True)
            await self._append(tab, header, values)

    async def upsert(self, tab, match, values):
        """Change only the given cells, or add a row if nothing matches."""
        async with self.lock:
            header, rows = await self._load(tab, fresh=True)
            row = next((r for r in rows if _same(r, match)), None)
            if not row:
                return await self._append(tab, header, {**match, **values})
            cells = [{"range": rowcol_to_a1(row["_row"], header.index(k) + 1), "values": [[str(v)]]}
                     for k, v in values.items()]
            if cells:
                await asyncio.to_thread(self.sheets[tab].batch_update, cells, value_input_option="RAW")
                self.cache.pop(tab, None)

    async def append_many(self, tab, items):
        async with self.lock:
            header, _ = await self._load(tab, fresh=True)
            lines = [[str(v.get(h, "")) for h in header] for v in items]
            await asyncio.to_thread(self.sheets[tab].append_rows, lines, value_input_option="RAW", table_range="A1")
            self.cache.pop(tab, None)

    async def update_where(self, tab, match, values):
        """One write for every matching row."""
        async with self.lock:
            header, rows = await self._load(tab, fresh=True)
            cells = [{"range": rowcol_to_a1(r["_row"], header.index(k) + 1), "values": [[str(v)]]}
                     for r in rows if _same(r, match) for k, v in values.items()]
            if cells:
                await asyncio.to_thread(self.sheets[tab].batch_update, cells, value_input_option="RAW")
                self.cache.pop(tab, None)

    async def delete(self, tab, **match):
        async with self.lock:
            _, rows = await self._load(tab, fresh=True)
            hits = [r["_row"] for r in rows if _same(r, match)]
            for n in reversed(hits):
                await asyncio.to_thread(self.sheets[tab].delete_rows, n)
            self.cache.pop(tab, None)
            return len(hits)

    async def log_case(self, values):
        async with self.lock:
            header, rows = await self._load("Moderation Log", fresh=True)
            case = max((int(r["Case"]) for r in rows if r["Case"].isdigit()), default=0) + 1
            await self._append("Moderation Log", header, {**values, "Case": case})
            return case


db = Store()
