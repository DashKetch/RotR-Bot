"""Applies the role permission policy below to a group, after showing the changes and asking.

Writing uses an older Roblox endpoint (needs group.role:write). Every change is read back, and
anything Roblox didn't accept is listed so you can switch it by hand.
"""
import time
from getpass import getpass

import config
import setup_group as group

# names the older write endpoint uses, where they differ from the ones used for reading
LEGACY = {"acceptRequests": "inviteMembers", "exileMembers": "removeMembers", "viewAuditLog": "viewAuditLogs",
          "createGroupShout": "postToStatus", "createAvatarItems": "createItems", "manageAvatarItems": "manageItems",
          "manageGroupUniverses": "manageGroupGames", "deleteWallPosts": "deleteFromWall"}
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
    """[(role, {permission: wanted value})] for every role that doesn't match."""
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
            out.append((role, {k: k in wanted for k in LABELS if k in has ^ wanted}))
    if not found_hicom:
        raise SystemExit("No HICOM or High Command separator found, so I can't tell who HICOM is.")
    return out


def permissions(group_id, role_id):
    res = group.call("GET", f"{group.CLOUD}/cloud/v2/groups/{group_id}/roles/{role_id}")
    if not res.ok:
        raise SystemExit(f"Couldn't read a role back: {res.status_code} {res.text[:300]}")
    return {k for k, v in res.json().get("permissions", {}).items() if v}


def apply(group_id, changes):
    """One switch at a time, so an unknown name can't block the rest. Returns what's left to do."""
    left = []
    for role, wanted in changes:
        before, errors = permissions(group_id, role["id"]), {}
        for key, value in wanted.items():
            res = group.call("PATCH", f"{group.GROUPS}/{group_id}/roles/{role['id']}/permissions",
                             json={"permissions": {LEGACY.get(key, key): value}})
            if res.status_code == 401:
                raise SystemExit(f"Roblox didn't accept the API key for this: {res.text[:200]}\n"
                                 "Nothing more was tried. Switch the permissions by hand.")
            if not res.ok:
                errors[key] = res.status_code
            time.sleep(1)
            after = permissions(group_id, role["id"])
            if (before ^ after) - {key}:  # safety: stop if a write touches anything else
                raise SystemExit(f"Stopped: changing {key} on {role['displayName']} also changed "
                                 f"{', '.join((before ^ after) - {key})}. Check that role on Roblox.")
            before = after
        missed = {k: v for k, v in wanted.items() if (k in before) != v}
        print(f"{role['displayName']}: {len(wanted) - len(missed)}/{len(wanted)} applied"
              + (f" (errors: {sorted(set(errors.values()))})" if errors else ""))
        if missed:
            left.append((role, missed))
    return left


def show(changes):
    for role, wanted in changes:
        print(f"\n{role['displayName']}")
        for state, label in ((True, "  turn ON: "), (False, "  turn OFF:")):
            if names := [LABELS[k] for k, v in wanted.items() if v is state]:
                print(label, ", ".join(names))


def main():
    group.KEY = getpass("Group owner's API key (Enter to use config.py): ").strip() or group.KEY
    group_id = input("Group ID: ").strip()
    if not group_id.isdigit():
        raise SystemExit("The group ID is just the number from the group's URL.")
    changes = audit(get_roles(group_id), int(group_id) == MAIN_GROUP_ID)
    if not changes:
        return print("All roles match the policy.")
    show(changes)
    if input(f"\nType yes to change {len(changes)} role(s): ").strip().lower() != "yes":
        return print("Nothing changed.")
    left = apply(group_id, changes)
    if not left:
        return print("Done. All roles match the policy.")
    print("\nSwitch these by hand under Configure Community > Roles:")
    show(left)


if __name__ == "__main__":
    main()
