"""Finds the other computer and stays connected, the way the player chose. It has threads of its own, so the game never waits for it.

What the player should hear is in `status`, which choice.py looks at once a second. Pairing, settings and addresses are here too.
"""
import base64
import binascii
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import traceback

from housemates import courier

WINDOWS = os.name == 'nt'
FAR = tuple(zip(('Tailscale', 'Hamachi', 'Radmin VPN'), courier.FAR))
SECONDS_BETWEEN_TRIES, SECONDS_BETWEEN_CHECKS, SECONDS_UNTIL_ANOTHER_LOOK = 10.0, 20.0, 25.0
SECONDS_TO_LOOK_FOR_THEM, SECONDS_TO_TRY_ALL = 90.0, 15.0
SECONDS_TO_LEAVE_IT = 9.0       # a little longer than the games don't hear of a break, see courier.py
NOT_FOUND = 'The other computer has not answered yet. If the other player is hosting, let them click Join Game once while you host, or ' \
            'type their pairing code again: housemates.pair in the cheat box.'
NOTHING_FOUND = 'No game found yet. The other player has to click Host Online, on the same home network or in the same app that ' \
                'connects your homes, such as Tailscale. It keeps looking.'
NOT_PAIRED = 'That game is not paired with this computer yet.'
WHICH = 'There is more than one game on your network. Which one do you want to join?'
TAKEN = 'Someone else is already playing in that game. You get in as soon as they leave.'
TOO_OLD = 'The other computer has another version of Housemates. Put the same one on both.'
WRONG_CODE = 'The other computer did not let this one in, because the pairing codes differ.'
CONNECTED = 'Connected to the other player.'
LOOKING = 'Looking for games on your home network...'
NO_NETWORK = 'This computer is not on a home network, so the other one can\'t reach it. Is the Wi-Fi on? It is tried again every few seconds.'
PAIRING_CODE = re.compile(r'\b(?:[A-Z2-7]{4}-){5}[A-Z2-7]{4}\b')
# Nothing is sent to these. They only show which of our own addresses would lead there: home networks, then the apps.
ASK_ABOUT = ('192.168.1.1', '192.168.0.1', '10.0.0.1', '172.16.0.1', '192.0.2.1', '100.100.100.100', '25.1.1.1', '26.1.1.1')


# --- files ------------------------------------------------------------------------------
def write(path, text, mode=0o600):
    """Whole or not at all. Only for this user: the settings and the code are nobody else's business."""
    new = path + '.new'
    try:
        os.remove(new)
    except OSError:
        pass
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(new, path)


def read_json_or_fail(path):
    """{} if there is none or it is damaged. An error if it can't be read right now, which must not be taken for empty."""
    try:
        with open(path, encoding='utf-8') as f:
            value = json.load(f)
    except (FileNotFoundError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def remember(folder, **news):
    """Add to settings.json without losing what is in it, or give up: it is asked again at the next connection."""
    path = os.path.join(folder, 'settings.json')
    for _try in range(20):
        try:
            settings = read_json_or_fail(path)
            if any(settings.get(name) != value for name, value in news.items()):
                settings.update(news)
                write(path, json.dumps(settings))
            return True
        except OSError:
            time.sleep(0.1)
    return False


def settings_of(folder):
    return courier.read_json(os.path.join(folder, 'settings.json'))


def read_secret(folder):
    """The shared secret, or None if this computer is not paired."""
    try:
        with open(os.path.join(folder, 'code.txt'), encoding='utf-8') as f:
            secret = f.read().strip()
        return secret if len(base64.b32decode(secret)) == 10 else None
    except FileNotFoundError:
        return None
    except (binascii.Error, ValueError):
        return None


def own_secret(folder):
    """For the host: made once, and kept."""
    secret = read_secret(folder)
    if secret is None:
        secret = base64.b32encode(secrets.token_bytes(10)).decode()
        write(os.path.join(folder, 'code.txt'), secret + '\n')
    return secret


def own_name(folder):
    """A random id that tells our game from others on the network. It says nothing about us. A copy on another computer gets its own."""
    settings = settings_of(folder)
    try:
        place = os.stat(folder).st_ino or None
    except OSError:
        place = None
    if not settings.get('id') or place and settings.get('id_of', place) != place:
        remember(folder, id=secrets.token_hex(8), id_of=place)
    elif settings.get('id_of') != place:
        remember(folder, id_of=place)


# --- addresses ----------------------------------------------------------------------------
def far(address):
    """The app that gives out such addresses to connect computers in different homes, or None."""
    try:
        return next((app for app, network in FAR if ipaddress.IPv4Address(address) in network), None)
    except (ValueError, TypeError):
        return None


def home(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except (ValueError, TypeError):
        return False
    return bool(far(address)) or ip.is_private and not (ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip in TEST_NETWORK)


TEST_NETWORK = ipaddress.ip_network('192.0.2.0/24')


def our_addresses():
    """This computer's addresses on home networks, likeliest first. Nothing is sent to find them."""
    found = [courier.our_end(address) for address in ASK_ABOUT]
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except (OSError, UnicodeError):
        pass
    likely = lambda address: (far(address) is not None, not address.startswith('192.168.'))
    return sorted((address for address in dict.fromkeys(found) if home(address)), key=likely)


def host_addresses(settings):
    """Joiner: where the other computer has been reached, or what its pairing code said. At home and through an app."""
    return [settings[name] for name in ('address', 'far_address') if home(settings.get(name))]


def all_addresses(settings, first=()):
    """... the likeliest first. They are tried in turn, because both homes may use the same numbers."""
    known, ours = host_addresses(settings), our_addresses()
    near = [address for address in known if not far(address) and any(own.rsplit('.', 1)[0] == address.rsplit('.', 1)[0] for own in ours)]
    away = [address for address in known if far(address) and any(far(own) == far(address) for own in ours)]
    return list(dict.fromkeys(list(first) + near + away + known))


# --- the pairing code: the host's address and the shared secret in one thing to type ----------
def check_byte(raw):
    """A CRC-8. Unlike part of a hash, it catches every single wrong letter, not just most of them."""
    crc = 0
    for byte in raw:
        crc ^= byte
        for _bit in range(8):
            crc = (crc << 1 ^ 0x07 if crc & 0x80 else crc << 1) & 0xff
    return bytes([crc])


def pairing(address, secret):
    raw = ipaddress.IPv4Address(address).packed + base64.b32decode(secret)
    raw += check_byte(raw)
    text = base64.b32encode(raw).decode()
    return '-'.join(text[i:i + 4] for i in range(0, len(text), 4))


def unpair(text):
    """(address, secret), or None for a typing mistake. 0, 1 and 8 are never used, so they are read as O, I and B."""
    text = re.sub(r'[\s-]', '', text).upper().replace('0', 'O').replace('1', 'I').replace('8', 'B')
    try:
        raw = base64.b32decode(text)
    except (binascii.Error, ValueError):
        return None
    if len(raw) != 15 or check_byte(raw[:14]) != raw[14:]:
        return None
    address = str(ipaddress.IPv4Address(raw[:4]))
    return (address, base64.b32encode(raw[4:14]).decode()) if home(address) else None


def pair(folder, typed):
    """Take over the code the player typed. False for a typing mistake."""
    both = unpair(typed)
    if both is None:
        return False
    address, secret = both
    path = os.path.join(folder, 'settings.json')
    settings = read_json_or_fail(path)
    if read_secret(folder) != secret:       # another host. What was known about the one before says nothing about this one
        for name in ('address', 'far_address', 'met'):
            settings.pop(name, None)
        write(os.path.join(folder, 'code.txt'), secret + '\n')
    settings['far_address' if far(address) else 'address'] = address
    write(path, json.dumps(settings))
    return True


# --- the connection -------------------------------------------------------------------------
class Connection(object):
    """Follows what the player chose, for as long as the game runs."""

    def __init__(self, folder, say):
        self.folder, self.say = folder, say         # say: only notes it, because it is called from any thread
        self.wanted, self.line, self.thread = None, None, None
        self.name, self.pick, self.clicks = '', None, 0     # what our game is called, what was picked in the list, how often they came back
        self.status, self.code, self.last = {}, None, None

    def choose(self, role, number):
        """role: host, join, or anything else for no connection."""
        self.wanted = (role, number) if role in ('host', 'join') else None
        self.pick, self.clicks = None, 0
        if self.wanted is not None and self.thread is None:
            self.thread = threading.Thread(target=self._follow, name='Housemates', daemon=True)
            self.thread.start()

    def breathe(self, said):
        """The game's own thread lets ours run. See Life."""
        line = self.line
        life = line.life if line is not None else None
        if life is not None:
            life.breathe(said)
        elif self.wanted is not None:
            time.sleep(courier.BREATH)

    def _note(self, wanted, text, **more):
        if wanted != self.wanted:
            return
        self.code = more.pop('code', self.code)         # for housemates.help, also once somebody has joined
        if text != self.last:
            self.last = text
            self.say(PAIRING_CODE.sub('(pairing code)', text))
        self.status = dict(more, number=wanted[1], say=text)

    def _follow(self):
        current = None
        while True:
            try:
                current = self._look(current)
            except Exception:
                self.say(traceback.format_exc())
                time.sleep(SECONDS_BETWEEN_TRIES)
            time.sleep(0.25)

    def _look(self, current):
        wanted, line, now = self.wanted, self.line, time.time()
        if wanted != current:
            if line is not None:
                line.close(bye=True)
            self.line, self.last = None, None
            if wanted is not None:
                self._begin(wanted)
        elif line is not None:
            if line.moved():
                self.say('This computer has a new address.')
                line.close()
                self._begin(wanted)
            elif line.again is not None and now > line.again:
                line.close()
                self._begin(wanted)
            elif line.hint is not None and now > line.hint[0]:
                text, line.hint = line.hint[1], None
                line.note(text)
        if self.line is not None:
            self.line.pick, self.line.clicks = self.pick, self.clicks
        return wanted

    def _begin(self, wanted):
        own_name(self.folder)
        self.line = Line(self.folder, wanted[0], lambda text, **more: self._note(wanted, text, **more), self.say, lambda: self.name)
        self.line.open()


class Line(object):
    """One choice: what is tried, and what the player hears about it."""

    def __init__(self, folder, role, note, say, name):
        self.folder, self.role, self.note, self.say, self.name = folder, role, note, say, name
        self.life, self.thread, self.lock = None, None, threading.RLock()
        self.again = None           # when to try this again, if it could not even start
        self.hint = None            # (when, what to say) if nobody has answered by then
        self.pick, self.clicks = None, 0
        self.doors, self.next_check = [], time.time() + SECONDS_BETWEEN_CHECKS      # host: all addresses we listen at
        self.closed = self.linked = self.been = self.browsing = self.went = self.several = False
        # linked: there is a connection. been: there was one since we chose. browsing: they look at the list, while what they have stays.
        # went: the host closed their game, so nothing is wrong with the address. several: we try more than one
        self.leave_it_until, self.reached, self.host_id = 0.0, None, None

    def open(self):
        settings = settings_of(self.folder)
        port = settings.get('port')
        self.port = port if type(port) is int and 1024 <= port < 65536 else courier.PORT
        if self.role == 'host':
            return self._host(settings)
        secret = read_secret(self.folder)
        if secret is None:
            return self.note('This computer is not paired yet.', unpaired=True)
        self.secret = secret.encode()
        self.note(LOOKING)
        if host_addresses(settings):
            self._expect_them()
        threading.Thread(target=self._look, daemon=True).start()

    def _host(self, settings):
        new = read_secret(self.folder) is None      # then nobody has this code yet, whoever was here before
        secret = own_secret(self.folder)
        self.secret, self.doors = secret.encode(), our_addresses()
        if not self.doors:
            self.again = time.time() + SECONDS_BETWEEN_TRIES
            return self.note(NO_NETWORK)
        waiting, codes = 'Waiting for the other player to click Join Game.', [(far(own), pairing(own, secret)) for own in self.doors]
        near = next((code for app, code in codes if app is None), codes[0][1])
        shown = near + ''.join(' (from another home, through %s: %s)' % (app, code) for app, code in codes if app is not None and code != near)
        if new or not settings.get('met'):
            if WINDOWS:
                waiting += ' If Windows asks about The Sims 4, perhaps behind the game, allow it on private networks only.'
            waiting += ' The first time, their game asks for this pairing code: %s' % shown
        self.note(waiting, code=shown)
        self._start(self.doors)
        threading.Thread(target=self._look_for_another_host, daemon=True).start()

    def _start(self, addresses):
        """Connect to or listen at these addresses, instead of the ones before."""
        with self.lock:
            if self.closed:
                return
            self._stop(bye=True)
            self.several = self.role == 'join' and len(addresses) > 1
            life = self.life = courier.Life(lambda text: self._heard(life, text))

            def work():
                try:
                    courier.run(life, self.role, list(addresses), self.folder, self.secret, courier.own_id(self.folder), self.host_id,
                                self.port, self.name)
                except Exception as e:
                    self.say(traceback.format_exc() if not isinstance(e, courier.Refused) else str(e))
                    if self.life is life and not self.closed:
                        self.linked, self.again = False, time.time() + SECONDS_BETWEEN_TRIES
                        self.note('The connection stopped: %s It is tried again.' % (e if isinstance(e, courier.Refused) else 'see housemates.log.'))
            self.thread = threading.Thread(target=work, name='Housemates connection', daemon=True)
            self.thread.start()

    def _stop(self, bye=False):
        """bye: the player goes somewhere else, so the host need not keep the seat for them."""
        life, thread, self.life, self.linked = self.life, self.thread, None, False
        if life is not None:
            life.stop(bye)
            if thread is not threading.current_thread():
                thread.join(4)

    def close(self, bye=False):
        with self.lock:
            self.closed = True
            self._stop(bye)

    def moved(self):
        """Host: this computer has another address by now, so nobody can reach us at the one we listen on."""
        if not self.doors or time.time() < self.next_check:
            return False
        self.next_check = time.time() + SECONDS_BETWEEN_CHECKS
        now = our_addresses()
        return bool(now) and (self.doors[0] not in now or not self.linked and bool(set(now) - set(self.doors)))

    def _look_for_another_host(self):
        """If both players clicked Host Online, both would wait for ever."""
        ident = courier.own_id(self.folder)
        while not self.closed:
            for _second in range(int(SECONDS_UNTIL_ANOTHER_LOOK)):
                time.sleep(1)
                if self.closed or self.linked:
                    break
            if self.closed or self.linked:
                continue
            try:
                games = courier.find(self.secret, our_addresses(), None, self.port, ident=ident)
            except Exception as e:
                return self.say('Looking for other hosts did not work: %r' % e)
            other = next((game for game in games if game['paired'] and game['id'] != ident and not game['taken']), None)    # else they wait for nobody
            if other is not None and not self.closed and not self.linked:
                return self.note('%s is hosting too, so you would both wait for each other. One of you has to go to the main menu and '
                                 'click Join Game.' % (other['name'] or 'The other computer'))

    # --- the joiner looks for games ---
    def _look(self):
        try:
            ident = courier.own_id(self.folder)
            self._choose(lambda known: courier.find(self.secret, our_addresses(), known, self.port, ident=ident))
        except Exception:           # then as if there was no search: at the address we know
            self.say('Looking for games did not work: %s' % traceback.format_exc())
            addresses = all_addresses(settings_of(self.folder))
            if addresses:
                self._start(addresses)
            else:
                self.note(NOTHING_FOUND)

    def _choose(self, find):
        """Until there is a connection: join the only game there is, or let the player choose. Later: follow that game if its address
        changes, and no other. If they click Join Game again, they see the list, but keep what they have until they pick another."""
        chosen, at, asked, shown, clicks = None, [], 0, None, 0
        current = lambda game: bool(at) and (game['address'] in at or bool(chosen) and game.get('id') == chosen)
        while not self.closed:
            if self.clicks > clicks:
                clicks, self.went = self.clicks, False
                self.browsing, shown = bool(at), None
            if (self.linked or time.time() < self.leave_it_until) and not self.browsing:
                time.sleep(0.5)
                continue
            settings = settings_of(self.folder)
            if len(at) > 1 and self.linked and self.reached:
                at = [self.reached]         # one of those we tried
            known = list(dict.fromkeys(at + host_addresses(settings)))
            games = find(known)
            if self.closed or self.linked and not self.browsing:
                continue
            others = [game for game in games if not current(game)]
            if not any(game['paired'] for game in others):
                if self.browsing:           # nothing to choose from, or not any more
                    self._keep(shown is not None)
                    shown = None
                    continue
            elif chosen is None and self.been:
                self.browsing = True        # the host we were with doesn't answer questions, and that is no reason to go elsewhere
            if self.browsing:
                mine = next((game for game in games if current(game)), {'name': ''})
                games = [dict(mine, address=at[0], paired=True, taken=False, current=True)] + others
            paired, goal = [game for game in games if game['paired']], None
            if chosen is not None and not self.browsing:
                there = next((game['address'] for game in paired if game['id'] == chosen), None)
                goal = [there] if there else at if self.linked else all_addresses(settings, at)
            elif len(paired) > 1:           # one we can enter is joined by itself, whatever strangers there are
                seen = [(game['address'], game.get('id'), game.get('name'), game.get('taken')) for game in games]
                if seen != shown:
                    asked, shown = asked + 1, seen
                    self._offer(asked, WHICH, games)
                pick = self._picked(asked)
                if pick is None:            # still thinking. Meanwhile another game may have come or gone
                    continue
                game = next((game for game in games if game['address'] == pick), None)
                if game is None or not game['paired']:      # 'again', or one that needs a code first
                    shown = None
                    if game is not None:
                        self.note(NOT_PAIRED, unpaired=True)
                        self._rest(clicks)
                    continue
                if game.get('current'):
                    chosen, shown = chosen or '', None      # they want this one, even if it can't be asked who it is
                    self._keep(True)
                    continue
                self.browsing, self.been = False, False
                chosen, goal = game['id'], [game['address']]
            elif paired:
                chosen, goal = paired[0]['id'], [paired[0]['address']]
            elif known:
                goal = all_addresses(settings, at)      # it may not answer questions, for example because of a firewall, but still let us in
                if games and not at:
                    self.hint = time.time() + SECONDS_TO_TRY_ALL, NOT_PAIRED
            elif games:
                self.note(NOT_PAIRED, unpaired=True)
            else:
                self.note(NOTHING_FOUND)
            if goal and (goal != at or self.life is None):
                at, self.host_id = goal, chosen or None
                if self.hint is None:
                    self._expect_them()
                self._start(goal)
            self._rest(clicks)

    def _rest(self, clicks):
        for _part in range(8):
            if not self.closed and not self.linked and self.clicks == clicks:
                time.sleep(0.5)

    def _keep(self, say):
        """The list is done with, and we stay where we are."""
        self.browsing = False
        if not self.linked:
            self._expect_them()
        if say:
            self.note(CONNECTED if self.linked else LOOKING)

    def _expect_them(self):
        self.hint = None if self.went else (time.time() + SECONDS_TO_LOOK_FOR_THEM, NOT_FOUND)

    def _offer(self, number, text, games):
        self.hint = None                    # something was found
        self.note(text, ask=number, games=[{'address': game['address'], 'paired': game['paired'], 'name': game.get('name', ''),
                                            'taken': game.get('taken', False), 'current': game.get('current', False)} for game in games])

    def _picked(self, number):
        pick = self.pick
        return pick[1] if pick and pick[0] == number else None

    # --- what the connection says ---
    def _heard(self, life, text):
        self.say(text)
        if life is not self.life:           # one that is being closed
            return
        found = re.match(r'Connected\. \((\S+)\)', text)
        if found and home(found.group(1)):  # it proved it knows our code. Now we can find it, so either may host
            self.reached, self.linked, self.been, self.went = found.group(1), True, True, False
            remember(self.folder, met=True, **{'far_address' if far(self.reached) else 'address': self.reached})
        elif self.browsing:
            self.linked = self.linked and not text.startswith('Disconnected')       # the list stays until they have picked
        elif text == 'Both games are connected.':
            self.hint = None
            self.note(CONNECTED)
        elif text.startswith('The line was gone for a moment'):
            self.hint = None                # they went on, and nobody has to know
        elif text == 'Not let in: wrong code':
            self._not_in(WRONG_CODE, unpaired=True)
        elif text == courier.APP_IS_OFF:
            if not self.several:            # else we may just as well be at home, where nobody needs it
                self._not_in(text + ' It keeps trying.')
        elif text.endswith('has an older Housemates') or text == 'Not let in: not a Housemates courier':
            self._not_in(TOO_OLD)
        elif text.startswith('Disconnected'):
            self.linked = False
            # perhaps for a moment only. The connection tries again by itself, and a new one would be another conversation
            self.leave_it_until = 0.0 if re.search('already playing|has left|has stopped', text) else time.time() + SECONDS_TO_LEAVE_IT
            if self.role == 'join':
                self.went = bool(re.search('has left|has stopped', text))       # the game has told our player already
                self._expect_them()
                if 'already playing' in text:
                    self.hint = None
                    self.note(TAKEN)

    def _not_in(self, why, **more):
        """With several addresses, somebody else may live at one of them, and we get in at the next. So wait a little before saying this."""
        if self.several:
            if self.hint is None or self.hint[1] != why:        # it is said again every round, which must not put it off for ever
                self.hint = time.time() + SECONDS_TO_TRY_ALL, why
        else:
            self.hint = None
            self.note(why, **more)
