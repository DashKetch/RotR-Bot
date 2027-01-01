"""Compares group role permissions with the policy below and lists what to switch. It changes nothing.

API keys can read role permissions but not set them, so flip the switches on Roblox, then run this again.
"""
from getpass import getpass

import config
import setup_group as group

MAIN_GROUP_ID = getattr(config, "MAIN_GROUP_ID", 178513657)

HICOM = {"changeRank": "Assign or remove roles", "acceptRequests": "Approve join requests",
         "exileMembers": "Kick members", "banMembers": "Ban members", "viewAuditLog": "View audit logs",
         "createGroupShout": "Post announcements or shouts", "lockPosts": "Lock posts", "pinPosts": "Pin posts",
         "removePosts": "Remove posts", "removeComments": "Remove comments"}
CREATION = {"createAvatarItems": "Create avatar items", "manageAvatarItems": "Manage avatar items",
            "manageGroupUniverses": "Manage experiences", "viewUniverseAnalytics": "View analytics"}
# nobody gets these from the policy
NOBODY = {"deleteWallPosts": "Delete wall posts", "manageRelationships": "Manage allies and enemies",
          "spendGroupFunds": "Spend funds", "advertiseGroup": "Advertise", "createApiKeys": "Create API keys",
          "manageApiKeys": "Manage API keys", "manageCategories": "Manage forum categories",
          "manageBlockedWords": "Manage blocked words", "viewBlockedWords": "View blocked words",
          "bypassSlowMode": "Bypass slow mode"}
LABELS = HICOM | CREATION | NOBODY  # basic viewing and posting switches are left as they are


def get_roles(group_id):
    out, params = [], {"maxPageSize": 20}
    while True:
        res = group.call("GET", f"{group.CLOUD}/cloud/v2/groups/{group_id}/roles", params=params)
        if not res.ok:
            raise SystemExit(f"Couldn't list roles: {res.status_code} {res.text[:300]}")
        data = res.json()
        out += data["groupRoles"]
        if not data.get("nextPageToken"):
            return out
        params["pageToken"] = data["nextPageToken"]


def audit(roles, is_main):
    """[(role name, [switch on], [switch off])] for every role that doesn't match."""
    ranked = sorted((r for r in roles if r.get("rank", 0) > 0), key=lambda r: -r["rank"])
    management = next((r["rank"] for r in ranked if r["displayName"].casefold() == "management"), None)
    top = next(r for r in ranked if not r["displayName"].startswith("---"))
    section, found_hicom, out = "", False, []
    for role in ranked:
        name = role["displayName"]
        if name.startswith("---"):
            section = name.casefold()
        if role is top:  # ownership: left alone
            continue
        separator = name.startswith("---")
        hicom = not separator and ("hicom" in section or "high command" in section) and "trial" not in name.casefold()
        found_hicom |= hicom
        wanted = set()
        if hicom or (is_main and not separator and management and role["rank"] >= management):
            wanted |= set(HICOM)
        if is_main and name.casefold() == "developer":
            wanted |= set(CREATION)
        if "permissions" not in role:
            raise SystemExit("This key can't see the role permissions. Use a key from the group owner.")
        has = {k for k, v in role["permissions"].items() if v and k in LABELS}
        if has != wanted:
            out.append((name, [LABELS[k] for k in LABELS if k in wanted - has],
                        [LABELS[k] for k in LABELS if k in has - wanted]))
    if not found_hicom:
        raise SystemExit("No HICOM or High Command separator found, so I can't tell who HICOM is.")
    return out


def main():
    group.KEY = getpass("Group owner's API key (Enter to use config.py): ").strip() or group.KEY
    group_id = input("Group ID: ").strip()
    if not group_id.isdigit():
        raise SystemExit("The group ID is just the number from the group's URL.")
    changes = audit(get_roles(group_id), int(group_id) == MAIN_GROUP_ID)
    if not changes:
        return print("All roles match the policy.")
    for name, on, off in changes:
        print(f"\n{name}")
        if on:
            print("  turn ON: ", ", ".join(on))
        if off:
            print("  turn OFF:", ", ".join(off))
    print(f"\n{len(changes)} role(s) to change under Configure Community > Roles.")


if __name__ == "__main__":
    main()
