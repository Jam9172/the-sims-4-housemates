"""Play Alone, Host Online or Join Game: what the player clicked on the main menu (see menu.py).

The menu repeats the choice every two seconds, so it arrives as soon as a lot is there. We take the side that was chosen and tell
line.py, which finds the other computer. What the player should know comes back from there. If the menu has no buttons, as when the
game starts for the first time with Housemates, the first lot asks instead. housemates.host, .join, .alone and .pair always work.
"""
import collections
import sys
import time

from housemates import line
from housemates.chat import NEVER_MIND, PAIR, SEND
from housemates.line import CONNECTED, LOOKING
from housemates.menu import COMMAND
from housemates.mirror import ALONE, HOST, JOIN

RESTART = 'You joined someone else\'s game, so nothing can be saved until you restart the game. Do that before you play or ' \
          'host your own household.'
FIRST_ANSWER = 7655000      # the game's own answers to a window are small numbers


WELCOME = 'Do you want to play together? One of you hosts, and the other joins.'
NEXT_TIME = ' From the next start of the game on, the main menu has these buttons too.'
TYPE_IT = 'Type the pairing code that the host sees in their game. If they don\'t see it, they type housemates.help in the cheat box.'
SECONDS_OF_LOOKING, SECONDS_TO_MEET, SECONDS_OF_MEETING = 8.0, 60.0, 120.0


class Choice(object):
    def __init__(self, folder, mirror, log):
        self.folder, self.mirror, self.log = folder, mirror, log
        self.role, self.count = ALONE, 0
        self.warned = False         # told to restart the game first
        self.said = collections.deque(maxlen=200)       # from the threads of the connection. Only the game's own may look at the game
        self.connection = line.Connection(folder, self.said.append)
        self.heard, self.next_look = None, 0.0
        self.offer = None           # what to ask on the first lot, if the main menu had no buttons
        self.asking = None          # the window with the list of games, while it is open
        self.asked_on = None        # ... and on which lot. It closes with that
        self.at_menu, self.clicks = False, 0        # the player was at the main menu since, so a click there is a new one
        self.declined = None        # the button the menu goes on repeating, although the player then took Play alone in the list
        self.step = None            # (which, since when) a passing step is going on that our player has not heard of
        mirror.choice = self

    def install(self):
        import sims4.commands

        @sims4.commands.Command(COMMAND, command_type=sims4.commands.CommandType.Live)
        def play(role=None, *_more, _connection=None):
            try:
                self.chosen(role)
            except Exception:
                self.mirror.trouble()
                self.did_not_work(role)

        def by_hand(name, do):
            @sims4.commands.Command('housemates.' + name, command_type=sims4.commands.CommandType.Live)
            def run(*_more, _connection=None):
                try:
                    do()
                except Exception:
                    self.mirror.trouble()
        by_hand('host', lambda: self.pressed(HOST))
        by_hand('join', lambda: self.pressed(JOIN))
        by_hand('alone', lambda: self.pressed(ALONE))
        by_hand('pair', self.pair)

    def pressed(self, role):
        """Chosen on a lot. The menu may go on repeating what was clicked there before, which doesn't count any more."""
        before = self.role
        self.declined, self.at_menu = None, False
        self.chosen(role)
        if before not in (ALONE, role) and self.role == role:
            self.declined = before

    def did_not_work(self, role):
        """The other player would wait forever, and ours would not know why."""
        self.role, self.mirror.role = role, ALONE       # the menu repeats itself, but not for the role we have
        self.count += 1
        self.connection.choose(ALONE, self.count)
        self.mirror.tell('Housemates could not start. That can happen after a game update, until there is a newer Housemates. You '
                         'can play alone as usual. What went wrong is in Housemates/housemates.log.')

    def our_name(self):
        """What our game is called in the other player's list: the household's name."""
        try:
            import services
            return str(services.active_household().name)[:60]
        except Exception:
            return ''

    @staticmethod
    def window(client, text, labels):
        """The game's own kind of window, which gives us the answer itself. It also works while nothing of the game is hooked."""
        from sims4.localization import LocalizationHelperTuning
        from ui.ui_dialog import UiDialog, UiDialogResponse
        raw = LocalizationHelperTuning.get_raw_text
        words = lambda text: lambda *_args, **_kwargs: raw(str(text))
        dialog = UiDialog.TunableFactory().default(client.active_sim_info, text=words(text), title=words('Housemates'))
        dialog.set_responses([UiDialogResponse(
            dialog_response_id=FIRST_ANSWER + i, sort_order=i, text=words(label),
            ui_request=UiDialogResponse.UiDialogUiRequest.NO_REQUEST) for i, label in enumerate(labels)])
        return dialog

    def ask(self, status):
        """The helper found more than one game: a window with a button for each."""
        client = self.mirror._client()
        if client is None or client.active_sim_info is None:
            return False
        mirror, visit = self.mirror, self.mirror.visits
        number, count, choices = status.get('ask'), self.count, []
        for game in status['games'][:8]:
            if not game.get('paired'):
                label = 'A game that is not paired yet (type its code)'
            else:
                label = game.get('name') or 'A game without a name'
                if game.get('current'):
                    label = 'Stay in %s' % (game.get('name') or 'the game you are in')
                elif game.get('taken'):
                    label += ' (someone is playing there)'
            choices.append((label, game.get('address')))
        choices += [('Search again', 'again'), ('Play alone', None)]
        stay = next((game.get('address') for game in status['games'][:8] if game.get('current')), None)
        dialog = self.window(client, status.get('say'), [label for label, _pick in choices])

        def answered(dialog):
            try:
                if self.asking is not dialog:       # there is a newer list
                    return
                self.asking = None
                if mirror.zone_id is None or mirror.visits != visit:        # the lot closed, and the window with it
                    self.heard = None
                    return
                if self.role != JOIN or self.count != count:
                    return
                at = (dialog.response or 0) - FIRST_ANSWER
                pick = choices[at][1] if 0 <= at < len(choices) else stay       # closed: all stays as it is
                self.log('picked number %d of %d games' % (at + 1, len(choices) - 2))
                self.say_pick(number, pick)
            except Exception:
                self.mirror.trouble()
        self.close_list()
        self.asking, self.asked_on = dialog, visit
        dialog.add_listener(answered)
        dialog.show_dialog()
        return True

    def say_pick(self, number, pick):
        """What they picked in the list."""
        if pick is not None:
            self.connection.pick = number, pick
            return
        self.chosen(ALONE)
        self.declined = JOIN
        if self.role == ALONE:
            self.mirror.tell('You play alone now. To join a game, go to the main menu and click Join Game.')

    # --- pairing ---
    def pair(self):
        """Asked for by hand. The box is only heard once we have a role."""
        if self.role == ALONE:
            self.pressed(JOIN)
        if self.role != ALONE:
            self.ask_code()

    def ask_code(self, why=''):
        """A box for the pairing code. False if no window can be shown yet."""
        chat = self.mirror.chat
        if not chat.somewhere():
            return False
        chat.close_all(PAIR)
        chat.window(PAIR, 'Pair with the host', '%s%s' % (why and why + ' ', TYPE_IT), (SEND, 'Pair'), (NEVER_MIND, 'Not now'), typing=True)
        return True

    def typed(self, text):
        """The code itself must not get into the log."""
        if not text.strip():
            return
        try:
            right = line.pair(self.connection.folder, text)
        except OSError as e:
            self.log('could not note the pairing: %s' % e)
            self.mirror.tell('The pairing could not be written to the Housemates folder. Is the disk full?')
            return
        if not right:
            self.ask_code('That code has a typing mistake in it.')
            return
        self.log('paired with a host')
        if self.role == JOIN:           # look again, now with the new code
            self.count += 1
            self.connection.choose(JOIN, self.count)
        else:
            self.mirror.tell('Paired. Now click Join Game on the main menu, or type housemates.join.')

    # --- the first lot, when the main menu had no buttons ---
    def welcome(self):
        """Not one of the windows of chat.py: those are only heard once we have a role."""
        if not self.mirror.chat.somewhere():
            return
        more, self.offer = self.offer, None
        roles, visit = (HOST, JOIN, ALONE), self.mirror.visits

        def answered(dialog):
            try:
                at = (dialog.response or 0) - FIRST_ANSWER
                if 0 <= at < 2 and self.role == ALONE and self.mirror.visits == visit:
                    self.pressed(roles[at])
            except Exception:
                self.mirror.trouble()
        dialog = self.window(self.mirror._client(), WELCOME + more, ('Host Online', 'Join Game', 'Play Alone'))
        dialog.add_listener(answered)
        dialog.show_dialog()

    def answered(self, how, answer, typed):
        """From one of our own windows, see chat.py."""
        if how == PAIR and answer == SEND:
            self.typed(typed)

    def close_list(self):
        old, self.asking = self.asking, None
        if old is not None and self.asked_on == self.mirror.visits:
            import services
            services.ui_dialog_service().dialog_cancel(old.dialog_id)

    def once_more(self, role):
        """Back from the main menu with the same button. The connection stays, but a joiner may want another game now."""
        self.clicks += 1
        self.connection.clicks += 1
        self.log('the player chose again: %s' % role)
        if self.asking is not None:
            self.asking = self.heard = None     # the list closed with the lot, so show it again
        if not self.mirror.linked:
            self.mirror.tell('Waiting for the other player to click Join Game.' if role == HOST else LOOKING)

    def chosen(self, role):
        mirror = self.mirror
        if role not in (ALONE, HOST, JOIN) or mirror.zone_id is None or mirror._client() is None:
            return
        if role == self.declined and not self.at_menu:
            return
        self.declined = None
        again, self.at_menu = self.at_menu and role != ALONE, False
        mirror._next_match = 0.0        # the host may have waited for this
        if role == self.role:
            if not again:
                return
            if role == mirror.role:
                return self.once_more(role)
        clicked = role
        if role != ALONE and 'sims4multiplayer' in sys.modules:
            self.role = clicked
            mirror.tell('S4MP is also installed, and the two can\'t run together. Take S4MP out of your Mods folder first.')
            return
        if role != JOIN and mirror.joined:
            if not self.warned:
                mirror.tell(RESTART)
            self.warned, role = True, ALONE
        self.role, self.count, self.warned = clicked, self.count + 1, False
        self.log('the player chose: %s' % role)
        if role != mirror.role:
            mirror.switch(role)
        self.connection.name = self.our_name()
        self.connection.choose(role, self.count)

    def tick(self, now):
        if now < self.next_look:
            return
        self.next_look = now + 1.0
        while self.said:
            self.log('connection: %s' % self.said.popleft())
        if self.mirror.zone_id is None:
            return
        if self.offer is not None and self.role == ALONE:
            self.welcome()
        if self.role == ALONE:
            return
        if self.asking is not None and self.asked_on != self.mirror.visits:
            self.asking = self.heard = None     # it closed with the lot, and nobody has answered yet
        self.connection.name = self.our_name() or self.connection.name      # our player may play another household now
        status = self.connection.status
        mark = status.get('number'), status.get('say'), status.get('ask'), status.get('unpaired')
        if status.get('number') != self.count or mark == self.heard:
            return
        if isinstance(status.get('games'), list) and self.role == JOIN:
            if not self.ask(status):
                return
        elif status.get('unpaired') and self.role == JOIN:
            if not self.ask_code(status.get('say')):
                return
        else:
            self.close_list()       # it is settled
            if status.get('say') == LOOKING or status.get('say') == CONNECTED and self.role == JOIN:
                # the first is mostly over in a second, and after the other one a joiner is told more
                if self.step is None or self.step[0] != mark:
                    self.step = mark, now
                if now - self.step[1] < (SECONDS_OF_LOOKING if status.get('say') == LOOKING else SECONDS_TO_MEET):
                    return
            if status.get('say') != CONNECTED or self.role != JOIN or time.time() - getattr(self.mirror, 'met_at', 0.0) > SECONDS_OF_MEETING:
                self.mirror.tell(status.get('say'))
        self.heard = mark
