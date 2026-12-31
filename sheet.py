import asyncio
import time

import gspread
from gspread.utils import rowcol_to_a1

import config

TABS = {
    "Bot Settings": ["Server ID", "Key", "Value"],
    "Players": ["Discord ID", "Roblox ID", "Roblox Name", "Faction", "Rank", "XP", "Status", "Verified At",
                "Division", "Division Rank", "Ban", "Group Rank", "Group Roles", "Subdivisions", "Extra Divisions",
                "Extra Factions"],
    "Auto Roles": ["Group ID", "Group Role ID", "Group Role", "Role ID"],
    "Medals": ["Name", "Description", "Image URL"],
    "Player Medals": ["Discord ID", "Medal", "Awarded By", "Date"],
    "Factions": ["Name", "Description", "Group ID", "Type", "Owner ID", "Server ID", "Ranks"],
    "Bans": ["Case", "Type", "Discord ID", "Roblox ID", "Moderator ID", "Reason", "Date", "Expires", "Active"],
    "Servers": ["Server ID", "Name", "Type", "Linked To", "Role ID"],
    "Permissions": ["Command", "Level", "Allowed Roles"],
    "Moderation Log": ["Case", "Date", "Action", "Discord ID", "Roblox ID", "Moderator ID", "Reason"],
    "Gamepasses": ["Gamepass ID", "Name"],
    "Command Log": ["Date", "User ID", "User", "Server", "Command", "Arguments", "Result"],
}
TTL = 30  # seconds before manual edits to the sheet are picked up


def _same(row, match):
    return all(str(row.get(k, "")).casefold() == str(v).casefold() for k, v in match.items())


class Store:
    def __init__(self, tabs=TABS, url=None, create=False):
        self.tabs, self.url, self.create = tabs, url or config.MASTER_SHEET, create
        self.sheets, self.cache = {}, {}
        self.lock = asyncio.Lock()

    def connect(self):
        client = gspread.service_account(filename=config.PATH_TO_GOOGLE_CREDENTIALS,
                                         http_client=gspread.BackOffHTTPClient)  # retries rate limits
        book = client.open_by_url(self.url)
        sheets = {ws.title: ws for ws in book.worksheets()}
        missing = [t for t in self.tabs if t not in sheets]
        if missing and not self.create:
            raise SystemExit(f"Missing tabs {missing}. Run: python setup_sheet.py")
        if self.create:  # this sheet sets itself up, without touching existing data
            for name, header in self.tabs.items():
                ws = sheets.get(name) or book.add_worksheet(name, rows=1000, cols=len(header))
                if not ws.get_all_values() or ws.get_all_values() == [[]]:
                    ws.update(values=[header], range_name="A1", value_input_option="RAW")
                    ws.format("1:1", {"textFormat": {"bold": True}})
                    ws.freeze(rows=1)
                elif missing_columns := [h for h in header if h not in ws.row_values(1)]:
                    first = ws.row_values(1)
                    if set(first) - set(header):  # not a tab the bot made
                        raise RuntimeError(f"Tab '{name}' already has other data. Rename it and restart.")
                    if len(first) + len(missing_columns) > ws.col_count:
                        ws.add_cols(len(first) + len(missing_columns) - ws.col_count)
                    ws.update(values=[missing_columns], value_input_option="RAW",
                              range_name=rowcol_to_a1(1, len(first) + 1))
                sheets[name] = ws
        self.sheets = sheets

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

    async def add_numbered(self, tab, column, values):
        """Appends a row with the next free number in `column` and returns it."""
        async with self.lock:
            header, rows = await self._load(tab, fresh=True)
            number = max((int(r[column]) for r in rows if r[column].isdigit()), default=0) + 1
            await self._append(tab, header, {**values, column: number})
            return number

    async def log_case(self, values):
        return await self.add_numbered("Moderation Log", "Case", values)


DEV_TABS = {
    "Changes": ["ID", "Date", "Author ID", "Author", "Summary", "Description", "Files", "Post", "Version"],
    "Bugs": ["ID", "Date", "Author", "Title", "Details", "Priority", "Status", "Assignee ID", "Post"],
    "Todo": ["ID", "Date", "Author", "Title", "Details", "Priority", "Status", "Assignee ID", "Post"],
}
DEV_URL = getattr(config, "DEV_SHEET",
                  "https://docs.google.com/spreadsheets/d/17X-xxmE31UHyQt7UUkRN76V2H8VhNn3WVgeOI4mnW6I/edit")

db = Store()
dev = Store(DEV_TABS, DEV_URL, create=True)
