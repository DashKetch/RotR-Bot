"""Creates the chain of command in a Roblox group. Safe to run again: existing roles are kept."""
import json
import time
from pathlib import Path

import requests

import config

CLOUD = "https://apis.roblox.com"
GROUPS = "https://groups.roblox.com/v1/groups"
# these rename the group's existing top (Admin) and member roles
TOP, TOP_RANK, BASE = "The Force", 253, "E0 | Cadet"
KEY = getattr(config, "ROBLOX_GROUP_API", "None")

# highest first (name, rank number)
ROLES = [
    ("--- Upper High Command ---", 254),
    ("Supreme Chancellor", 250), ("Vice Chancellor", 240), ("Supreme Commander", 235), ("Grand General", 230),
    ("--- HICOM ---", 225),
    ("C4 | Grand Marshal", 220), ("C3 | Surface Marshal", 215), ("C2 | Marshal", 210),
    ("C1 | Regimental Commander", 205), ("Trial HICOM", 200),
    ("--- Special Roles ---", 190),
    ("Head Management", 180), ("Management", 170), ("Management Intern", 160), ("Developer", 150),
    ("--- Officer Corps ---", 100),
    ("O7 | Brigadier General", 95), ("O6 | Lieutenant Brigadier General", 90), ("O5 | Colonel", 85),
    ("O4 | Major", 80), ("O3 | Captain", 75), ("O2 | First Lieutenant", 70), ("O1 | Second Lieutenant", 65),
    ("OOT | Officer On Trial", 60),
    ("--- Enlisted Ranks ---", 55),
    ("WO3 | Chief Warrant Officer", 50), ("WO2 | Upper Warrant Officer", 45), ("WO1 | Warrant Officer", 40),
    ("E5 | Sergeant Major", 35), ("E4 | Sergeant", 30), ("E3 | Corporal", 25), ("E2 | Private", 20),
    ("E1 | Trooper", 15),
]


def call(method, url, **kwargs):
    for _ in range(5):
        res = requests.request(method, url, headers={"x-api-key": KEY}, timeout=20, **kwargs)
        if res.status_code != 429:
            return res
        time.sleep(int(res.headers.get("retry-after", 30)))
    return res


def check_access(group_id):
    info = requests.post(f"{CLOUD}/api-keys/v1/introspect", json={"apiKey": KEY}, timeout=20)
    if not info.ok:
        raise SystemExit(f"Roblox rejected the API key ({info.status_code}).")
    key = info.json()
    if not key.get("enabled", True) or key.get("expired"):
        raise SystemExit("The API key is disabled or expired.")

    scopes = [s for s in key.get("scopes", []) if s.get("name", "").startswith("group")]
    covered = [s for s in scopes if "groupIds" not in s or {str(group_id), "*"} & set(map(str, s["groupIds"]))]
    if not covered:
        raise SystemExit(f"The key has no Group permissions for group {group_id}. Add them in Creator Dashboard.")
    print("Key permissions:", ", ".join(f"{s['name']}:{'/'.join(s.get('operations', []))}" for s in covered))

    res = call("GET", f"{CLOUD}/cloud/v2/groups/{group_id}")
    if not res.ok:
        raise SystemExit(f"Can't access group {group_id}: {res.status_code} {res.text[:300]}")
    group = res.json()
    print(f"Group: {group['displayName']}")
    if group.get("owner") != f"users/{key.get('authorizedUserId')}":
        raise SystemExit(f"This key belongs to user {key.get('authorizedUserId')}, but the group owner is "
                         f"{group.get('owner')}. Use a key made on the owner's account. Nothing changed.")


def get_roles(group_id):
    res = call("GET", f"{GROUPS}/{group_id}/roles")
    if not res.ok:
        raise SystemExit(f"Couldn't list roles: {res.status_code} {res.text[:300]}")
    return [r for r in res.json()["roles"] if r["rank"] > 0]  # Guest can't be edited


def build_plan(roles):
    """[(description, method, url path, body)]"""
    top = next((r for r in roles if r["name"] == TOP), None) or max(roles, key=lambda r: r["rank"])
    base = next((r for r in roles if r.get("isBase")), min(roles, key=lambda r: r["rank"]))
    if top["name"] not in (TOP, "Admin"):
        raise SystemExit(f"This group already has its own roles (top: '{top['name']}'). "
                         "Is it the right group? Nothing changed.")
    if top["id"] == base["id"]:
        raise SystemExit("Couldn't tell the admin and member roles apart. Nothing changed.")
    plan = []
    for role, name, rank in ((top, TOP, TOP_RANK), (base, BASE, base["rank"])):
        if (role["name"], role["rank"]) != (name, rank):
            plan.append((f"change '{role['name']}' to '{name}' (rank {rank})", "PATCH", f"rolesets/{role['id']}",
                         {"name": name, "rank": rank}))
    have = {r["name"].casefold(): r for r in roles if r["id"] not in (top["id"], base["id"])}
    # created highest first: each new role is placed just above the member role
    for name, rank in ROLES:
        old = have.get(name.casefold())
        if not old:
            plan.append((f"create '{name}' (rank {rank})", "POST", "rolesets/create",
                         {"name": name, "description": name, "rank": rank}))
        elif old["rank"] != rank:
            plan.append((f"move '{name}' to rank {rank}", "PATCH", f"rolesets/{old['id']}",
                         {"name": name, "rank": rank}))
    return plan


def load_chain():
    """Swaps in a file made by convert_coc.py; Enter keeps the main group's list."""
    global TOP, TOP_RANK, BASE, ROLES
    path = input("Roles file (Enter for the main chain of command): ").strip().strip('"')
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        TOP, TOP_RANK, BASE, ROLES = data["top"], data["top_rank"], data["base"], data["roles"]


def main():
    if KEY in ("", "None"):
        raise SystemExit("Set ROBLOX_GROUP_API in config.py.")
    group_id = input("Group ID: ").strip()
    if not group_id.isdigit():
        raise SystemExit("The group ID is just the number from the group's URL.")
    check_access(group_id)
    load_chain()
    plan = build_plan(get_roles(group_id))
    if not plan:
        return print("Everything is already set up.")
    print(f"\n{len(plan)} changes:", *(f"  {step[0]}" for step in plan), sep="\n")
    if input("\nType yes to apply: ").strip().lower() != "yes":
        return print("Nothing changed.")

    failed = 0
    for text, method, path, body in plan:
        res = call(method, f"{GROUPS}/{group_id}/{path}", json=body)
        if res.status_code in (401, 403):
            raise SystemExit(f"Stopped at {text}: {res.status_code} {res.text[:300]}\n"
                             "Check the key has role write permission for this group.")
        failed += not res.ok
        print("ok" if res.ok else f"FAILED {res.status_code} {res.text[:200]}", "-", text)
        time.sleep(1.5)  # Roblox refuses overlapping role changes
    print(f"Done, {failed} failed." + (" Run again to retry them." if failed else ""))


if __name__ == "__main__":
    main()
