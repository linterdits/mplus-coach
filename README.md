# M+ Coach

**English** · [Русский](README.ru.md)

M+ Coach reviews your Mythic+ keys in World of Warcraft from the combat log while the key is still running. After every pull it shows a breakdown for the whole group: points for good plays and mistakes, why people died, who pressed what, gear checks and a live key parse.

The project is free and open source. Donations are not accepted.

<p>
<img src="docs/screenshot-pull.png" width="260" alt="Pull breakdown">
<img src="docs/screenshot-death.png" width="260" alt="Death breakdown">
<img src="docs/screenshot-map.png" width="260" alt="Route map">
</p>

The screenshots use a test log with made-up players.

## Installation

The easiest way is the ready-made program:

1. Open the [Releases](https://github.com/linterdits/mplus-coach/releases/latest) page and download `MPlusCoach-windows.zip`.
2. Unzip it into any folder and run `MPlusCoach.exe`.
3. Windows may show "Windows protected your PC" because the program has no paid code signature. Click "More info" → "Run anyway". The source code is open and you can review it right here.

To run from source instead:

1. Install Python 3.9 or newer from [python.org](https://www.python.org/downloads/). On the first installer screen, tick "Add Python to PATH".
2. Download this repository: green **Code** button → **Download ZIP**, then unzip it into any folder.
3. Double-click `mplus_coach.py` to start it.

Either way, open **Esc → Options → Game tab → System → Network** (or type “advanced” in the options search) in the game and turn on **Advanced Combat Logging**. Without it the program can't see health, positions or gear.

## First launch

1. Run `MPlusCoach.exe` or `mplus_coach.py`. A small M+ Coach window opens, pinned on top of other windows. If Microsoft Edge isn't found, the page opens in your regular browser.
2. The program looks for the `World of Warcraft\_retail_\Logs` folder by itself. If the window says "Log not found", open the `⋯` menu → "Logs folder" and pick that folder.
3. On first launch the program puts the M+ Coach addon into the game's `Interface\AddOns` folder. Log in, click "AddOns" on the character select screen and make sure **M+ Coach** is enabled.
4. Switch the game to **Windowed (Fullscreen)** mode so the program window stays visible on top.

## Using it during a key

1. Start the program before the key.
2. Enter the dungeon. The addon turns on combat logging by itself, so you don't need to type `/combatlog`.
3. Play as usual. While you're in combat the window only shows "In combat" and a timer.
4. When a pull ends, its breakdown appears and the live key parse updates.

If you restart the program in the middle of a key, it rebuilds every pull since the key started.

## What the window shows

From top to bottom:

- **Status line**: dungeon, key level, time, and whether you're in combat.
- **Group tiles**: class icon and pull points for each player. Click a tile to see that player's breakdown.
- **Pull header**: number, duration, pull name (boss name or the most common mob) and points for the pull.
- **Three numbers**: damage or healing per second (active mitigation uptime for tanks), interrupts out of all interruptible casts, lowest health in the pull.
- **Deaths and wipes**: time, player and likely cause of each death. Click a death to expand it:
  - who could have prevented it;
  - the last hits in the 6 seconds before: who hit, with what, and for how much;
  - what the group pressed in the 15 seconds before the death: defensives, crowd control and interrupts for each player.
- **Points lost and earned**: the scoring lines for the pull.
- **Tip for the next pull**: based on the most expensive mistake.
- **Live key parse**: a score out of 100 across all pulls of the key.
- **Route map**: the dungeon map with pull numbers where the group fought. Click a number to open that pull. The open pull is highlighted.
- **Warcraft Logs parse**: each player's percentile. During the key it's a forecast marked with `≈`; after the key it's the real value from the report.
- **Key summary**: a button at the bottom of the window; it also opens by itself when the key ends, and the window gets wider. It shows the result and time, the live key parse, the group, four scores (survival, rotation and output, utility, mechanics), the route map with the selected pull's feed, a table of all pulls with each pull's share of enemy forces, an interrupts-by-cast table (who kicked, how many went through, who had a kick ready), what to fix in the next key and the gear check. Click a player to see the summary for them. The “Compare with the previous key” button compares the player with their previous key in the same dungeon, at the same level when there is one: live parse, the four scores, which mistakes repeat, which are fixed and which are new.
- **Selected pull in the summary**: the pull's events in order (identical ones collapse into one line marked “×N”) and a “What the total is made of” block whose items add up to the pull total.
- **When a pull counts as over**: as soon as the last mob that was in combat dies, the breakdown appears 1.5 seconds later. If mobs don't die (they reset or the group runs away), the pull closes after 5 seconds without damage.
- **Chain pulls**: if the tank drags packs without a pause, it's one pull, and the program splits the packs inside it. On the map they're separate points 4.1, 4.2 and so on; in the summary each pack shows when it started and how much of the needed mobs it gave. Trash dragged into a boss stays its own pull.
- **Detailed pull feed**: every event for the player with timestamps. Underlined lines expand on click. For enemy abilities you get the description, what should have happened and what the player had for it. For your own abilities: how it works, the related talent you took, how often you pressed it in the key and for how many deaths it was ready, and what the other talent in the same node does. Descriptions load from Wowhead in the interface language, talent trees from Raidbots.

Trinkets in bags are visible for every group member who also runs M+ Coach. Out of combat, the addons share equipped and bag trinkets with each other. The game writes this data to disk on `/reload` or logout, so other players' bags show up in the program after your first `/reload`. For players without M+ Coach, only equipped gear from the combat log is visible.

Gear swaps are visible for the whole group, even without the addon. The game writes every player's gear to the log at the start of the key and before each boss. The program compares these records and shows what changed since the previous key. The game doesn't allow gear changes inside a key, so a mid-key swap means someone left the dungeon.

### Gear checks

Besides missing enchants and empty sockets, the program compares gear with what top players of the same spec use. The data comes from [Archon](https://www.archon.gg) (keys +7 and higher over the last 14 days) and lives in `data/archon.json`. Enchant and gem IDs are matched using the WoWAnalyzer tables.

- **Low-quality enchant**: rank 1 is applied when rank 2 exists.
- **Rare enchant**: the slot has an enchant used by fewer than 10% of top players of the spec, while the most popular one is used by 30% or more.
- **No epic gem** (Eversong Diamond) even though there are sockets.
- **Low-quality or rare gem.**
- **A socket can be added**: the helm, belt or bracers have no socket, and 10% or more of top players of the spec wear that item. A Miasmic Jewelbinder adds the socket; Vaultkeeper Elysa next to the Great Vault sells it for 6 Thalassian Token of Merit. The program doesn't suggest spending a token on items top players don't wear.

In the combat log items only have a number (item ID). It's the same number as in the item's Wowhead address: `wowhead.com/item=244576`. The program loads names from Wowhead in the interface language and remembers them. Without internet you'll see the number instead.

To refresh the Archon data, export it again into `tools/archon_raw.txt` and run `python tools/build_archon.py path/to/WoWAnalyzer tools/archon_raw.txt .`.

The `‹` and `›` buttons flip through pulls. When a new pull starts, the window jumps to it.

## Scoring

| Event | Points |
|---|---|
| Interrupted cast | +2 (up to +8 per pull) |
| A cast went through while your interrupt was ready | −2 (up to −6 per pull) |
| Hit by an avoidable ability | −2 (up to −6 per pull) |
| Death | −10, or −12 with a defensive ready |
| Ready cooldowns not used in a long pull | −1 each, up to −3 |
| Tank active mitigation | from +4 to −5 by uptime |
| Downtime with no casts | +3 with no downtime, −3 or −6 for long gaps |
| Dispel | +1 each, up to +4 |
| Resource overcap | −1 or −2 |
| Combat potion during Bloodlust (DPS) | +1, no potion −2 |
| Death while a healing potion or Healthstone was available | −2 |
| A teammate died while your group defensive was ready (Rallying Cry, Anti-Magic Zone, Darkness, Power Word: Barrier, Spirit Link Totem, Aura Mastery, Zephyr) | −2 |

Healers get their own rules in place of the regular downtime check:

| Event | Points |
|---|---|
| Downtime with no casts | +2 with no downtime, −2 or −4 for long gaps |
| Overhealing 60% or more | −1, from 70% −2 |
| Mana dropped below 5% | −2 |
| A group member died while the healer's external was ready (Life Cocoon, Pain Suppression, Guardian Spirit, Ironbark, Blessing of Sacrifice, Time Dilation) | −3 |
| Mistweaver: Renewing Mist cast almost every time it came back | +1, under 60% of possible casts −2 |

The live key parse is the sum of points converted to a 0–100 scale. The program calculates it itself, and it's separate from the Warcraft Logs percentile.

## Warcraft Logs

The program shows the real Warcraft Logs parse for every group member and links to the report on Warcraft Logs and WoWAnalyzer.

One-time setup:

1. Go to warcraftlogs.com, open the API clients page and click "Create Client". Any name works; use `http://localhost` as the redirect URL.
2. Copy the Client ID and Client Secret.
3. In the program, open the `⋯` menu, paste both values, pick your region and click "Save key".

How it works:

- Upload your keys to Warcraft Logs with their uploader, ideally with live logging. Reports must be public or unlisted; the API doesn't return private reports.
- After the key ends, the program looks for your character's latest report once a minute for up to 20 minutes and pulls the percentiles for the whole group. The number uses the same colour as on the site.
- During the key the program shows a Warcraft Logs forecast marked with `≈`. At the start of the key it asks Warcraft Logs for the rankings of this dungeon, at this key level, for every spec in the group, and learns how much damage or healing per second the 99th, 95th, 90th, 75th, 50th, 25th and 10th percentiles need. Each player's current damage or healing is then compared with those thresholds. Thresholds are cached for a day.
- If Warcraft Logs doesn't respond, the forecast is based on your previous keys: after every key the program remembers which damage or healing gave which percentile. This forecast appears from the third key, and the line under the number says where it comes from.

Logs are uploaded by the official Warcraft Logs Uploader. The M+ Coach addon already turns on combat logging in dungeons, and the Uploader reads the same `WoWCombatLog.txt` file. One person in the group uploading is enough.

M+ Coach starts the Uploader along with itself if it's installed and not already open. One-time setup:

1. Download and install Warcraft Logs Uploader from warcraftlogs.com.
2. Open it, sign in to your Warcraft Logs account and turn on Live Logging for your `Logs` folder. Set report visibility to public or unlisted.

From then on the Uploader opens together with M+ Coach. If it's installed in a non-standard folder, point to `Warcraft Logs Uploader.exe` via the `⋯` menu → "Choose Uploader". The same menu lets you turn the autostart off. M+ Coach only starts the Uploader and doesn't upload anything itself.

Without an API key the program still works, but there's no Warcraft Logs parse.

The API key is stored in plain text in the settings file on your computer. Don't share that file.

## Updates

On start the program checks GitHub for a newer version. If there is one, a "Version … is out" line with a "Download" button appears at the top of the window. The program doesn't download or install anything by itself: download the new archive and unzip it over the old folder. Settings and the API key are stored separately and are kept.

## The `⋯` menu

- **Logs folder**: pick the `Logs` folder if the program didn't find it.
- **Analyse a whole file**: open an old combat log and review past keys.
- **Language**: українська, English, Deutsch, Italiano, Français, 简体中文, русский.
- **Background colour, button colour, font**: window appearance. **Reset appearance** restores the defaults.
- **Warcraft Logs: Client ID, Client Secret, region**: the API key for Warcraft Logs.
- **Start Warcraft Logs Uploader, Choose Uploader**: Uploader autostart and its path.

All settings are saved in `.mplus_coach.json` in your user folder.

## Route map

Dungeon maps, mob positions and enemy forces come from the [Mythic Dungeon Tools](https://github.com/Nnoggie/MythicDungeonTools) addon. You don't need MDT installed: the data is already in the `data/mdt` folder.

The program recognises mobs by their ID in the combat log and places each pull on the map at the nearest matching group of mobs. Under the map you can see how much enemy forces each pull gave. Abilities that MDT marks as interruptible also count towards interrupts.

To refresh the data after a patch, download the latest MDT and run:

```
python tools/build_mdt.py path/to/MythicDungeonTools .
```

## Dangerous dungeon abilities

For all eight Midnight Season 2 dungeons the program includes abilities from the Wowhead dungeon guides: what to interrupt, dispel, purge, dodge and stop with crowd control. That's 125 abilities across Altar of Fangs, Den of Nalorakk, Murder Row, The Blinding Vale, Voidscar Arena, Ruby Life Pools, Temple of Sethraliss and Kings' Rest.

The program uses them like this:

- casts from the interrupt list count from the very first pull;
- getting hit by an avoidable ability costs points and shows up in the feed;
- if a dying player had a debuff from the dispel list, that becomes the cause of death;
- if an ability that should be stopped with crowd control goes off, the whole group sees it in their feed;
- a death breakdown shows whether a healing potion or Healthstone was available and whether anyone in the group had a group defensive ready.

The same ability is often logged under several IDs: the cast, the damage, periodic damage, the debuff and the Mythic+ version. So the program learns on its own: if an enemy casts an ability from the list and damage or a debuff with the same name arrives under another ID, that ID is saved as an alias. Names are compared within one log, so the game client language doesn't matter.

The program also remembers heavy hits on players that aren't in the list. To see learned aliases and those hits, run:

```
python mplus_coach.py --report
```

The list is extended based on this report. It needs updating every season and after major dungeon changes.

## Safe mode

These rules are built into the code and can't be turned off in the settings:

- during combat the window only shows the status, a timer and how many of the mobs needed for the key are already dead (percent of 100, from MDT data) and how much the current pull has added; the breakdown and live parse update after the pull;
- the program doesn't read game client memory, doesn't modify game files and doesn't press anything for you;
- no sounds or prompts during combat;
- the addon reads bags only out of combat.

The risk from Blizzard can't be ruled out completely: the game's rules can change with any patch. Use the program at your own risk.

## Troubleshooting

- **"Log not found"**: pick the `Logs` folder in the `⋯` menu and check that Advanced Combat Logging is on in the game.
- **The breakdown appears with a delay**: the game writes the log to disk in chunks, usually within a few seconds.
- **No items from bags**: enable the M+ Coach addon and type `/reload`. The game saves addon data only on `/reload` or logout.
- **The addon is marked out of date**: after a major patch, enable "Load out of date AddOns" or update the program.
- **No class icons**: icons load from the internet. Without access to Wowhead and Blizzard servers you'll see letter tiles instead.

## Checking without the game

```
python mplus_coach.py --check path/to/WoWCombatLog.txt
```

This parses the file and prints a per-pull summary to the console.

## Releasing a new version

For the project maintainer. Change `VERSION` at the top of `mplus_coach.py`, commit, and push a tag:

```
git tag v0.27
git push origin v0.27
```

Instead of a tag you can push to the `release` branch (`git push origin main:release`): the tag `v` + the number from `VERSION` is created automatically.

GitHub builds `MPlusCoach.exe` and publishes `MPlusCoach-windows.zip` on the Releases page. After that every player sees the new-version line.

## Data sources

- Spell IDs, base cooldowns and the list of enchantable slots come from the open source [WoWAnalyzer](https://github.com/WoWAnalyzer/WoWAnalyzer) code (AGPL-3.0).
- Dangerous dungeon abilities were collected from the [Wowhead](https://www.wowhead.com/guide/midnight/mythic-plus-season-overview) dungeon guides for Midnight Season 2.
- Dungeon maps and mob data come from [Mythic Dungeon Tools](https://github.com/Nnoggie/MythicDungeonTools) by Nnoggie (GPL-2.0). They're kept separately in `data/mdt` together with the MDT license.
- Percentile thresholds and parses are fetched from the [Warcraft Logs](https://www.warcraftlogs.com) API while the program runs and aren't stored in the project.
- Popular items, enchants and gems per spec come from [Archon](https://www.archon.gg). Item names load from Wowhead while the program runs.
- The El Messiri font is bundled in `data/fonts` (SIL Open Font License 1.1, text in `data/fonts/OFL.txt`), so it works offline.
- Class icons load from Wowhead and Blizzard servers when shown and aren't stored in the project.
- World of Warcraft and related names belong to Blizzard Entertainment. This project isn't affiliated with Blizzard.

## License

GNU Affero General Public License v3.0, full text in `LICENSE`.

Data in `data/mdt` is distributed under GPL-2.0, text in `data/mdt/LICENSE`.
