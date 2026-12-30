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
print("Done.")
