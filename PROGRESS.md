# RoR-Bot

Discord bot for the Star Wars roleplay game. All data lives in the master Google Sheet.

## Setup
1. **Sheet:** set sharing to Restricted, then share it as Editor with the `client_email` in `credentials.json`. Enable the Google Sheets API and Drive API in that Google Cloud project.
2. **Discord:** enable the Server Members Intent and decide on "Public Bot" (see Faction servers below). Invite with the `bot` and `applications.commands` scopes and these permissions: Manage Roles, Manage Nicknames, Kick, Ban, Moderate Members, View Channels, Send Messages, Embed Links. Drag the bot's role above every role it manages.
3. **config.py:** fill in `DISCORD_TOKEN`, `ROBLOX_API`, `MAIN_GUILD_ID`. Keep `config.py` and `credentials.json` private.
4. **Run:** `pip install -r requirements.txt`, `python setup_sheet.py`, `python bot.py`.
5. **First commands:** `/settings staffrole` (Owner, Admin, Mod), `/settings logchannel`, `/server verifiedrole` (each server), `/division create`, `/server register`. Discord administrators of the main server count as Owner.

**Faction servers:** players can only invite the bot if "Public Bot" is on. If you keep it off, you add it to each faction server yourself.

### Roblox API key (Creator Dashboard > Open Cloud > API keys)
Restrict it to universe `10796057075` and add your bot host's IP.

| API | Permissions |
| --- | --- |
| User restrictions | `universe.user-restriction:read`, `universe.user-restriction:write` |
| Messaging service | `universe-messaging-service:publish` |
| Memory store sorted map | `memory-store.sorted-map:read` |

### Game
Put `roblox/RoRBridge.server.lua` in ServerScriptService as a Script, turn on `Players.BanningEnabled`, and publish. Test server commands in a live server, not Studio.

## How it works
- **Servers:** Main, Division (official battalions), Faction (player-run battalions) and Other (e.g. CIS). Community bans, kicks and timeouts apply in all of them.
- **Divisions and factions:** a player can be in one of each. Staff run divisions. Players found and run their own factions, and join by invite.
- **Permissions:** each command has a level (everyone, mod, admin, owner) plus optional extra roles. Edit the Permissions tab or use `/permissions`. Owner-only settings are locked.
- **Bans:** `/ban game` is game only, temporary or permanent. `/ban community` is permanent, all servers and the game. Both are tracked in the Bans tab and the Players `Ban` column.
- **Group sync:** give a division a Group ID and its ranks a group rank number, and `/verify` and `/update` set them from Roblox. Not tested, as there is no group yet.
- Manual sheet edits are picked up within 30 seconds. Don't rename tabs or headers. Run only one copy of the bot.

## Changelog
### 0.1.0 (2026-12-27)
- Sheet storage and `setup_sheet.py` (status colors and key on Index)
- `/help`, `/settings`, `/verify`, `/unverify`, `/update`, `/profile`, `/status`, `/xp`
- `/faction` (factions, ranks, assignment) and `/medal`
- `/warn`, `/kick`, `/timeout`, `/ban`, `/unban`, `/check`
- `/game servers|find|shutdown|ban|unban` and the in-game bridge script

### 0.2.0 (2026-12-27)
- Run `python setup_sheet.py` again: it adds the new tabs and columns
- Divisions, player-owned factions with invites, server types
- Editable command permissions
- Game and community bans (replace `/ban`, `/unban`, `/game ban|unban`)
- `/settings verifiedrole` moved to `/server verifiedrole`; new members get their roles on joining
- Group rank sync for divisions

### Not done yet
Syncing ranks into the game, group moderation, inspections notifier, schedule updates, polls, global events, gamepasses, bot update notifications.

### 0.2.1 (2026-12-27)
- Fixed `setup_sheet.py` stopping on Google's write limit (429): it now waits, retries and uses fewer writes

### 0.2.2 (2026-12-27)
- Startup now logs the number of synced commands and the servers the bot is in

### 0.2.3 (2026-12-27)
- Commands now sync to each server after login, and when the bot joins a new one, so they appear at once

### 0.3.0 (2026-12-27)
- `setup_group.py`: asks for a group ID, checks the API key, previews and then creates the chain of command
- Uses Roblox's experimental role endpoints. Needs Group permissions (read, and role read/write) on the API key
- Role permissions are not set by the script. Set them by hand from Developer upward

### 0.3.1 (2026-12-27)
- Group setup needs the group owner's API key (asked for at start, not saved)
- Added section separator roles. The Force (renamed Admin) moves to rank 253

### 0.4.0 (2026-12-28)
- Run `python setup_sheet.py` again for the new Auto Roles tab and Players columns
- All group features use `ROBLOX_GROUP_API` (needs `group:read` and `group:write`; `setup_group.py` also needs `group.role:read` and `group.role:write`)
- `/group link|roles|setrank|promote|demote|removerole|requests|accept|decline`
- `/autorole add|remove|list|match`: Discord roles follow group roles, checked on verify, `/update` and every 15 minutes
- Division group ranks now sync through the group key. Add each division group to that key
- Ranking follows chain of command: below your own group rank only (bot owners exempt)
- Community bans strip group roles. API keys can't kick or ban from a group, so do that on Roblox
- `/check` lists the player's groups

First time: `/group link 178513657`, then `/autorole match`.

### 0.4.1 (2026-12-29)
- Fixed `/verify` never finding the words: the profile text is now read through Open Cloud with `ROBLOX_API`

### 0.5.0 (2026-12-29)
- Run `python setup_sheet.py` again for the new Command Log tab
- Every slash command is recorded (tab and `bot.log`), including refused and failed ones
- Optional channels: `/settings logchannel <channel> commands` and `members` (joins, leaves, bans, verifications)
- `python convert_coc.py chains/name.txt` makes a roles file; `setup_group.py` asks for it (Enter keeps the main list)
- Converter rules: short lines ending in `:` become separators, `@Name` becomes a role, `CO - @Name` becomes `CO | Name`,
  first role renames Admin, last renames Member. Squadron and Special sections are additive roles

### 0.5.1 (2026-12-29)
- **Before starting:** turn on **Message Content Intent** in the Developer Portal, then run `python setup_sheet.py`
- `/subdivision create|edit|delete|assign|remove|view|addrank|delrank`; players can be in any number
- `/update` covers main group, division and subdivision groups, and roles in every server
- `/readroles <message ID or link>` makes a `setup_group.py` roles file from the roles mentioned
- Sheet: removed the Ranks tab and Factions `Role ID`. Servers `Role ID` is the main server role of a division or
  subdivision. Verified roles moved to Bot Settings. Setup copies old data and asks before deleting
- Ranks in division, subdivision and faction servers are matched to Discord roles by name
- Added `/division edit`

### 0.5.2 (2026-12-29)
- `/group roles|setrank|promote|demote|removerole|requests|accept|decline` take an optional `unit` (a division or
  subdivision with a group ID). Blank means the main group. `ROBLOX_GROUP_API` must cover that group
- Every 2 minutes, new main group members get the Cadet rank, and verified ones get their Discord roles

### 0.5.3 (2026-12-30)
- Run `python setup_sheet.py` again (adds `Extra Divisions` and `Extra Factions`)
- `/server verifiedrole` also takes `unverified_role`, removed on verifying and given to unverified joiners
- With a main group linked, the verified role waits until the player is in that group
- Ranked above Management Intern in the main group: may be in several factions and divisions.
  Extras are kept if they are later demoted, until removed
- `/faction leave` and `/division remove` can name which one

### 0.5.4 (2026-12-30)
- Developer commands, saved to the separate dev sheet. Share it as Editor with the service account; tabs are made on start
- `/log change|list|view|edit|delete|release|channel`, `/bug report|list|update`, `/todo add|list|update`
- Only members with role `1587081366221095025` can use them (not changeable through `/permissions`)
- Files are re-posted to the dev log channel and the sheet keeps the message link, as Discord file links expire.
  The bot needs Send Messages, Embed Links and Attach Files there

### 0.5.5 (2026-12-30)
- Dev commands work for the developer role or any role above it
- `/log` posts and records go to the dev log channel, `/todo` to the todo channel, releases to the release channel,
  bugs to the dev log channel
- The role and channels are saved in the master sheet's Bot Settings (`dev_role`, `dev_*_channel`).
  `/log channel` changes a channel. The dev sheet's `Settings` tab is no longer used and can be deleted

### 0.5.6 (2027-01-01)
- `python check_permissions.py`: lists the role permission switches to change in any group (API keys can't set them)
- Policy: HICOM and High Command get member and moderation permissions. Main group: Management and up get them too, and
  Developer gets creation permissions. Trial HICOM gets none in division groups, but does in the main group as it
  ranks above Management. The top role is left alone

### 0.5.7 (2027-01-01)
- `check_permissions.py` now applies the policy after you type `yes`, using `group.role:write`. Each change is read back,
  it stops if anything unexpected changes, and lists what's left to switch by hand
