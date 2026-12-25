# The Sims 4 Housemates V1 Beta

Play The Sims 4 with someone else, on two computers: in one household, or as neighbours.

**[Download](../../releases/latest)**. The same files for Mac and Windows. Put them into your Mods folder on both computers, see [Install](#install).

> **This is a beta.** Copy your `saves` folder before you play with it the first time, and keep that copy.
>
> - It has been played on a Mac and a Windows PC in one home, for whole evenings.
> - Not tried yet by its makers: playing between two homes, and a game that isn't in English.
> - Found a bug? Open an [issue](../../issues) and say what you both did. `Housemates/housemates.log` often shows why. Read it before you
>   post any of it.

This is a free fan project. It is not made, endorsed or supported by Electronic Arts or Maxis.

**[How to play](HOW_TO_PLAY.md)**: a tutorial with all features, controls and messages.

## What it does
- **One game, two screens.** The host's computer runs the household and keeps the save. The other player sees the same
  game and gives their own Sim orders. Pop-ups go to the player whose Sim they are about.
- **Travel together or apart.** Pick the other player's Sim in the Travel window and you both go. Leave them out and you
  go alone, with the same clock and the same household money. You are joined up again when you meet on one lot.
- **Move out.** The second player can have a household, home and money of their own. During a visit they stay in
  their own household, with their own money.
- **Invite each other over.** The other player gets a message, and housemates nobody plays come on their own.
- **Talk in the game**. Click the other player's Sim, which isn't saved, or text them with the Messages app on the phone, which keeps
  your texts on your own computer and needs power in both homes.
- **Build mode and Create a Sim** for both players, one at a time.
- **Only there when you want it**. With Play Alone it is your game as always.
- **Play Alone, Host Online, Join Game** right on the main menu, in place of Play. Either computer can host.
- **Pick your game**. The host chooses the save and the household. With several games on the network, the joiner
  chooses from a list.
- **Swap Sims.** In one household, click the other Sim's portrait. With two households, the host picks the other one on the map
  and the joiner gets the one that is left.

## What you need
- The Sims 4 on two computers (Mac or Windows) with the same game version, packs and mods
- Both on the same home network, or on one made by an app such as Tailscale, Hamachi or Radmin VPN

## Install
Do this on both computers, with the game closed:

1. Get the zip from the [latest release](../../releases/latest) and unzip it.
2. Put `housemates.ts4script` and `Housemates_Phone.package` into `Documents/Electronic Arts/The Sims 4/Mods/Housemates`. Make that folder.
3. In the game, turn on **Enable Custom Content and Mods** and **Script Mods Allowed** under Game Options > Other, and restart it.
4. Load a household. The first time, Housemates asks there whether you want to host or join. After that the main menu has the buttons.

The host's game shows a pairing code, and the joiner's game asks for it. You pair only once.

**Update:** replace the two files. **Remove:** delete `Mods/Housemates`. If you have joined somebody, start the game once more before that, so
your own autosaves are back in their place. What Housemates keeps (pairing, texts, log, backups) is in the folder `Housemates` beside `Mods`.

## Good to know
- Only the host's computer saves, for both players. Either of you can press Save, and the game also saves both in the autosave slot
  every ten minutes and when the joiner leaves. After joining someone, restart the game before playing a save of your own.
- It can't run together with S4MP, or with another mod that changes the main menu.
- After a game update the buttons are made again, and are right at the second start. If they can't be made, the first lot you load asks instead.
- While you are apart, a Sim is only ever on one of the two lots. If one slips through, the player who spent time with
  them keeps them.
- Things other mods keep in their own files don't come back from the joining computer after time apart.
- If putting the two games back together fails or the host's game crashes during it, the joiner's game keeps its copy and
  sends it again by itself. Leave the joining game open and start the host's game again.
- Both computers need the same version of Housemates. They tell you if they don't match. Housemates does not look for
  updates by itself: get them here.
- If only one computer has some mod or pack, both players are told, and `Housemates/mods.txt` has the list. Things made with them can be
  missing on the other screen, or gone after time apart.
- Clubs, holidays and the calendar stay as they are in the host's game: what the joiner changes in them during time apart is not brought back.
- Time apart always goes into the save it began in. If the host opens another one, it waits until they open the right one.
- If the joining computer drops out for good while you are apart, their Sims return as they were in the last copy it sent,
  at most a few minutes before.
- If the host saves while the other player is building, the game says that their part of the save is a little older.

## Safety
The two computers prove to each other that they know a shared code, and every message is signed. A computer that looks for games
gets the household's name only if it knows the code. Without it, it only sees that there is a game. Only addresses on your own
network are accepted, or on that of such an app while it runs on this computer too. Computers elsewhere on the internet can't get in. (Some mobile sticks put you in one
network with their other customers. Those could knock, but not get in without the code.) Nothing received is ever run. If their mods differ, the two computers tell each other the file names and sizes of all their mods
and which packs they have. Everything sent is encrypted, with keys made from the code for each connection. Nobody outside has reviewed that
encryption. It uses port 7655 on your own network. Housemates talks to nothing but the other computer. Whoever has the code can read it, so give it only to the person you play with.

What it does not protect you from:
- **The person you play with.** Whoever has your pairing code can give orders in your game. Only give it to somebody you trust, and keep a copy of
  your saves.
- **Other mods** run in the same game and can do whatever they like.

## Building it yourself
You need a Mac with The Sims 4 and Apple's command line tools. No game files are included here.

```
python3 build.py              # compiles the mod with the game's own Python
python3 tools/package.py      # makes the zip in build/
```

## License
[MIT](LICENSE). This is a free fan project. It is not made, endorsed or supported by Electronic Arts or Maxis.
The Sims is a trademark of Electronic Arts Inc.
