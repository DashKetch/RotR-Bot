"""Creates missing tabs, headers, formatting and the Index key. Never overwrites existing data."""
import gspread

import config
from sheet import TABS

RED, ORANGE, GOLD = {"red": 0.96, "green": 0.7, "blue": 0.7}, {"red": 0.99, "green": 0.82, "blue": 0.6}, {"red": 1, "green": 0.92, "blue": 0.55}
STATUS = [("KOS", "Kill on sight", RED), ("AOS", "Arrest on sight", ORANGE), ("VIP", "Very important person", GOLD)]

client = gspread.service_account(filename=config.PATH_TO_GOOGLE_CREDENTIALS,
                                 http_client=gspread.BackOffHTTPClient)  # waits out rate limits
book = client.open_by_url(config.MASTER_SHEET)
sheets = {ws.title: ws for ws in book.worksheets()}

for name, header in TABS.items():
    ws = sheets.get(name) or book.add_worksheet(name, rows=1000, cols=len(header))
    sheets[name] = ws
    first = ws.row_values(1)
    if not first:
        if ws.get_all_values() not in ([], [[]]):
            print(f"! {name}: row 1 is empty but the tab has data. Move it, then run again.")
            continue
        ws.update(values=[header], range_name="A1", value_input_option="RAW")
        ws.format("1:1", {"textFormat": {"bold": True}, "backgroundColor": {"red": 0.85, "green": 0.85, "blue": 0.85}})
        ws.freeze(rows=1)
    elif missing := [h for h in header if h not in first]:
        if len(first) + len(missing) > ws.col_count:
            ws.add_cols(len(first) + len(missing) - ws.col_count)
        ws.update(values=[missing], range_name=gspread.utils.rowcol_to_a1(1, len(first) + 1), value_input_option="RAW")
    # IDs must stay text, or Sheets rounds long Discord IDs typed by hand
    formats = []
    for i, title in enumerate(ws.row_values(1)):
        if title.endswith(("ID", "By")) or title in ("Value", "Allowed Roles", "Group Roles"):
            col = gspread.utils.rowcol_to_a1(2, i + 1).rstrip("2")
            formats.append({"range": f"{col}2:{col}", "format": {"numberFormat": {"type": "TEXT"}}})
    if formats:
        ws.batch_format(formats)  # one write per tab
    print(f"ok {name}")

players = sheets["Players"]
meta = book.fetch_sheet_metadata()
has_rules = any(s.get("conditionalFormats") for s in meta["sheets"] if s["properties"]["sheetId"] == players.id)
if not has_rules:
    col = players.row_values(1).index("Status")
    book.batch_update({"requests": [{"addConditionalFormatRule": {"index": 0, "rule": {
        "ranges": [{"sheetId": players.id, "startRowIndex": 1, "startColumnIndex": col, "endColumnIndex": col + 1}],
        "booleanRule": {"condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": key}]},
                        "format": {"backgroundColor": color}}}}} for key, _, color in STATUS]})

index = sheets.get("Index") or book.add_worksheet("Index", rows=100, cols=4)
if index.get_all_values() in ([], [[]]):
    index.update(values=[["Status", "Meaning"]] + [[k, m] for k, m, _ in STATUS], range_name="A1")
if index.acell("A1").value == "Status":  # also repairs a run that stopped partway
    index.batch_format([{"range": "A1:B1", "format": {"textFormat": {"bold": True}}}]
                       + [{"range": f"A{n}", "format": {"backgroundColor": c}} for n, (_, _, c) in enumerate(STATUS, start=2)])


def records(ws):
    values = ws.get_all_values()
    return values[0], [dict(zip(values[0], line)) for line in values[1:] if any(line)]


def put(ws, match, values):
    header, rows = records(ws)
    for n, row in enumerate(ws.get_all_values()[1:], start=2):
        current = dict(zip(header, row))
        if all(current.get(k) == str(v) for k, v in match.items()):
            ws.batch_update([{"range": gspread.utils.rowcol_to_a1(n, header.index(k) + 1), "values": [[str(v)]]}
                             for k, v in values.items()], value_input_option="RAW")
            return
    new = {**match, **values}
    ws.append_row([str(new.get(h, "")) for h in header], value_input_option="RAW", table_range="A1")


# 0.5.1 layout change
factions, servers, settings = sheets["Factions"], sheets["Servers"], sheets["Bot Settings"]
old = []
header, units = records(factions)
if "Role ID" in header:
    for u in units:
        if u.get("Type") == "Division" and u["Role ID"]:
            put(servers, {"Linked To": u["Name"], "Type": "Division"}, {"Name": u["Name"], "Role ID": u["Role ID"]})
    old.append(("Factions 'Role ID' column", lambda: factions.delete_columns(factions.row_values(1).index("Role ID") + 1)))
header, rows = records(servers)
if "Verified Role ID" in header:
    for row in rows:
        if row["Verified Role ID"] and row["Server ID"]:
            put(settings, {"Server ID": row["Server ID"], "Key": "verified_role"}, {"Value": row["Verified Role ID"]})
    old.append(("Servers 'Verified Role ID' column", lambda: servers.delete_columns(servers.row_values(1).index("Verified Role ID") + 1)))
if "Ranks" in sheets:
    _, ranks = records(sheets["Ranks"])
    for u in units:
        mine = sorted((r for r in ranks if r["Faction"] == u["Name"]), key=lambda r: int(r["Order"] or 0), reverse=True)
        if mine and not u.get("Ranks"):
            put(factions, {"Name": u["Name"]}, {"Ranks": "; ".join(r["Rank"] for r in mine)})
    old.append(("Ranks tab", lambda: book.del_worksheet(sheets["Ranks"])))
if old:
    print("Data has been copied. No longer used:", ", ".join(name for name, _ in old))
    if input("Type yes to delete them: ").strip().lower() == "yes":
        for _, delete in old:
            delete()
print("Done.")
