"""The two players talk to each other inside the game.

Face to face: click the other player's Sim and pick "Message ...". From anywhere: the Messages app on the phone, or the other Sim's card
in the relationships, as long as neither home has its power shut off. A box to type in opens, and the other player reads it as a notice
with a Reply button.

Nothing that is said face to face is kept: not in a log, not in a save, not in a file. What is written over the phone stays in the
Messages app, see texts.py. Between the game and the courier both have to pass through a message file, and that one is deleted as soon as
it has been read (see PRIVATE in spool.py).

Another program on this computer can talk along through talk.py. It uses the folder Housemates/talk, where
each message is a file until the other side has read it. What the other player says only goes there while talk.py is listening.
"""
import collections
import functools
import io
import json
import os
import random
import re
import sys
import time
import traceback

from housemates.texts import Texts

HOST, JOIN = 'host', 'join'
FACE, PHONE, READ, CLEAR = 'face', 'phone', 'read', 'clear'
PAIR = 'pair'            # a window of choice.py, which needs the same box
CHOICES = {0x4D5E0001: FACE, 0x4D5E0002: PHONE, 0x4D5E0003: READ, 0x4D5E0004: CLEAR}     # our options among those of the game, which counts up from 1
REPLY, SEND, NEVER_MIND = 10004, 10001, 10002           # custom, OK and Cancel, as the game numbers its buttons
OLDER, NEWER, DELETE = 10005, 10006, 10007
APP = 0xA7C3D1E94D5E0001        # the Messages app on the phone, from the package that tools/phone_app.py makes
DAYS = ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')
LINES_ON_A_PAGE, LETTERS_ON_A_PAGE, LINES_ABOVE_THE_BOX = 10, 1500, 4
BOX = 'housemates_message'
LONGEST = 500
MOST_WAITING, MOST_WINDOWS, MOST_TROUBLES = 20, 50, 5
MARK = 0x0A5E          # the first bits of the number of every box and notice of ours
SECONDS_BETWEEN_STATES, SECONDS_BETWEEN_LOOKS, SECONDS_OF_LISTENING = 2.0, 0.25, 10.0
SECONDS_UNTIL_SAID_AGAIN = 30.0
TALK = 'talk'
_SAID = re.compile(r'(say|text)-(\d{1,20})\.txt\Z')        # text: over the phone, also when they are together
_ANY = re.compile(r'(?:say|text|heard|answer)-\d{1,20}\.txt(?:\.new)?\Z')


def number(args, index):
    try:
        return int(str(args[index]))
    except (IndexError, TypeError, ValueError):
        return None


def clean(text, longest=LONGEST):
    """One line, and nothing the game's screen would take for a tag."""
    text = ' '.join(str(text)[:longest * 8].split()).replace('<', '\u2039').replace('>', '\u203a')
    return ''.join(c for c in text if c.isprintable())[:longest]


class Chat(object):
    def __init__(self, mirror):
        self.mirror = mirror
        self.them = None            # what the other game last said about its player: name, power, dead
        self.told = None            # and what we said about ours
        self.waiting = []           # heard in a loading screen, to be shown after it
        self.windows = collections.OrderedDict()        # {number of a box or notice of ours: [how, what was typed]}
        self.next_state = self.next_look = self.say_again = 0.0
        self.helped = False         # talk.py has listened since the game started
        self.unread = collections.deque(maxlen=MOST_WAITING)        # for talk.py, until it listens again
        self.passed_on = 0
        self.cleared = False
        self.troubles = 0
        self.texts = Texts(mirror.link.folder)

    def trouble(self):
        """Our mistake, or the game has changed. The rest of the mod goes on, and after a few the chat stays off until the game is started
        again. An error can quote what it stumbled over, which may be what a player wrote, so only where it happened is noted."""
        kind, _error, where = sys.exc_info()
        self.troubles += 1
        self.mirror.log('the chat had trouble: %s\n%s' % (kind.__name__, ''.join(traceback.format_tb(where))))
        if self.troubles == MOST_TROUBLES:
            self.mirror.log('the chat is off until the game is started again')

    # --- the options in the menus ------------------------------------------------
    def install(self):
        """Every menu a click opens is put together by one function, the phone's too."""
        from server_commands import interaction_commands
        original = interaction_commands.create_pie_menu_message

        @functools.wraps(original)
        def create_pie_menu_message(sim, *args, **kwargs):
            message = original(sim, *args, **kwargs)
            try:
                self.mirror.chat.add_option(message, sim, kwargs.get('target'), bool(kwargs.get('do_phone_tests')),
                                            args[0] if args else kwargs.get('choice_menu'))
            except Exception:
                self.mirror.chat.trouble()
            return message
        interaction_commands.create_pie_menu_message = create_pie_menu_message

    def together(self):
        return self.mirror.streaming or self.mirror.frozen

    def working(self):
        return self.mirror.role in (HOST, JOIN) and self.troubles < MOST_TROUBLES

    def ready(self):
        """The other game is there, and knows this too."""
        return self.working() and self.mirror.linked and self.them is not None

    @staticmethod
    def card(choices):
        """Whose card in the relationships this menu belongs to, if it is one."""
        for _number, choice in choices or ():
            return getattr(choice.context, 'target_sim_id', None)
        return None

    def add_option(self, message, sim, target, phone, choices=None):
        if sim is None or not self.working() or message.HasField('disabled_tooltip'):
            return
        mirror = self.mirror
        for_joiner = mirror.streaming and mirror._target == JOIN        # they clicked, on their screen, so "the other player" is ours
        if phone:
            self.add_app(message, sim, for_joiner)
            return
        if not self.ready():
            return
        other = mirror.our_sim_id() if for_joiner else mirror.their_sim_id if mirror.streaming else self.them['sim']
        if other is None or other == sim.id:
            return
        if self.together() and getattr(target, 'id', None) == other:
            self.add(message, FACE, self.message_to(other))
        elif target is None and self.card(choices) == other:        # their card, and they are somewhere else
            self.add(message, PHONE, self.message_to(other), self.no_power())

    def add_app(self, message, sim, for_joiner):
        """The phone only shows what belongs to one of its apps, so these belong to ours. It puts the lowest priority first."""
        if self.ready():
            other = self.mirror.our_sim_id() if for_joiner else self.them['sim']
            self.add(message, PHONE, self.message_to(other), self.no_power(), app=1)
        if for_joiner:              # only their own computer has their texts
            some, unread = bool(self.them and self.them['texts']), bool(self.them and self.them['unread'])
        else:
            some, unread = bool(self.texts.lines(sim.id)), bool(self.texts.unread(sim.id))
        if some:
            self.add(message, READ, 'Read Messages', app=2, unread=unread)
            self.add(message, CLEAR, 'Delete All Messages...', app=3)

    def message_to(self, sim_id):
        return 'Message %s...' % (self.name_of(sim_id) or (self.them or {}).get('name') or 'the Other Player')

    def add(self, message, kind, name, problem=None, app=None, unread=False):
        item = message.items.add()
        item.id = next(choice for choice, one in CHOICES.items() if one == kind)
        item.loc_string.CopyFrom(self.raw(name))
        item.score, item.pie_menu_priority = 0, app or 10
        if app:
            item.category_key = APP
        if unread:
            item.display_notification = True
        if problem:
            item.disabled_text.CopyFrom(self.raw(problem))

    def caught(self, name, args):
        """A command from this screen, or one of the joiner's. True if it was about us, so the game shouldn't look at it."""
        first = number(args, 0) or 0
        if name == 'interactions.select' and first in CHOICES:
            if self.mirror._target == JOIN:         # the joiner's own game has opened the box already
                return True
            handle = lambda: {READ: self.read, CLEAR: self.ask_to_clear}.get(CHOICES[first], lambda: self.open(CHOICES[first]))()
        elif name in ('ui.dialog.respond', 'ui.dialog.text_input') and first >> 44 == MARK:
            handle = lambda: self.answered(name, first, args)
        else:
            return False
        try:
            handle()
        except Exception:
            self.trouble()
        return True         # even then, or what was typed would go to the host as a command

    def answered(self, name, number_of_window, args):
        window = self.windows.get(number_of_window)
        if window is None:          # one from long ago
            self.close(number_of_window)
            return
        if name == 'ui.dialog.text_input':
            window[1] = ' '.join(map(str, args[2:])) if len(args) > 1 and args[1] == BOX else ''
            return
        answer, (how, typed, page) = number(args, 1), window
        window[1] = ''
        if answer == REPLY:
            self.open(how)
            return
        self.close(number_of_window)
        if how == PAIR:
            self.mirror.choice.answered(how, answer, typed)
            return
        if answer in (OLDER, NEWER):
            self.read(page + (1 if answer == OLDER else -1))
        if answer == DELETE:
            self.texts.forget(self.mirror.our_sim_id())
        if answer == SEND and typed.strip():
            problem = self.say(typed, how)
            if problem:
                self.mirror.tell(problem)

    # --- the power ---------------------------------------------------------------
    def household(self, sim_id):
        import services
        manager = services.sim_info_manager()
        info = manager.get(sim_id) if manager is not None and sim_id is not None else None
        return getattr(info, 'household_id', None)

    def name_of(self, sim_id):
        import services
        info = services.sim_info_manager().get(sim_id) if sim_id is not None else None
        return clean(getattr(info, 'first_name', None) or '', 60)

    @staticmethod
    def has_power(household_id):
        """A household without a home has nothing that can be shut off."""
        import services
        try:
            from sims.household_utilities.utility_types import Utilities
            manager = services.utilities_manager(household_id) if household_id else None
            return manager is None or bool(manager.is_utility_active(Utilities.POWER))
        except (ImportError, AttributeError):       # another version of the game: better a phone too many than none
            return True

    def no_power(self):
        """Why the phones don't work right now, or None. Together, the host's game knows both homes."""
        mirror, off = self.mirror, []
        if mirror.frozen:
            return (self.them or {}).get('dead')
        if not self.has_power(self.household(mirror.our_sim_id())):
            off.append(self.name_of(mirror.our_sim_id()) or 'you')
        if mirror.streaming:
            theirs = self.household(mirror.their_sim_id)
            if theirs != self.household(mirror.our_sim_id()) and not self.has_power(theirs):
                off.append(self.name_of(mirror.their_sim_id) or 'the other player')
        elif self.them is not None and self.them['power'] is False:
            off.append(self.them['name'] or 'the other player')
        if not off:
            return None
        return 'The power is shut off at home for %s, so the phones don\'t reach each other.' % ' and '.join(off)

    def state(self):
        """What the other game has to know about our player."""
        mirror, sim_id = self.mirror, self.mirror.our_sim_id()
        if sim_id is None:
            return self.told
        ours = {'t': 'phone', 'name': self.name_of(sim_id), 'sim': sim_id, 'texts': bool(self.texts.lines(sim_id)),
                'unread': bool(self.texts.unread(sim_id)), 'power': None, 'dead': None}
        if not mirror.frozen:       # or our game stands still, and the host's knows better
            ours.update(power=self.has_power(self.household(sim_id)), dead=self.no_power() if mirror.streaming else None)
        return ours

    def when(self):
        """The day and time in the game, or '' if nobody knows. While our own game stands still, the host's last word on it counts."""
        mirror = self.mirror
        try:
            ticks = mirror._last_clock.monotonic_time if mirror.frozen else mirror._clock().now().absolute_ticks()
            minutes = int(ticks) // 1500        # 25 ticks are a second
        except Exception:
            return ''
        hour, minute = minutes // 60 % 24, minutes % 60
        return '%s %d:%02d %s' % (DAYS[minutes // 1440 % 7], hour % 12 or 12, minute, 'PM' if hour >= 12 else 'AM')

    # --- what is said ------------------------------------------------------------
    def say(self, text, how=None):
        """Send it. Returns what is in the way, or None."""
        mirror, text = self.mirror, clean(text)
        if not self.ready():
            return 'The other player isn\'t connected right now, so your message was not sent.'
        if not text:
            return 'There was nothing in the message.'
        if how == FACE and not self.together():     # the box said that nothing is saved, and a text on the phone is
            return 'You are no longer in the same place, so your message was not sent. You can send it with the phone.'
        how = how if how in (FACE, PHONE) else FACE if self.together() else PHONE
        problem = self.no_power() if how == PHONE else None
        if problem:
            return problem
        sim_id = mirror.our_sim_id()
        mirror.link.send_private({'t': 'chat', 'text': text, 'how': how, 'sim': sim_id,
                                  'name': self.name_of(sim_id)})
        if how == PHONE and sim_id is not None:
            self.texts.add(sim_id, self.when(), self.name_of(sim_id), text, True)
        return None

    def receive(self, message):
        try:
            self.heard(message)
        except Exception:
            self.trouble()

    def heard(self, message):
        if message.get('t') == 'phone':
            self.them = {'name': clean(message.get('name') or '', 60), 'power': message.get('power') is not False,
                         'sim': message.get('sim') if type(message.get('sim')) is int else None,
                         'texts': message.get('texts') is True, 'unread': message.get('unread') is True,
                         'dead': clean(message['dead'], 300) if isinstance(message.get('dead'), str) else None}
            return
        text, how = message.get('text'), message.get('how')
        if not isinstance(text, str) or not clean(text):
            return
        self.waiting = (self.waiting + [(message.get('sim'), clean(message.get('name') or '', 60), clean(text),
                                         PHONE if how == PHONE else FACE)])[-MOST_WAITING:]
        self.show_waiting()

    def show_waiting(self):
        mirror = self.mirror
        client = mirror._client() if mirror.zone_id is not None and not mirror.handover.going else None
        if client is None or client.active_sim_info is None:
            return
        while self.waiting:
            sim_id, name, text, how = self.waiting.pop(0)
            if self.helped or self.listening():        # it may have begun since our last look
                self.unread.append({'from': name, 'text': text, 'how': how})
            if how == PHONE:
                self.texts.add(mirror.our_sim_id(), self.when(), name or 'The other player', text, False)
            self.show(client, sim_id, name, text, how)

    # --- the screen --------------------------------------------------------------
    @staticmethod
    def raw(text):
        from sims4.localization import LocalizationHelperTuning
        return LocalizationHelperTuning.get_raw_text(str(text))

    def words(self, text):
        return lambda *_args, **_kwargs: self.raw(text)

    def buttons(self, *buttons):
        from ui.ui_dialog import UiDialogResponse
        return [UiDialogResponse(dialog_response_id=answer, sort_order=at, text=self.words(label),
                                 ui_request=UiDialogResponse.UiDialogUiRequest.NO_REQUEST) for at, (answer, label) in enumerate(buttons)]

    def new_window(self, how, page=0):
        """A number of our own: both games count theirs from the same save, so they would run into each other."""
        while True:
            window = random.getrandbits(40) | MARK << 44
            if window not in self.windows:
                break
        self.windows[window] = [how, '', page]
        while len(self.windows) > MOST_WINDOWS:
            self.windows.popitem(last=False)
        return window

    def somewhere(self):
        """The player can see a window right now."""
        client = self.mirror._client()
        return client is not None and client.active_sim_info is not None and self.mirror.zone_id is not None

    def window(self, how, title, text, *buttons, **more):
        from protocolbuffers import Consts_pb2
        from ui.ui_dialog import UiDialog
        client = self.mirror._client()
        dialog = UiDialog.TunableFactory().default(client.active_sim_info, title=self.words(title), text=self.words(text))
        dialog.set_responses(self.buttons(*buttons))
        message = dialog.build_msg()
        message.dialog_id = self.new_window(how, more.get('page', 0))
        if more.get('typing'):
            box = message.text_input.add()
            box.text_input_name, box.max_length, box.check_profanity, box.height = BOX, LONGEST, False, -1
        self.mirror._send(client.id, Consts_pb2.MSG_UI_DIALOG_SHOW, message.SerializeToString())

    def open(self, how):
        """The box to type in."""
        mirror = self.mirror
        problem = None if self.ready() else 'The other player isn\'t connected right now.'
        problem = problem or (self.no_power() if how == PHONE or not self.together() else None)
        if problem:
            mirror.tell(problem)
            return
        if not self.somewhere():
            return
        text = 'They read it in their game right away. Nothing you write here is saved.'
        if how == PHONE:
            sim_id = mirror.our_sim_id()
            self.texts.seen(sim_id)
            text = self.written(self.texts.lines(sim_id)[-LINES_ABOVE_THE_BOX:]) or 'They read it in their game right away.'
        self.window(how, 'Message %s' % (self.them['name'] or 'the other player'), text, (SEND, 'Send'), (NEVER_MIND, 'Never mind'), typing=True)

    @staticmethod
    def written(lines):
        return '\n'.join('%s%s: %s' % (who, when and ' (%s)' % when, text) for when, who, text, _ours in lines)

    @staticmethod
    def pages(lines):
        """The newest page first. In each, the newest is at the bottom."""
        pages, page, letters = [], [], 0
        for line in reversed(lines):
            if page and (len(page) == LINES_ON_A_PAGE or letters + len(line[2]) > LETTERS_ON_A_PAGE):
                pages.append(page[::-1])
                page, letters = [], 0
            page.append(line)
            letters += len(line[2])
        return pages + [page[::-1]] if page else pages

    def read(self, page=0):
        """What was written over the phone. That also works without power, and without the other player."""
        if not self.somewhere():
            return
        sim_id = self.mirror.our_sim_id()
        pages = self.pages(self.texts.lines(sim_id))
        if not pages:
            self.mirror.tell('There are no messages.')
            return
        self.texts.seen(sim_id)
        page = max(0, min(page, len(pages) - 1))
        buttons = [(OLDER, 'Older')] * (page + 1 < len(pages)) + [(NEWER, 'Newer')] * (page > 0)
        if self.ready() and not self.no_power():
            buttons.append((REPLY, 'Write'))
        title = 'Messages' if len(pages) == 1 else 'Messages, page %d of %d' % (page + 1, len(pages))
        self.window(PHONE, title, self.written(pages[page]), *(buttons + [(NEVER_MIND, 'Close')]), page=page)

    def ask_to_clear(self):
        if self.somewhere():
            count = len(self.texts.lines(self.mirror.our_sim_id()))
            self.window(CLEAR, 'Delete All Messages', '%s on %s\'s phone %s deleted. It can\'t be undone. The other player keeps theirs.' % (
                'The one message' if count == 1 else 'All %d messages' % count, self.name_of(self.mirror.our_sim_id()) or 'this Sim',
                'is' if count == 1 else 'are'), (DELETE, 'Delete'), (NEVER_MIND, 'Keep them'))

    def close_all(self, how):
        for number_of_window in [number for number, window in self.windows.items() if window[0] == how]:
            self.close(number_of_window)

    def close(self, window):
        from protocolbuffers import Consts_pb2, Dialog_pb2
        self.windows.pop(window, None)
        client = self.mirror._client()
        if client is not None:
            message = Dialog_pb2.UiDialogCloseRequest()
            message.dialog_id = window
            self.mirror._send(client.id, Consts_pb2.MSG_UI_DIALOG_CLOSE, message.SerializeToString())

    def show(self, client, sim_id, name, text, how):
        """What the other player said, in a speech balloon with their Sim's face if that Sim is known here."""
        import services
        from distributor.shared_messages import IconInfoData
        from protocolbuffers import Distributor_pb2, DistributorOps_pb2
        from ui.ui_dialog_notification import UiDialogNotification
        title = (name or 'The other player') + (' (phone)' if how == PHONE else '')
        dialog = UiDialogNotification.TunableFactory().default(
            client.active_sim_info, title=self.words(title), text=self.words(text),
            visual_type=UiDialogNotification.UiDialogNotificationVisualType.SPEECH,
            expand_behavior=UiDialogNotification.UiDialogNotificationExpandBehavior.FORCE_EXPAND)
        dialog.set_responses(self.buttons((REPLY, 'Reply')))
        face = services.sim_info_manager().get(sim_id) if type(sim_id) is int else None
        built = dialog.build_msg(icon_override=IconInfoData(obj_instance=face)) if face is not None else dialog.build_msg()
        built.dialog_id = self.new_window(how)
        message = Distributor_pb2.ViewUpdate()
        entry = message.entries.add()
        entry.primary_channel.id.manager_id = entry.primary_channel.id.object_id = 0
        op = entry.operation_list.operations.add()
        op.type, op.data = DistributorOps_pb2.Operation.UI_NOTIFICATION_SHOW, built.SerializeToString()
        self.mirror._send(client.id, self.mirror.ids['view'], message.SerializeToString())

    # --- another program that talks along ----------------------------------------
    def folder(self):
        return os.path.join(self.mirror.link.folder, TALK)

    def listening(self):
        try:
            return time.time() - os.path.getmtime(os.path.join(self.folder(), 'listening')) < SECONDS_OF_LISTENING
        except OSError:
            return False

    def put(self, name, message):
        path = os.path.join(self.folder(), name)
        try:
            with io.open(path + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps(message, ensure_ascii=False))
            os.replace(path + '.new', path)
        except OSError:
            pass

    def files(self, kind):
        try:
            if os.path.islink(self.folder()):
                return []           # we delete what we have read, and that only in a folder of ours
            return sorted(name for name in os.listdir(self.folder()) if kind.match(name))
        except OSError:
            return []

    def forget(self, older_than=0.0):
        """What nobody came to read, also from the last time, if the game or talk.py was cut off."""
        for name in self.files(_ANY):
            path = os.path.join(self.folder(), name)
            try:
                if time.time() - os.path.getmtime(path) >= older_than:
                    os.remove(path)
            except OSError:
                pass

    def look(self):
        """What talk.py wants to say, and what it has not heard yet."""
        self.forget(SECONDS_OF_LISTENING * 2 if self.cleared else 0.0)
        self.cleared = True
        for name in self.files(_SAID):
            path = os.path.join(self.folder(), name)
            try:
                with io.open(path, encoding='utf-8') as f:
                    text = f.read(LONGEST * 4)
                os.remove(path)         # first, so that nothing is said twice
            except (OSError, ValueError):
                continue
            kind, answer = _SAID.match(name).groups()
            self.put('answer-%s.txt' % answer, {'problem': self.say(text, PHONE if kind == 'text' else None)})
        if self.listening():
            self.helped = True
            while self.unread:
                self.passed_on += 1
                self.put('heard-%d%04d.txt' % (int(time.time() * 1000), self.passed_on % 10000), self.unread.popleft())

    def tick(self, now):
        if self.troubles < MOST_TROUBLES:
            try:
                self.turn(now)
            except Exception:
                self.trouble()

    def turn(self, now):
        mirror = self.mirror
        if now >= self.next_look:
            self.next_look = now + SECONDS_BETWEEN_LOOKS
            self.look()
            if self.waiting:
                self.show_waiting()
        if not mirror.linked:
            self.them = self.told = None
            return
        if now >= self.next_state and mirror.zone_id is not None:
            self.next_state = now + SECONDS_BETWEEN_STATES
            state = self.state()
            if state != self.told or now >= self.say_again:       # they may have missed it: after a silence they forget it, and we don't
                mirror.link.send(state)
                self.told, self.say_again = state, now + SECONDS_UNTIL_SAID_AGAIN
