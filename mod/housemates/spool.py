"""Message files between the game and its connection, which runs on another thread, see courier.py.

Each direction is a folder of numbered part files, so nothing is lost if one of them is slow or starts again. One side only appends, the other only reads. A writer finishes a
part before it creates the next one, so once the next part exists the reader
can empty this one, delete it and move on. A writer that starts again always
opens a new part, so half a message left by a crash is dropped, not misread.
A message is a 4-byte length and that many bytes. What the players say to each other
gets a part that is finished right away, so it is gone once it has been read.
"""
import json
import os
import re
import struct
import time

SEGMENT_BYTES = 8 * 1024 * 1024
MAX_FRAME = 16 * 1024 * 1024
PRIVATE = b'C'       # what a player says to the other one
HELPER = b'H'        # from our own courier. It never lets one of these through from the other computer
HELPER_ONLY = ('link', 'delay')     # ... and nothing from there may pass for what only it can know
PROTOCOL = 8        # goes up when both computers have to be updated together
_LENGTH = struct.Struct('>I')
_SESSION, _PART = re.compile(r'session-\d+-\d+\Z'), re.compile(r'part-\d{8}\.bin\Z')
_LINK = 0x400       # Windows marks folder links like this. Python 3.7 has no other way to tell


def parse(raw):
    """JSON from the other computer. A number with millions of digits would keep the game busy for minutes, and nothing we send has one
    that is no number at all."""
    return json.loads(raw.decode('utf-8'), parse_int=lambda digits: int(digits) if len(digits) < 40 else 0, parse_constant=lambda _name: None)


def of_the_other(raw):
    message = parse(raw)
    if isinstance(message, dict) and message.get('t') in HELPER_ONLY:
        raise ValueError('only our own helper says that')
    return message


def _segment(folder, number):
    return os.path.join(folder, 'part-%08d.bin' % number)


def _numbers(folder):
    return sorted(int(name[5:13]) for name in os.listdir(folder)
                  if name.startswith('part-') and name.endswith('.bin') and name[5:13].isdigit())


def _removed(path):
    try:
        os.remove(path)
    except OSError:
        return not os.path.exists(path)
    return True


def _real_folder(path):
    try:
        return os.path.isdir(path) and not os.path.islink(path) and \
            not getattr(os.lstat(path), 'st_file_attributes', 0) & _LINK
    except OSError:
        return False


def clear_old_sessions(folder, keep):
    """Message files from earlier times the game ran. Only those, by name: anything else stays, and its folder too."""
    for session in os.listdir(folder):
        base = os.path.join(folder, session)
        if session == keep or not _SESSION.match(session) or not _real_folder(base):
            continue
        for place in (os.path.join(base, 'from-game'), os.path.join(base, 'to-game'), base):
            if not _real_folder(place):
                continue
            try:
                for name in os.listdir(place) if place != base else ():
                    path = os.path.join(place, name)
                    if _PART.match(name) and os.path.isfile(path) and not os.path.islink(path):
                        os.remove(path)
                os.rmdir(place)     # refuses unless it is empty
            except OSError:
                pass                # still in use, or not empty


class Writer(object):
    def __init__(self, folder):
        if not os.path.isdir(folder):
            os.makedirs(folder)
        self.folder, self.number, self.file, self.broken, self.count = folder, max(_numbers(folder) or [0]), None, False, 0
        self._next_part()

    def _next_part(self):
        self.broken = True          # until there is one. Numbers may not skip, or the reader waits for ever
        if self.file is not None:
            self.file.close()
        self.file = open(_segment(self.folder, self.number + 1), 'ab', buffering=0)
        self.number, self.size, self.broken = self.number + 1, 0, False

    def write(self, payload):
        if not payload or len(payload) > MAX_FRAME:
            raise ValueError('message of %d bytes' % len(payload))
        self.count += 1
        if self.broken:
            self._next_part()       # the reader drops the half message at the end of the one before
        left = memoryview(_LENGTH.pack(len(payload)) + payload)
        self.size += len(left)
        try:
            while left:
                left = left[self.file.write(left):]
        except OSError:
            self.broken = True
            raise
        if self.size >= SEGMENT_BYTES or payload[:1] == PRIVATE:
            self._next_part()


class Reader(object):
    def __init__(self, folder):
        self.folder, self.number, self.file, self.buffer = folder, None, None, b''
        self.damaged = False        # this part makes no sense from here on, so wait for the next one
        self.undeleted = []         # read, but Windows wouldn't let go of them yet

    def read(self, most=None):
        """Every complete message that has arrived, or those in the next `most` bytes. The rest stays where it is."""
        out = []
        if self.undeleted:
            self.undeleted = [path for path in self.undeleted if not _removed(path)]
        while True:
            if self.file is None:
                if self.number is None:
                    numbers = _numbers(self.folder)
                    if not numbers:
                        return out
                    self.number = numbers[0]
                try:
                    self.file = open(_segment(self.folder, self.number), 'rb')
                except (IOError, OSError):
                    return out
            finished = os.path.exists(_segment(self.folder, self.number + 1))   # look first, then read
            data = self.file.read() if most is None else self.file.read(most)
            self.buffer += data
            position = 0
            while len(self.buffer) - position >= 4 and not self.damaged:
                length = _LENGTH.unpack_from(self.buffer, position)[0]
                if not 0 < length <= MAX_FRAME:
                    self.damaged = True
                    break
                if len(self.buffer) - position - 4 < length:
                    break
                out.append(self.buffer[position + 4:position + 4 + length])
                position += 4 + length
            self.buffer = b'' if self.damaged else self.buffer[position:]
            if not finished or most is not None and len(data) >= most:
                return out
            self.file.close()
            if not _removed(_segment(self.folder, self.number)):
                self.undeleted.append(_segment(self.folder, self.number))
            self.file, self.buffer, self.number, self.damaged = None, b'', self.number + 1, False


class Link(object):
    """The game's end: a fresh session folder each time the game starts."""

    def __init__(self, folder):
        self.folder, self.unread = folder, 0
        self.session = 'session-%d-%d' % (int(time.time() * 1000), os.getpid())
        base = os.path.join(folder, self.session)
        self.writer = Writer(os.path.join(base, 'from-game'))
        os.makedirs(os.path.join(base, 'to-game'))
        self.reader = Reader(os.path.join(base, 'to-game'))
        pointer = os.path.join(folder, 'current.json')
        with open(pointer + '.new', 'w') as f:
            json.dump({'session': self.session}, f)
        for last in [False] * 20 + [True]:      # Windows refuses while the helper reads it
            try:
                os.replace(pointer + '.new', pointer)
                break
            except PermissionError:
                if last:
                    raise
                time.sleep(0.1)
        clear_old_sessions(folder, self.session)

    def send(self, message):
        self.writer.write(json.dumps(message).encode('utf-8'))

    def send_private(self, message):
        """Something a player says. It must not stay in any file."""
        self.writer.write(PRIVATE + json.dumps(message).encode('utf-8'))

    def send_screen(self, msg_id, data):
        """A finished game message."""
        self.writer.write(b'S' + _LENGTH.pack(msg_id) + data)

    def send_piece(self, data):
        """Part of a file. A message before it says what it belongs to."""
        self.writer.write(b'F' + data)

    def receive(self):
        """Dictionaries, (message id, bytes) for game messages, and bytes for parts of files."""
        out = []
        for raw in self.reader.read():
            try:
                if raw[:1] == b'S':
                    out.append((_LENGTH.unpack_from(raw, 1)[0], raw[5:]))
                elif raw[:1] == b'F':
                    out.append(raw[1:])
                elif raw[:1] == PRIVATE:
                    out.append(of_the_other(raw[1:]))
                elif raw[:1] == HELPER:
                    out.append(parse(raw[1:]))
                else:
                    out.append(of_the_other(raw))
            except (ValueError, struct.error, RecursionError):
                self.unread += 1        # the ones around it are fine
        return out
