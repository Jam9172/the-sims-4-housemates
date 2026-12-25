# How to play Housemates

All features, controls and messages, from your first game on.

New here? Read [Your first game](#your-first-game), then keep [What do I do when I want to…](#what-do-i-do-when-i-want-to) open.

## The idea in one minute

Two computers play one Sims 4 world together.

| | Host | Joiner |
|---|---|---|
| Clicks on the main menu | **Host Online** | **Join Game** |
| Runs the game | yes | shows the host's game while you are together |
| Keeps the save | yes | no. Only backups of time apart are kept here, in `Housemates/apart-backups`: up to eight, with both players' worlds |
| Can press Save | yes | yes, the host's computer then saves for both |
| Plays | their own Sim | their own Sim |

You can live in **one household** as housemates, or in **two households** as neighbours. You can be on the same lot or on different ones.
The clock is always shared. Two people can play in one game at a time.

## Before you start

1. The Sims 4 on two computers, Mac or Windows, with the **same game version**. The same packs and mods are strongly advised.
2. Both on the **same home network**, or see [Different homes](#play-from-different-homes).
3. The same Housemates on both: `housemates.ts4script` and `Housemates_Phone.package` in `Documents/Electronic Arts/The Sims 4/Mods/Housemates`.
   Not deeper, because the game only looks one folder deep for script mods.
4. In the game: Game Options > Other > turn on **Enable Custom Content and Mods** and **Script Mods Allowed**, then restart the game.
5. At least one household on both. Without one, the main menu doesn't show the buttons.
6. **Copy your `saves` folder** somewhere safe before the first time.

If you are asked whether The Sims 4 may accept connections, allow it on private networks.

It can't run together with S4MP, or with another mod that changes the main menu.

## Your first game

1. Start the game on both computers. **The very first time**, load any household: Housemates then asks whether you want to host, join or play
   alone, so pick there and go on below. From the next start on, there are three buttons where Play used to be:
   - **Play Alone**: just you, like always
   - **Host Online**: open a save for two
   - **Join Game**: play in the other computer's game
2. **Host:** click Host Online, pick the save, then your household on the map, and load it. You read
   *"Waiting for the other player to click Join Game."* The first time, this note also shows a **pairing code**.
3. **Joiner:** click Join Game. Your own last household opens first. That is normal: it is only there until the host's world arrives.
   The first time, a box asks for the pairing code. If there is more than one game on the network, pick one from the list.
4. After a short loading screen the joiner sees the host's lot, and both read *"Connected to the other player."*
5. Give your Sim an order each. Done: you are playing together.
6. Before you stop, one of you presses **Save**. Wait for *"Saved for both of you. You can both close the game now."*

## Updates and removing
**Update:** close the game and replace the two files in `Mods/Housemates`, on both computers. Your pairing, texts and saves stay.

**Remove:** if you have joined somebody, start the game once more first, so your own autosaves are back in their place. Then close it and delete
`Mods/Housemates`. The folder `Housemates` beside `Mods` holds the pairing, your texts, the log and backups. Delete it too if you don't need them.

## What do I do when I want to…

### Play a different Sim
- **One household:** click that Sim's portrait. If the other player was on that Sim, you swap.
- **Two households**: save, both go to the main menu, and the host clicks Host Online and picks the other household on the map. The
  joiner gets the one that is left. You can't swap households in the middle of a game.

### Travel
Open the Travel window as usual. Who you pick decides what happens:

| You pick | Result |
|---|---|
| your Sim **and** the other player's Sim | you both go |
| your Sim, not theirs | you go alone, they stay and play on |

While you are apart, the clock and the speed stay the same for both. In one household you also share the money. To meet up again, travel to the
lot the other player is on. The two games are then put together, and you read *"You are playing together again."*

### Live in separate households
1. Move the Sim out the way the game always does it, for example with Manage Households.
2. That player then has a household, a home and money of their own. If there is no home yet, the game asks for a lot on the map.
3. **Visit** by travelling to the lot the other player is on. A visitor stays in their own household and pays with their own money, but can still
   be given orders like at home.

### Invite the other player
Call and choose **Invite Over to Current Lot**.
- The Sim the other player is on is only *asked*. They read *"… invites … over"* and come by travelling to you.
- Their housemates whom nobody plays come by themselves in a moment.
- The game itself turns down every invitation between 11:30 PM and 6:30 AM.

### Talk to the other player
You can write to each other without leaving the game.
- **Together on a lot:** click the other player's Sim and pick **Message …**
- **From anywhere:** open your phone and tap the **Messages** app, or click the other player's Sim in your relationships and pick
  **Message …**
- They get a notice with your Sim's face. **Reply** opens the box to type in for them.
- **The Messages app keeps what you text.** *Read Messages* shows who wrote what and when, *Delete All Messages* empties it. The texts are only
  on your own computer (`Housemates/texts.json`), for each Sim you play, up to 500. The other player has their own.
- **What you say face to face is never saved**: not in the save, not in a log. It passes through a file on its way to the other game, which is
  emptied as soon as it is read. A notice you have closed can't be read again.
- The phone needs power. If the power is shut off at home for either of you, for example over unpaid bills, *Message …* is grey and says
  whose it is. You can still read. Face to face always works.
- Up to 500 letters at a time. Both of you need the same version of Housemates.

### Build, buy, or use Create a Sim
- **Host:** just open it. If you change a Sim of the other player's household in Create a Sim, there is one more loading screen afterwards, back to
  your own household.
- **Joiner:** open it too. There is a short loading screen first, because you get a copy of the house to work on. The host's game waits. When you
  close it, the host gets your changes.
- **One at a time.** If the other player is already building, it is your turn when they are done.
- The waiting host can press play, and once more when the game asks, to go on without the joiner's changes. Those are then lost, so ask first.
- **Close build mode before anyone saves.** What is still open is not in the save.

### Pause or change the speed
Either player can, at any time, and it counts for **both**. The same goes for loading screens and build mode on the same lot: the other one waits.

On different lots, the map, build mode and Create a Sim stop the clock for both of you too. A note says so. If the other player is in Create a Sim and you don't want to wait, press play.

When everybody on a lot is asleep or out, the game secretly goes several times faster than speed 3. While you are apart that only happens once
**both** lots are ready for it. Until then you both stay at speed 3.

### Save
Either player presses **Save**. You are safe to close the game when you read *"Saved for both of you."* The game also makes an
autosave for both every ten minutes and soon after the joiner leaves. It is the entry called Autosave in Load Game.

### Stop playing
1. Close build mode and Create a Sim.
2. One of you presses Save. Wait for *"Saved for both of you."*
3. Close the game, in any order. If the joiner's game still keeps something for another save, Save and Exit says so first. Save once more to
   close it anyway.

**Joiner:** after joining, your game can't save anything until you restart it. Do that before you play or host a world of your own.

### Play from different homes
This is built in, but its makers haven't tried it between two real homes.

1. Both of you install the same app that puts your computers on one private network: Tailscale, Hamachi or Radmin VPN. Follow its own guide.
2. Leave it running on both. The host clicks Host Online. Besides the usual pairing code there is now one for that app. `housemates.help` in the
   cheat box shows both at any time while you host.
3. The joiner types that second one. If no box asks for it, type `housemates.pair` in the cheat box.
4. Play as always. Worlds take a little longer to arrive than at home.

You never need to open anything on your router, and Housemates doesn't accept connections from the open internet.

### Let the other computer host
Once you have been connected, either computer can host, with the same pairing. But the save stays on the computer that hosted it.

### Play with a third person
They install Housemates too and type the same pairing code. Then any of you can host. Two can play in one game at a time.

## Special controls

Housemates adds no keys. To read a short how-to in the game, press `Ctrl + Shift + C` (Mac: `Command + Shift + C`), type `housemates.help`
and press Enter. New hosts and joiners see it once by themselves. These are the things that work differently from the normal game:

| Control | What it does with two players |
|---|---|
| Play Alone / Host Online / Join Game | on the main menu, in place of Play |
| Pause and speed buttons | change the speed for both |
| The other Sim's portrait | swaps Sims, in one household |
| Travel window | the other player's Sim picked: both go. Not picked: you go alone |
| Invite Over to Current Lot | asks the other player, brings their housemates |
| Message …, on the other player's Sim | says something to the other player. It isn't saved |
| Messages, on the phone | texts the other player from anywhere, and keeps the texts |
| Save | saves for both, on the host's computer |
| Play, twice, while the joiner builds | the host goes on without what the joiner is building |
| Join Game again, from the main menu | shows the list of games again if there is more than one, with "Stay in …" for the one you are in |
| Cheats | only the host can turn them on. A few, such as `kaching`, work for both without that, as they do in the plain game |
| `housemates.pair`, in the cheat box | asks for a pairing code, for another host or another network |
| `housemates.host`, `.join`, `.alone`, in the cheat box | the same as the three buttons, without going to the main menu |

The game's own keys work as always, for example `0` pause, `1` `2` `3` speed, `Space` next Sim, `F1` live mode, `F2` build mode, `Home` and `End`
walls, `Page Up` and `Page Down` floors.

## What the messages mean

| Message | What to do |
|---|---|
| Waiting for the other player to click Join Game. | The other player clicks Join Game. |
| Connected. You are the second player now, so the game is saved on the other computer… | Nothing. Restart the game before you play a save of your own. |
| The two computers don't have the same mods and packs. | You can play. Things made with them may be missing on one screen, or gone after time apart. The list is in `Housemates/mods.txt`. |
| The other player is building. The game waits here until they are done. | Wait. If they take too long, press play, and once more when the game asks. Their changes are then left out. |
| The other player is still building or in Create a Sim, and that is not in the save. | Save again when they are done. |
| Saved, but what the other player did last is not in it yet. | Leave both games open and save again in a moment. |
| Saved for both of you. But leave your own game open… | The host may close. The joiner's game still keeps something for another save, until the host opens that one. |
| The game could NOT be saved. | Leave both games open. Free up disk space, then save again. |
| The connection to the other player is gone. It comes back by itself if it can. | Wait a moment. You can press play and go on. Breaks of a few seconds are bridged without a word, and nothing is lost. |
| The connection between your computers is slow right now… | Move closer to the router, use a cable, or pause downloads. |
| Not at home, because the other player's game has them… | Those Sims are with the other player. They are back when you meet up. |
| You are on your own lot now, and both games keep the same time. | Nothing. Travel to the other player's lot to meet up. |
| The last time you two played, the game closed without saving… | Do this **before the other player joins**: to go on from the autosave it names, go back to the main menu and open that one. It is kept until you save, whatever autosaves the game makes. |

## When something goes wrong

| Problem | Try this |
|---|---|
| No buttons on the main menu | Is this the first start with Housemates? They come with the second. Is there a household yet? Without one they are left out. Are script mods allowed, and are the files right in `Mods/Housemates`? If a game update has changed the menu too much, the first lot you load asks instead. |
| Nothing of Housemates at all | Is there a folder `Housemates` beside `Mods`? If not, the game has not loaded it: check Game Options > Other after each game update, because the game then turns mods off. |
| The joiner finds no game | Is the host on a lot, not on the main menu? Same network? Allow The Sims 4 on **private** networks in the firewall of the host. |
| "Not paired" | Type the host's pairing code. The host finds it with `housemates.help`. If the box is gone, type `housemates.pair`. |
| You played with another host in between | Type `housemates.pair` and the code of the one you want now. |
| "Another version of Housemates" | Install the same one on both. |
| Things happen late | Type `housemates.help` in the cheat box: it shows the delay between your computers. 20 to 70 ms is as good as it gets, because each game only listens once in each of its turns, about 30 times a second. |
| The versions don't match | Install the same Housemates on both. |
| Time doesn't move | Did one of you pause? Is one of you building or in a loading screen? |
| A loading screen doesn't end | They take 8 to 20 seconds. After two minutes, end that game and open it again. The other player leaves theirs open. Nothing is lost by that. |
| The host's game crashed while you were apart | The joiner leaves their game **open**. The host opens the same save with Host Online. The joiner's time comes back by itself. |
| Something else | Look in `Housemates/housemates.log`. |

### Asking for help
Open an [issue](../../issues) and say what you both did and what you saw. `Housemates/housemates.log` often shows why. Names of Sims and the pairing code are left
out of it as far as they can be found, but read what you post.

The Housemates folder is in `Documents/Electronic Arts/The Sims 4/Housemates`.

## Other mods

Both computers should have the same ones. Where it says "in the world", things travel along when you play apart and meet up again.

| Mod | With Housemates |
|---|---|
| Mods that change what Sims do, or add items, moods and skills | What they do to Sims and lots is in the world. |
| Mods with settings of their own | The settings are kept on each computer, so set them the same. |
| Mods that keep files of their own for each save | Those files stay on the computer where it happened, so the mod may not know on the host's side what the joiner did while you were apart. |
| Cheat and control mods | Most cheats work only if the host has turned them on. |
| S4MP | Can't run together with Housemates. |
| Mods that change the main menu | Only one of them can. The buttons of Housemates may be gone. |
| New loading screens, clothes, hair, furniture | Fine. If only one of you has them, the other sees something else or nothing in their place. |

## Good to know

- After a loading screen, also the one when you meet up again, a conversation goes on, but what you had queued up to say is gone. The game never
  saves that, also not when you play alone. Queue it again.
- A shower, a bath or the toilet needs privacy, so the game sends everybody in view away. Somebody who can't leave, for example in the middle of
  a fight, no longer cuts it short while you two play together. Everybody else still has to go.
- While you are apart, a Sim is only ever on one of the two lots. If one shows up twice, the player who spent time with them keeps them.
- If you both change the same lot while apart, not both versions can stay. You are told when building is overruled.
- What other mods keep in files of their own does not come back from the joiner after time apart.
- During a fire or a burglary the game can't save, so meeting up and building wait until it is over.
