"""The short how-to in the game: once for a new host and a new joiner, and again whenever they type housemates.help.

Also what our player should hear after a game update. Both are remembered in Housemates/seen.json.
"""
import io
import json
import os
import sys

RECORD, COMMAND = 'seen.json', 'housemates.help'
KEYS = 'Command + Shift + C' if sys.platform == 'darwin' else 'Ctrl + Shift + C'
BOTH = ('Pause, speed and Save work for both of you, whoever presses them.\n'
        'Travel: pick the other player\'s Sim to go together, or leave them out to go alone.\n'
        'Before you stop: close build mode, press Save, and wait for "Saved for both of you".\n')
TEXTS = {
    'host': 'You are hosting. Your computer runs the game and keeps the save.\n' + BOTH,
    'join': 'You are playing in the other player\'s game. It is saved on their computer.\n' + BOTH +
            'You can build too: the game gets the house ready first, and they wait for you.\n',
    'alone': 'You are playing alone. To play together, go to the main menu: one of you clicks Host Online, the other Join Game. Or type '
             'housemates.host or housemates.join.\n'}
AGAIN = 'To read this again, press %s and type: housemates.help' % KEYS
UPDATED = 'The Sims 4 was updated since you last played with Housemates. Make sure both computers have the same game version. If ' \
          'something doesn\'t work any more, look for a newer Housemates.'


class Guide(object):
    def __init__(self, folder, mirror, log):
        self.path, self.mirror, self.log = os.path.join(folder, RECORD), mirror, log
        self.seen = self.read()

    def read(self):
        try:
            with io.open(self.path, encoding='utf-8') as f:
                seen = json.load(f)
            return seen if isinstance(seen, dict) else {}
        except (IOError, OSError, ValueError):
            return {}

    def note(self, **news):
        self.seen.update(news)
        try:
            with io.open(self.path + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps(self.seen))
            os.replace(self.path + '.new', self.path)
        except OSError as e:
            self.log('could not note what was shown: %s' % e)

    def install(self):
        import sims4.commands

        @sims4.commands.Command(COMMAND, command_type=sims4.commands.CommandType.Live)
        def show(*_args, _connection=None):
            try:
                self.show()
            except Exception:
                self.mirror.trouble()
        self.look_for_update()

    def look_for_update(self):
        game = self.mirror.game_version()
        if game is None or game == self.seen.get('game'):
            return
        if self.seen.get('game') and not self.mirror.menu_is_old:
            self.mirror.early.append(UPDATED)
        self.note(game=game)

    def show(self):
        delay = 'Delay between the computers: %d ms there and back.\n' % round(self.mirror.delay) if self.mirror.linked and self.mirror.delay else ''
        self.mirror.tell(TEXTS.get(self.mirror.role, TEXTS['alone']) + delay + self.code() + AGAIN)

    def code(self):
        """The host's pairing code, for one more computer. It stays out of the log."""
        if self.mirror.role != 'host':
            return ''
        code = self.mirror.choice.connection.code if self.mirror.choice is not None else None
        return 'Pairing code for another computer: %s\n' % code if code else ''

    def tick(self, _now):
        """The first time as host as soon as someone is there, and the first time as joiner once they see the host's game."""
        role, read = self.mirror.role, self.seen.get('read')
        read = read if isinstance(read, list) else []
        if role in read or role not in ('host', 'join') or self.mirror.zone_id is None or \
                not (self.mirror.streaming if role == 'host' else self.mirror.frozen and self.mirror.linked):
            return
        self.note(read=read + [role])
        self.show()
