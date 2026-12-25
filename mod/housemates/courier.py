"""Carries Housemates messages between two computers on the same home network, or on one made by an app such as Tailscale.

It runs on threads of its own inside the game, see line.py. Both computers need the same code in Housemates/code.txt.
Nothing received is ever run or unpickled; it is only written to a file for the game.
"""
import collections
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import secrets
import select
import socket
import struct
import sys
import threading
import time

from housemates import spool

PORT = 7655
HELLO = b'HOUSEMATES4'
OLD_HELLOS = b'HOUSEMATES1', b'HOUSEMATES2', b'HOUSEMATES3'      # early ones
OLD_TEXT = 'the other computer has an older Housemates'
# how often to look for news from the game: while it says a lot, while both only stay in touch, and before both are there
POLL_SECONDS, CALM_POLL_SECONDS, IDLE_POLL_SECONDS = 0.002, 0.01, 0.02
BUSY_SECONDS = 1.0
BREATH = 0.0 if os.name == 'nt' else 0.0003      # Windows rounds up, to as much as 15 ms
LEAST_BREATH, LONGEST_BREATH = 0.0003, 0.003
KEEPALIVE_SECONDS = 1.0
# Both sides say something twice a second, but a game that is loading holds up its threads. Only the joiner can call again, so it gives up first
QUIET_SECONDS, SILENCE_SECONDS = 6.0, 8.0
SECONDS_HELD_UP = 1.0
SECONDS_NOT_WORTH_SAYING = 8.0      # a line that is back by then was never down, as far as the games know
SECONDS_IN_A_HURRY = 12.0           # after a break the joiner tries again at once, later only now and then
SECONDS_BETWEEN_PINGS, SECONDS_BETWEEN_DELAYS, SLOW_MS = 0.5, 10.0, 120
HANDSHAKE_SECONDS = 5.0
ASKING_EACH, ASKING_ALL = 3, 24     # how many may be saying who they are at once
ENOUGH_QUEUED = 8 * 1024 * 1024     # read no more from the game until some of this has left
TAKEN = b'\x02'                     # instead of a message: someone else is playing here already
DISK_TEXT = 'this computer can not write to its disk'
TAKEN_TEXT = 'someone else is already playing in that game'
SECONDS_BETWEEN_KNOCKS, SECONDS_WHEN_TAKEN, SECONDS_WITHOUT_DISK = 1, 5, 5
SECONDS_SEAT_HELD = 180             # for a joiner whose network failed or whose game restarts. Who says goodbye gives it away at once
SECONDS_HELD_FOR_OLDER = 60
CLOSING, BYE = b'{"t": "closing"', b'{"t": "bye"'      # what the game says at the end
GOODBYE = b'\x03'                   # they have closed the game, picked another one or play alone. The host only hears it from who says who they are
GONE = b'\x07'                      # our helper stops, so there is no use in waiting for it
LEAVING = b'\x09'                   # their player has closed the lot. If the line ends before the next word, they have closed the game
PING, PONG = b'\x04', b'\x05'       # with our clock, and how much has arrived. The answer only has the clock
WHERE, THERE = b'\x06', b'\x08'     # which conversation we were in and how much has arrived: the joiner, then the host
AT_ONCE = 1024 * 1024               # not more than this from the game in one go, or a big world would all be in memory
ENOUGH_KEPT = 24 * 1024 * 1024      # read no more from the game until the other side has got some of this
SECONDS_TO_LEAVE = 1.5
ASK, ANSWER = b'HMASK1', b'HMHERE1'
ASK_BYTES = 512                     # an answer is never longer, so nobody can use us to flood someone else
ANSWERS_A_SECOND = 40
MOST_STRANGERS = 5


class Stopped(Exception):
    """The player has chosen something else."""


class Life(object):
    """One connection, from the click until the player chooses something else. say: gets each line about how it goes."""

    def __init__(self, say):
        self.say, self.leaving, self.farewell, self.sockets = say, threading.Event(), threading.Event(), []
        self.idle, self.ear, self.mouth = True, None, None
        try:
            self.ear, self.mouth = socket.socketpair()
            self.ear.setblocking(False), self.mouth.setblocking(False)
        except OSError:
            pass            # then what our game says waits for the next look, a few milliseconds

    def poke(self):
        """Our game has said something: look at once."""
        self.idle = False
        try:
            if self.mouth is not None:
                self.mouth.send(b'.')
        except OSError:
            pass            # there are enough of them waiting

    def breathe(self, said):
        """Called on the game's own thread in each of its turns. Python lets only one thread run, and the game keeps it for nearly all of
        the time, so ours would get one step done in each turn. This gives them the time for a whole message, but never much."""
        if said:
            self.poke()
        now = began = time.perf_counter()
        while now - began < LEAST_BREATH or not self.idle and now - began < LONGEST_BREATH:
            time.sleep(BREATH)
            now = time.perf_counter()

    def wait(self, seconds):
        if self.leaving.wait(seconds):
            raise Stopped()

    def stop(self, bye=False):
        """bye: they won't be back in a moment."""
        if bye:
            self.farewell.set()
        self.leaving.set()

    def close(self):
        for sock in self.sockets + [end for end in (self.ear, self.mouth) if end is not None]:
            sock.close()


class Refused(Exception):
    pass


# Apps that make one network of computers in different homes, and the addresses they give out: Tailscale, Hamachi, Radmin VPN.
FAR = tuple(ipaddress.ip_network(network) for network in ('100.64.0.0/10', '25.0.0.0/8', '26.0.0.0/8'))


APP_IS_OFF = 'The app that connects your homes, such as Tailscale, is not running on this computer, or not connected.'


def our_end(address):
    """Which of our own addresses leads to that one. Nothing is sent to find out."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((address, 9))
        return probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()


def is_home_address(address):
    """One on our own network. Hamachi and Radmin use addresses that are somebody's on the internet, so those only count if we have one
    of the same kind, which means that the app is running here."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.is_private or ip.is_loopback:
        return True
    network = next((network for network in FAR if ip.version == 4 and ip in network), None)
    ours = our_end(address) if network is not None else None
    return ours is not None and ipaddress.ip_address(ours) in network


# --- who is who ------------------------------------------------------------------------
# An address changes with the network, so every computer also says who it is: in the 16 bytes that only have to be different
# each time. To those who don't know the code, and to an older Housemates, they are as random as before.
def who_is(ident):
    """The short form of the random id in settings.json."""
    return hashlib.sha256(b'who' + ident.encode()).digest()[:7].hex() if ident else None


def signed_nonce(code, ident):
    if not ident:
        return secrets.token_bytes(16)
    fresh, name = secrets.token_bytes(7), bytes.fromhex(who_is(ident))
    plain = name + _sealed(code, b'tag', fresh, name)[:2]
    return fresh + bytes(a ^ b for a, b in zip(plain, _sealed(code, b'who', fresh)))


def signed_by(code, nonce):
    """Who made this nonce, or None if they didn't say. Not to be believed before they have proved that they know the code."""
    fresh = nonce[:7]
    plain = bytes(a ^ b for a, b in zip(nonce[7:16], _sealed(code, b'who', fresh)))
    return plain[:7].hex() if hmac.compare_digest(plain[7:], _sealed(code, b'tag', fresh, plain[:7])[:2]) else None


def own_id(folder):
    return str(read_json(os.path.join(folder, 'settings.json')).get('id') or '')[:40]


def hurry(sock):
    """Ask Wi-Fi to send this before downloads and the like. Where that isn't known, it does no harm."""
    for level, option, value in ((socket.IPPROTO_IP, socket.IP_TOS, 0xB8), (socket.SOL_SOCKET, 0x1116, 8 if sys.platform == 'darwin' else None)):
        try:
            if value is not None:
                sock.setsockopt(level, option, value)
        except (OSError, AttributeError):
            pass


class Channel(object):
    """A connection where each side has proved it knows the code, and every frame is encrypted and signed."""

    life = None         # set while it carries messages

    def __init__(self, sock, role, code, ident=None):
        self.sock, self.out, self.buffer, self.early = sock, bytearray(), bytearray(), []
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        hurry(sock)
        deadline = time.time() + HANDSHAKE_SECONDS      # for all of it, however slowly it trickles in
        mine = signed_nonce(code, ident)
        self.out += HELLO + mine
        theirs = self._exactly(len(HELLO) + 16, deadline)
        if theirs[:len(HELLO)] != HELLO:
            # a host only believes that from somebody who knows the code, or strangers could make it say things during play
            old = theirs[:len(HELLO)] in OLD_HELLOS and (role == 'join' or signed_by(code, theirs[len(HELLO):]) is not None)
            raise Refused(OLD_TEXT if old else 'not a Housemates courier')
        theirs = theirs[len(HELLO):]
        nonces = mine + theirs if role == 'host' else theirs + mine
        other = 'join' if role == 'host' else 'host'
        self.out_key = hmac.new(code, b'from ' + role.encode() + nonces, hashlib.sha256).digest()
        self.in_key = hmac.new(code, b'from ' + other.encode() + nonces, hashlib.sha256).digest()
        self.out_seal = hmac.new(code, b'seal ' + role.encode() + nonces, hashlib.sha256).digest()
        self.in_seal = hmac.new(code, b'seal ' + other.encode() + nonces, hashlib.sha256).digest()
        self.out += hmac.new(self.out_key, b'proof', hashlib.sha256).digest()
        proof = hmac.new(self.in_key, b'proof', hashlib.sha256).digest()
        if not hmac.compare_digest(self._exactly(32, deadline), proof):
            raise Refused('wrong code')
        self.who = signed_by(code, theirs)
        self.out_count, self.in_count, self.last_heard, self.last_sent = 0, 0, time.time(), 0.0

    def _exchange(self, wait):
        """Send what the other side has room for and take what it has for us. Never waits for one to do the other."""
        life = self.life if wait else None
        ear = [life.ear] if life is not None and life.ear is not None else []
        if life is not None:
            life.idle = True
        readable, writable, _ = select.select([self.sock] + ear, [self.sock] if self.out else [], [], wait)
        if life is not None:
            life.idle = False
        if ear and ear[0] in readable:
            readable.remove(ear[0])
            try:
                ear[0].recv(4096)
            except OSError:
                pass
        if writable:
            try:
                del self.out[:self.sock.send(bytes(self.out[:1 << 18]))]
            except BlockingIOError:
                pass
        if readable:
            try:
                piece = self.sock.recv(1 << 18)
            except BlockingIOError:
                return
            if not piece:
                raise Refused('the other side hung up')
            self.buffer += piece
            self.last_heard = time.time()

    def _exactly(self, count, deadline):
        while len(self.buffer) < count or self.out:
            left = deadline - time.time()
            if left <= 0:
                raise Refused('the line was too slow to say who it is, it can try again')
            self._exchange(left)
        data = bytes(self.buffer[:count])
        del self.buffer[:count]
        return data

    @staticmethod
    def _seal(key, count, data):
        """Encrypt, or decrypt, which is the same. The keys are new for each connection and each way, and the number is new for each
        frame, so nothing is ever hidden behind the same stream twice."""
        stream = hashlib.shake_256(key + struct.pack('>Q', count)).digest(len(data))
        return (int.from_bytes(data, 'big') ^ int.from_bytes(stream, 'big')).to_bytes(len(data), 'big')

    def _sign(self, key, count, payload):
        return hmac.new(key, struct.pack('>Q', count) + payload, hashlib.sha256).digest()

    def send(self, payload):
        """Queue a message. It leaves right away if there is room."""
        payload = self._seal(self.out_seal, self.out_count, payload)
        self.out += struct.pack('>I', len(payload)) + self._sign(self.out_key, self.out_count, payload) + payload
        self.out_count += 1
        self.last_sent = time.time()
        self._exchange(0)

    def receive(self, wait):
        """Messages that arrived within `wait` seconds. Empty ones are keepalives and are dropped."""
        gone, early, self.early = None, self.early, []
        try:
            self._exchange(0 if early else wait)
        except Refused as e:
            gone = e            # but what was said before that still counts
        out, at = early, 0
        while len(self.buffer) - at >= 36:
            length = struct.unpack_from('>I', self.buffer, at)[0]
            if length > spool.MAX_FRAME:
                raise Refused('message too big')
            if len(self.buffer) - at < 36 + length:
                break
            signature, payload = bytes(self.buffer[at + 4:at + 36]), bytes(self.buffer[at + 36:at + 36 + length])
            if not hmac.compare_digest(signature, self._sign(self.in_key, self.in_count, payload)):
                raise Refused('bad signature')
            payload = self._seal(self.in_seal, self.in_count, payload)
            self.in_count += 1
            at += 36 + length
            if payload:
                out.append(payload)
        del self.buffer[:at]
        if gone is not None and not out:
            raise gone
        return out


# --- finding games on the home network -------------------------------------------------
# A joiner asks everybody on the network. A host answers only the one who asked, and says who it is only to those who have
# proved that they know the code. To all others it is "a game", without any name.
def _sealed(code, what, *parts):
    return hmac.new(code, what + b''.join(parts), hashlib.sha256).digest()


def _masked(code, nonces, data):
    stream = b''.join(_sealed(code, b'name', nonces, bytes([i])) for i in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, stream))


def question(code, nonce):
    return (ASK + nonce + _sealed(code, b'ask', nonce)).ljust(ASK_BYTES, b'\0')


def answer(code, asked, about):
    """What to send back, or None if this was no question. about: a dict, only for those who know the code."""
    if len(asked) != ASK_BYTES or asked[:len(ASK)] != ASK:
        return None
    nonce, proof = asked[len(ASK):len(ASK) + 16], asked[len(ASK) + 16:len(ASK) + 48]
    if not hmac.compare_digest(proof, _sealed(code, b'ask', nonce)):
        return ANSWER + nonce + b'\0'
    mine = secrets.token_bytes(16)
    body = ANSWER + nonce + b'\1' + mine + _masked(code, nonce + mine, json.dumps(about, ensure_ascii=False).encode('utf-8', 'replace'))
    body += _sealed(code, b'here', body)
    return body if len(body) <= ASK_BYTES else ANSWER + nonce + b'\0'


def understand(code, nonce, data):
    """The game that answered, or None if this is no answer to our question."""
    start = len(ANSWER) + 16
    if data[:start] != ANSWER + nonce or len(data) <= start:
        return None
    if data[start:] == b'\0':
        return {'paired': False}
    body, seal = data[:-32], data[-32:]
    if data[start:start + 1] != b'\1' or len(body) < start + 17 or not hmac.compare_digest(seal, _sealed(code, b'here', body)):
        return None
    try:
        about = json.loads(_masked(code, nonce + body[start + 1:start + 17], body[start + 17:]).decode())
        game = {'paired': True, 'id': str(about['id'])[:40], 'name': str(about['name'])[:60], 'taken': about.get('taken') is True}
        if isinstance(about.get('at'), str) and is_home_address(about['at']):
            game['at'] = about['at']
        return game
    except (ValueError, KeyError, TypeError):
        return None


def read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def answer_questions(life, folder, code, door, port, name):
    """The host's end: tell those who look for games that there is one. Playing works without this, with a known address."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if os.name != 'nt':
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('', port))
    except OSError as e:
        life.say('This game can\'t be found by itself (%s), only at its address.' % e.strerror)
        sock.close()
        return
    life.sockets.append(sock)

    def serve():
        second, count = 0, 0
        while not life.leaving.is_set():
            try:
                asked, peer = sock.recvfrom(2048)
                if len(asked) != ASK_BYTES or asked[:len(ASK)] != ASK or not is_home_address(peer[0]):
                    continue        # noise, which must not use up the answers for this second
                now = int(time.time())
                second, count = now, count + 1 if now == second else 1
                if count > ANSWERS_A_SECOND:
                    continue
                about = {'id': own_id(folder),
                         'name': str(name() or '')[:60],
                         'taken': door.taken_by(peer[0], signed_by(code, asked[len(ASK):len(ASK) + 16])),
                         'at': door.for_whom(peer[0])}     # with Wi-Fi and a cable we answer on both, but let in only here
                data = answer(code, asked, about)
                if data is not None:
                    sock.sendto(data, peer)
            except OSError:         # Windows also reports here that an earlier answer did not arrive
                time.sleep(0.05)
    threading.Thread(target=serve, daemon=True).start()


def find(code, ours, known=None, port=PORT, seconds=2.0, ident=None):
    """The games that answer: [{'paired', 'address'} and for paired ones 'id', 'name', 'taken']. ours: this computer's addresses.
    known: where to ask as well, one address or several."""
    nonce, sockets, found, strangers = signed_nonce(code, ident), [], {}, {}
    known = [known] if isinstance(known, str) else list(known or ())
    try:
        for place in ours:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sockets.append(sock)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind((place, 0))
                sock.setblocking(False)
            except OSError:
                sockets.pop().close()
        end, next_ask = time.time() + seconds, 0.0
        while sockets and time.time() < end:
            if time.time() >= next_ask:
                next_ask = time.time() + 0.6
                for sock in sockets:
                    around = sock.getsockname()[0].rsplit('.', 1)[0] + '.255'
                    for target in ['255.255.255.255', around] + known:
                        try:
                            sock.sendto(question(code, nonce), (target, port))
                        except OSError:
                            pass            # a network without a way to ask everybody
            for sock in select.select(sockets, [], [], 0.1)[0]:
                try:
                    data, peer = sock.recvfrom(2048)
                except OSError:
                    continue
                game = understand(code, nonce, data)
                if game is not None and is_home_address(peer[0]) and (peer[0] not in ours or peer[0] in known):
                    # a computer with two addresses is one game
                    at = game.pop('at', None)
                    if not game['paired'] and len(strangers) >= MOST_STRANGERS:
                        continue
                    (found if game['paired'] else strangers).setdefault(game['id'] if game.get('id') else peer[0],
                        dict(game, address=at if at is not None and at not in ours else peer[0]))
    finally:
        for sock in sockets:
            sock.close()
    return sorted(list(found.values()) + list(strangers.values()), key=lambda game: (not game['paired'], game.get('name', ''), game['address']))


class Door(object):
    """The host's end. Everyone who connects says who they are on their own thread, so nobody can hold up the rest."""

    def __init__(self, life, listeners, code, ident=None):
        self.life, self.listeners, self.code, self.ident, self.goodbye = life, listeners, code, ident, False
        self.entered, self.asking, self.lock = queue.Queue(), collections.Counter(), threading.Lock()
        self.playing = None         # (address, who) of the one who plays with us
        self.held = None, 0.0       # whose seat is kept, and until when
        self.addresses = [one.getsockname()[0] for one in self.listeners]
        self.address = self.addresses[0] if self.addresses else None
        for one in self.listeners:
            threading.Thread(target=self._accept, args=(one,), daemon=True).start()

    def for_whom(self, address):
        """Where that one can come in: the door on their network, or else the first."""
        ours = our_end(address)
        return ours if ours in self.addresses else self.address

    def _accept(self, listener):
        while not self.life.leaving.is_set():
            try:
                sock, peer = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                time.sleep(0.1)
                continue
            with self.lock:
                welcome = is_home_address(peer[0]) and \
                    self.asking[peer[0]] < ASKING_EACH and sum(self.asking.values()) < ASKING_ALL
                if welcome:
                    self.asking[peer[0]] += 1
            if welcome:
                threading.Thread(target=self._ask, args=(sock, peer[0]), daemon=True).start()
            else:
                sock.close()

    def _ask(self, sock, address):
        try:
            channel = Channel(sock, 'host', self.code, self.ident)
            if self.taken_by(address, channel.who):      # one joiner must not throw out another. Their own old connection may be dead
                channel.send(TAKEN)
                end = time.time() + 2       # hanging up at once could overtake it
                while time.time() < end:
                    channel.receive(0.2)
                sock.close()
            else:
                self.entered.put(channel)
        except (Refused, OSError) as e:
            self.life.say('Turned away %s: %s' % (address, e))
            sock.close()
        finally:
            with self.lock:
                self.asking[address] -= 1
                self.asking += collections.Counter()    # drops the zeros

    def taken_by(self, address, who=None):
        """Is somebody else playing with us, or away for a moment? The same computer may come back from another address."""
        seat = self.playing or (self.held[0] if time.time() < self.held[1] else None)
        if seat is None:
            return False
        return who != seat[1] if who and seat[1] else address != seat[0]

    def hold(self):
        """Whoever played with us is gone without a goodbye, so they may be back soon. An older Housemates doesn't say who it is.
        If its address changes, it has to wait like anybody else, so not for as long."""
        self.held = self.playing, time.time() + (SECONDS_SEAT_HELD if self.playing[1] else SECONDS_HELD_FOR_OLDER)

    def waiting(self):
        return not self.entered.empty()

    def next(self):
        """The newest one who knows the code: whoever connects again has lost the connection from before."""
        while True:
            try:
                channel = self.entered.get(timeout=0.2)
            except queue.Empty:
                if self.life.leaving.is_set():
                    raise Stopped()
                continue
            while self.waiting():
                channel.sock.close()
                channel = self.entered.get()
            return channel


class Game(object):
    """The courier's end of the message files. Follows the game when it restarts, and picks a running one up again."""

    def __init__(self, folder, say):
        self.folder, self.session, self.say = folder, None, say
        self.reader = self.writer = None
        self.left = False           # its player has closed the lot, and not to travel. If the game ends now, it didn't crash

    def follow(self):
        """True when a new game session was picked up."""
        try:
            with open(os.path.join(self.folder, 'current.json')) as f:
                session = json.load(f)['session']
        except (OSError, ValueError, KeyError):
            return False
        if session == self.session or os.path.basename(session) != session:
            return False
        base = os.path.join(self.folder, session)
        if not os.path.isdir(os.path.join(base, 'to-game')):
            return False
        self.session = session
        self.reader = spool.Reader(os.path.join(base, 'from-game'))
        self.reader.read()      # said to an earlier courier, so out of date
        self.writer = spool.Writer(os.path.join(base, 'to-game'))
        return True

    def close(self):
        """The next connection opens the message files anew, and Windows can't delete one that is still open here."""
        for end in (self.reader, self.writer):
            if end is not None and end.file is not None:
                end.file.close()
        self.reader = self.writer = None

    def tell(self, **message):
        try:
            if self.writer:
                self.writer.write(spool.HELPER + json.dumps(message).encode())
        except OSError as e:
            self.say('Our game could not be told: %s' % e.strerror)


class Flow(object):
    """What the two games say to each other, across short breaks of the line. Each side numbers what it has sent and keeps it until the
    other one has it. If they meet again soon, they go on from there, and the games never hear of it."""

    def __init__(self, game):
        self.game, self.lock = game, threading.RLock()
        self.id, self.got, self.told = None, 0, False
        self.sent, self.first, self.bytes = collections.deque(), 0, 0       # first: the number of the oldest one we still have
        self.timer, self.delays, self.next_note, self.slow = None, collections.deque(maxlen=60), 0.0, False

    def begin(self, ident):
        """A new conversation. Nothing from before counts."""
        self.over()
        self.id, self.got, self.first, self.bytes = ident, 0, 0, 0
        self.sent.clear()

    def over(self, **why):
        """The games hear that the line is down."""
        with self.lock:
            if self.timer is not None:
                self.timer.cancel()
            told, self.told, self.timer, self.id = self.told, False, None, None
            if told:
                self.game.tell(t='link', up=False, **why)

    def broken(self):
        """Perhaps only for a moment, so wait before saying so."""
        with self.lock:
            if self.told and self.timer is None:
                self.timer = threading.Timer(SECONDS_NOT_WORTH_SAYING, self._too_long)
                self.timer.daemon = True
                self.timer.start()

    def _too_long(self):
        with self.lock:
            if self.timer is not None:
                self.game.say('The line did not come back in time.')
                self.over()

    def resume(self, ident, theirs):
        """True if the other side means the conversation we were in, and nothing of it is lost. theirs: how much of ours has arrived."""
        with self.lock:
            if ident != self.id or self.id is None or not self.told or not self.first <= theirs <= self.first + len(self.sent):
                return False
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            self.arrived(theirs)
            return True

    def keep(self, payload):
        self.sent.append(payload)
        self.bytes += len(payload)

    def arrived(self, count):
        while self.sent and self.first < count:
            self.bytes -= len(self.sent.popleft())
            self.first += 1

    def measured(self, seconds, now):
        """How long a message takes there and back. Our game can show it, and the log has it when it gets better or worse."""
        self.delays.append(seconds * 1000)
        if now < self.next_note or len(self.delays) < 5:
            return
        self.next_note = now + SECONDS_BETWEEN_DELAYS
        times = sorted(self.delays)
        usual, worst = times[len(times) // 2], times[-1]
        if self.told:
            self.game.tell(t='delay', ms=round(usual, 1), worst=round(worst, 1))
        slow = usual > SLOW_MS
        if slow != self.slow or len(times) < 25:
            self.slow = slow
            self.game.say('Delay there and back: %.0f ms, at worst %.0f%s' % (usual, worst, '. That is slow' if slow else ''))


def agree(channel, flow, door):
    """Whether we go on where we were. The joiner says what it has, and the host decides."""
    def said(kind):
        end = time.time() + HANDSHAKE_SECONDS
        while time.time() < end:
            if door is not None and door.waiting():
                raise Refused('the other computer connected again')
            heard = channel.receive(0.1)
            for number, payload in enumerate(heard):
                if payload[:1] == kind and len(payload) == 25:
                    channel.early = heard[number + 1:]      # what came right behind it still counts
                    return payload[1:17], struct.unpack('>Q', payload[17:])[0]
                if payload == TAKEN:
                    raise Refused(TAKEN_TEXT)
        raise Refused('the line was too slow to agree where we were')
    nothing = bytes(16)
    if door is None:
        channel.send(WHERE + (flow.id or nothing) + struct.pack('>Q', flow.got))
        ident, theirs = said(THERE)
        goes_on = flow.resume(ident, theirs)
        if not goes_on:
            flow.begin(ident)
    else:
        ident, theirs = said(WHERE)
        goes_on = flow.resume(ident, theirs)
        if not goes_on:
            flow.begin(secrets.token_bytes(16))
        channel.send(THERE + flow.id + struct.pack('>Q', flow.got))
    if goes_on:
        flow.game.say('The line was gone for a moment. Nothing was lost.')
        for payload in list(flow.sent):
            channel.send(payload)
    return goes_on


def carry(life, channel, game, door=None, host=None, flow=None):
    """Move messages both ways until the connection drops."""
    flow = flow if flow is not None else Flow(game)
    channel.life = life
    ready, theirs, next_look, next_ping, busy, going, turn = False, False, 0.0, 0.0, 0.0, False, time.time()

    def both_here():
        game.tell(t='link', up=True, **({'host': channel.who or who_is(host)} if door is None and (channel.who or host) else
                                        {'who': channel.who} if channel.who else {}))
        flow.told = True
        life.say('Both games are connected.')
    try:
        if game.follow():
            flow.told = False   # our game was started again, so it is not in the middle of anything
            flow.over()
        if not agree(channel, flow, door) and game.reader:
            game.reader.read()   # said while nobody was connected
        theirs = flow.told
        while True:
            if life.leaving.is_set():
                if door is None and channel.who:
                    goodbye = life.farewell.is_set() or game.left
                    channel.send(GOODBYE if goodbye else GONE)
                    if goodbye:
                        life.say('This game was closed, and the other player knows.')
                else:
                    if door is not None and (life.farewell.is_set() or game.left):
                        channel.send(GOODBYE)       # an early joiner takes no notice of this, only of what comes next
                    channel.send(GONE)
                for _try in range(20):
                    if channel.out:
                        channel.receive(0.02)
                raise Stopped()
            now = time.time()
            if now - turn > SECONDS_HELD_UP:    # our own game did not let us listen, so this says nothing about them
                life.say('Our game was busy for %.1f seconds.' % (now - turn))
                channel.last_heard = now
            turn = now
            if now >= next_look:
                next_look = now + 0.5
                if door is not None and door.waiting():
                    raise Refused('the other computer connected again')
                if game.follow():
                    flow.told = False
                if (game.session is not None) != ready or not channel.out and now - channel.last_sent > KEEPALIVE_SECONDS:
                    ready = game.session is not None
                    channel.send(b'\x01' if ready else b'\x00')
            if now >= next_ping:
                next_ping = now + SECONDS_BETWEEN_PINGS
                channel.send(PING + struct.pack('>dQ', time.perf_counter(), flow.got))
            if theirs and ready and not flow.told:
                both_here()
            if game.reader and len(channel.out) < ENOUGH_QUEUED and flow.bytes < ENOUGH_KEPT:
                fresh = []
                for payload in game.reader.read(AT_ONCE):
                    if payload[:1] == b'{':         # the last thing our game says is whether its player has left on purpose
                        game.left = payload.startswith((CLOSING, BYE))
                        if payload.startswith(CLOSING):
                            fresh.append(LEAVING)       # in its turn: what was said before it must not come after it
                            continue        # that is between it and us
                    if flow.told:
                        busy = now + BUSY_SECONDS
                        flow.keep(payload)      # all of them before the first is sent, because sending may fail
                        fresh.append(payload)
                for payload in fresh:
                    channel.send(payload)
            for payload in channel.receive(IDLE_POLL_SECONDS if not flow.told else POLL_SECONDS if now < busy else CALM_POLL_SECONDS):
                kind = payload[:1]
                if payload == TAKEN and door is None:
                    raise Refused(TAKEN_TEXT)
                if payload == GOODBYE:
                    if door is not None:
                        door.goodbye = True
                    raise Refused('the other player has left')
                if payload == GONE:
                    flow.over()
                    raise Refused('the other side has stopped')
                if payload == LEAVING:
                    going = True
                elif payload in (b'\x00', b'\x01'):
                    theirs = payload == b'\x01'
                    if theirs and ready and not flow.told:
                        both_here()     # now, because what they say first may be right behind it
                elif kind == PING and len(payload) == 17:
                    flow.arrived(struct.unpack('>Q', payload[9:])[0])
                    channel.send(PONG + payload[1:9])
                elif kind == PONG and len(payload) == 9:
                    flow.measured(time.perf_counter() - struct.unpack('>d', payload[1:])[0], now)
                elif kind in (b'{', b'S', b'F', spool.PRIVATE):
                    busy, going = now + BUSY_SECONDS, False
                    if game.writer and flow.told:
                        try:
                            game.writer.write(payload)
                        except OSError as e:        # it can't be made up for by calling again
                            flow.over()
                            raise Refused('%s (%s)' % (DISK_TEXT, e.strerror))
                    flow.got += 1
            if now - channel.last_heard > (QUIET_SECONDS if door is None else SILENCE_SECONDS):
                raise Refused('the other side went quiet')
    except (Refused, OSError) as e:
        if going and (isinstance(e, OSError) or str(e) == 'the other side hung up'):
            if door is not None:
                door.goodbye = True
            flow.over(left=True)
            raise Refused('the other player has left')
        if isinstance(e, OSError):
            flow.broken()
            raise
        if str(e) in (TAKEN_TEXT, 'the other player has left'):
            flow.over(**({} if str(e) == TAKEN_TEXT else {'left': True}))
        else:
            flow.broken()
        raise
    except Stopped:
        flow.over(ours=True)
        raise
    finally:
        channel.life, life.idle = None, True


def open_door(life, addresses, port, code, ident=None):
    """addresses: our own, one or more. The first one has to work."""
    listeners = []
    for place in addresses:
        listener = socket.socket()
        if os.name != 'nt':
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((place, port))
        except OSError as e:
            listener.close()
            if listeners:
                life.say('Not reachable at %s (%s).' % (place, e.strerror))
                continue
            raise Refused('Could not start (%s). Another program may be using port %d.' % (e.strerror, port))
        listener.settimeout(0.5)        # so it sees when it has to stop
        listener.listen(16)
        listeners.append(listener)
        life.sockets.append(listener)
    if not listeners:
        raise Refused('No address to be reached at.')         # never at all of them
    return Door(life, listeners, code, ident)


def knock(life, places, port, code, ident=None):
    """Joiner: keep trying until the host lets us in, at each of these addresses in turn."""
    said, turn, began = None, 0, time.time()
    while True:
        address, turn = places[turn % len(places)], turn + 1
        trouble, sock = None, None
        if not is_home_address(address):
            trouble = APP_IS_OFF
        else:
            try:
                sock = socket.create_connection((address, port), timeout=1 if time.time() - began < SECONDS_IN_A_HURRY else 3)
                return Channel(sock, 'join', code, ident)
            except Refused as e:
                trouble = 'Not let in: %s' % e
            except OSError:
                pass
            if sock is not None:
                sock.close()
        if trouble and trouble != said:
            life.say(trouble)
            said = trouble
        life.wait(0.2 if time.time() - began < SECONDS_IN_A_HURRY else 1)


def run(life, role, addresses, folder, code, ident=None, host_id=None, port=PORT, name=lambda: ''):
    """Until life.stop(). addresses: where to listen (host), or where to try (join)."""
    game = Game(folder, life.say)
    flow = Flow(game)
    try:
        door = open_door(life, addresses, port, code, ident) if role == 'host' else None
        if door:
            answer_questions(life, folder, code, door, port, name)
        life.say('Waiting for the other computer...')
        while True:
            channel = door.next() if door else knock(life, addresses, port, code, ident)
            pause = SECONDS_BETWEEN_KNOCKS
            try:
                peer = channel.sock.getpeername()[0]
                life.say('Connected. (%s)' % peer)
                if door:
                    door.playing, door.held, door.goodbye = (peer, channel.who), (None, 0.0), False
                carry(life, channel, game, door, host_id, flow)
            except (Refused, OSError) as e:
                if door and door.playing and not door.goodbye:
                    door.hold()
                life.say('Disconnected: %s' % e)
                if str(e) == TAKEN_TEXT:
                    pause = SECONDS_WHEN_TAKEN
                elif str(e).startswith(DISK_TEXT):
                    life.wait(SECONDS_WITHOUT_DISK)
            finally:
                channel.sock.close()
                if door:
                    door.playing = None
            if not door:
                life.wait(pause if flow.timer is None else 0.05)
    except Stopped:
        pass
    finally:
        flow.over(ours=True)        # if that was during a break, our game still thinks they are there
        life.close()
        game.close()
