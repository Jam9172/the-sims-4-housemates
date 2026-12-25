"""Play Alone, Host Online and Join Game on the main menu.

The menu is a Flash file inside the game's own UI.package. We read the player's copy, add two buttons next to
Play and some code to place them, and write the result to Mods, where it takes the place of the original. No file of
the game itself is changed, and none is part of Housemates. After a game update it has to be made again.

At the main menu the game does not pass commands on to scripts yet. So a click notes the choice, starts a timer that
keeps sending it as the command housemates.play, and then does what Play always did. The first one that arrives does so
as soon as the household is there. The timer goes on until the game closes, so a later choice arrives the same way.
"""
import collections
import io
import os
import struct
import zlib

FILE = 'Housemates Menu.package'
KEY = 0x62ECC59A, 0, 0x6D20AB71641B1539      # type, group and instance of the menu, in UI.package and in ours
SCREEN = 'LauncherNavigation'
COMMAND, NOTE, EVERY = 'housemates.play', 'housemates', 2000     # milliseconds
HOST_ID, JOIN_ID = 'housematesHost', 'housematesJoin'
# Three equal boxes next to each other, in the menu's own units. Together they stay left of the Sims.
WIDE, HIGH, ACROSS, BETWEEN, FONT, CORNER = 148, 42, 18, 6, 21, 14
FILL, FILL_OVER, EDGE = 14, 34, 60       # how much of the white shows, in hundredths
NAMES = {'alone': 'Play Alone', 'host': 'Host Online', 'join': 'Join Game'}


class Strange(Exception):
    """The menu is not built the way we know, most likely because of a game update. Leave it alone."""


# --- packages ----------------------------------------------------------------------------
def mark(path):
    """Changes when the game is updated."""
    about = os.stat(path)
    return [about.st_size, int(about.st_mtime)]


def read_menu(path):
    """The menu from the game's UI.package."""
    with io.open(path, 'rb') as f:
        head = f.read(96)
        if head[:4] != b'DBPF':
            raise Strange('not a package')
        count = struct.unpack_from('<I', head, 36)[0]
        f.seek(struct.unpack_from('<Q', head, 64)[0] or struct.unpack_from('<I', head, 40)[0])
        flags = struct.unpack('<I', f.read(4))[0]
        same = [struct.unpack('<I', f.read(4))[0] if flags >> bit & 1 else None for bit in range(3)]
        for _ in range(count):
            kind, group, high = [struct.unpack('<I', f.read(4))[0] if value is None else value for value in same]
            low, offset, size, _full = struct.unpack('<IIII', f.read(16))
            packing = struct.unpack('<HH', f.read(4))[0] if size >> 31 else 0
            if (kind, group, high << 32 | low) == KEY:
                f.seek(offset)
                data = f.read(size & 0x7fffffff)
                if packing == 0x5a42:
                    return zlib.decompress(data)
                if packing == 0:
                    return data
                raise Strange('packed in an unknown way')
    raise Strange('the menu is not there')


def package(data):
    packed = zlib.compress(data, 9)
    index = struct.pack('<IIIIIIIIHH', 0, KEY[0], KEY[1], KEY[2] >> 32, KEY[2] & 0xffffffff, 96, len(packed) | 1 << 31,
                        len(data), 0x5a42, 1)
    head = bytearray(96)
    head[:4] = b'DBPF'
    struct.pack_into('<II', head, 4, 2, 1)
    struct.pack_into('<III', head, 36, 1, 0, len(index))
    struct.pack_into('<I', head, 60, 3)
    struct.pack_into('<Q', head, 64, 96 + len(packed))
    return bytes(head) + packed + index


# --- Flash bytecode ----------------------------------------------------------------------------
def u30(value):
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


class Reader(object):
    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def u8(self):
        self.at += 1
        return self.data[self.at - 1]

    def u30(self):
        value = shift = 0
        while True:
            byte = self.u8()
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128 or shift > 28:
                return value

    def many(self, count):
        return [self.u30() for _ in range(count)]


# How many numbers follow each instruction. Everything not listed has none.
OPERANDS = dict.fromkeys((
    0x04, 0x05, 0x06, 0x08, 0x25, 0x2c, 0x2d, 0x2e, 0x2f, 0x31, 0x40, 0x41, 0x42, 0x49, 0x53, 0x55, 0x56, 0x58, 0x59, 0x5a,
    0x5d, 0x5e, 0x60, 0x61, 0x62, 0x63, 0x66, 0x68, 0x6a, 0x6c, 0x6d, 0x6e, 0x80, 0x86, 0x92, 0x94, 0xb2, 0xc2, 0xc3, 0xf0,
    0xf1), 1)
OPERANDS.update(dict.fromkeys((0x32, 0x43, 0x44, 0x45, 0x46, 0x4a, 0x4c, 0x4e, 0x4f), 2))
NAMED = (0x04, 0x05, 0x45, 0x46, 0x4a, 0x4c, 0x4e, 0x4f, 0x59, 0x5d, 0x5e, 0x60, 0x61, 0x66, 0x68, 0x80, 0x86)
JUMPS = range(0x0c, 0x1b)


class Code(object):
    """The script part of a Flash file: enough of it to find methods, change them and add new ones."""
    def __init__(self, data):
        self.data, r = data, Reader(data, 4)
        for _pool in range(2):                              # whole numbers
            r.many(max(0, r.u30() - 1))
        count = r.u30()                                     # fractions
        r.at += 8 * max(0, count - 1)
        self.strings_at, count = r.at, r.u30()
        self.strings, self.strings_from = [''], r.at
        for _ in range(count - 1):
            size = r.u30()
            self.strings.append(bytes(data[r.at:r.at + size]).decode('utf-8', 'replace'))
            r.at += size
        self.strings_to = r.at
        spaces = [None]
        for _ in range(r.u30() - 1):                        # namespaces
            spaces.append((r.u8(), r.u30()))
        for _ in range(r.u30() - 1):                        # sets of them
            r.many(r.u30())
        self.names_at, count = r.at, r.u30()
        self.names, self.names_from, self.public, self.space = ['*'], r.at, {}, None
        for number in range(1, count):
            start = r.at
            name = self._name(r)
            self.names.append(name)
            if data[start] == 0x07:             # a plain name. Those that anyone may use are in the nameless public space
                space = Reader(data, start + 1).u30()
                if spaces[space] and spaces[space][0] == 0x16 and not self.strings[spaces[space][1]]:
                    self.space = space
                    self.public.setdefault(name, number)
        self.names_to = r.at
        self.methods_at, count = r.at, r.u30()
        self.methods_from, self.method_count = r.at, count
        for _ in range(count):
            params = r.u30()
            r.many(params + 2)
            flags = r.u8()
            if flags & 8:
                for _option in range(r.u30()):
                    r.u30(), r.u8()
            if flags & 128:
                r.many(params)
        self.methods_to = r.at
        for _ in range(r.u30()):                            # notes
            r.u30()
            r.many(2 * r.u30())
        self.classes = {}
        count, instances = r.u30(), []
        for _ in range(count):
            name = self.names[r.u30()]
            r.u30()
            if r.u8() & 8:
                r.u30()
            r.many(r.u30())
            r.u30()
            instances.append((name, self._traits(r)))
        for name, traits in instances:
            r.u30()
            self._traits(r)
            self.classes.setdefault(name, traits)
        for _ in range(r.u30()):                            # scripts
            r.u30()
            self._traits(r)
        self.bodies_at, self.body_count = r.at, r.u30()
        self.bodies_from, self.bodies = r.at, {}
        for _ in range(self.body_count):
            start, method, limits = r.at, r.u30(), r.many(4)
            size = r.u30()
            code = bytes(data[r.at:r.at + size])
            r.at += size
            rest = r.at
            handlers = r.u30()
            r.many(5 * handlers)
            self._traits(r)
            self.bodies[method] = start, limits, code, handlers, bytes(data[rest:r.at]), r.at
        if r.at != len(data):
            raise Strange('the script has an unknown ending')

    def _name(self, r):
        kind = r.u8()
        if kind in (0x07, 0x0d):
            r.u30()
            return self.strings[r.u30()]
        if kind in (0x0f, 0x10):
            return self.strings[r.u30()]
        if kind in (0x09, 0x0e):
            name = self.strings[r.u30()]
            r.u30()
            return name
        if kind in (0x1b, 0x1c):
            r.u30()
        elif kind == 0x1d:
            r.u30()
            r.many(r.u30())
        elif kind not in (0x11, 0x12):
            raise Strange('unknown kind of name')
        return None

    def _traits(self, r):
        found = {}
        for _ in range(r.u30()):
            name, kind = self.names[r.u30()], r.u8()
            _slot, index = r.u30(), r.u30()
            if kind & 15 in (0, 6):
                if r.u30():
                    r.u8()
            elif kind & 15 == 1:
                found[name] = index
            if kind & 64:
                r.many(r.u30())
        return found

    def used_names(self, method):
        """{name: number} of what the instructions of a method refer to."""
        code = self.bodies[method][2]
        found, r = {}, Reader(code)
        while r.at < len(code):
            op = r.u8()
            if op in JUMPS:
                r.at += 3
            elif op == 0x1b:
                r.at += 3
                r.at += 3 * (r.u30() + 1)
            elif op == 0x24:
                r.at += 1
            elif op == 0xef:
                r.at += 1
                r.u30()
                r.at += 1
                r.u30()
            else:
                values = r.many(OPERANDS.get(op, 0))
                if op in NAMED and self.names[values[0]]:
                    found.setdefault(self.names[values[0]], values[0])
        return found


class Writer(object):
    """Instructions, by name. A name that the menu's own code does not use stops everything."""
    def __init__(self, names, strings):
        self.names, self.strings, self.code = names, strings, bytearray()

    def part(self, amount):
        """Hundredths, without needing the menu to know the fraction."""
        return self.number(amount).number(100).op(DIVIDE)

    def name(self, op, name, *more):
        if name not in self.names:
            raise Strange('the menu no longer uses %s' % name)
        self.code += bytes([op]) + u30(self.names[name]) + b''.join(map(u30, more))
        return self

    def op(self, *ops):
        self.code += bytes(ops)
        return self

    def lex(self, name):
        return self.name(0x60, name)

    def get(self, name):
        return self.name(0x66, name)

    def set(self, name):
        return self.name(0x61, name)

    def call(self, name, count):
        return self.name(0x46, name, count)

    def do(self, name, count):
        return self.name(0x4f, name, count)

    def text(self, value):
        if value not in self.strings:
            self.strings.append(value)
        self.code += b'\x2c' + u30(self.strings.index(value))
        return self

    def number(self, value):
        self.code += b'\x25' + u30(value)
        return self

    def unless(self, op, inner):
        """Jump over `inner` when the value on the stack says so."""
        self.code += bytes([op]) + struct.pack('<i', len(inner.code))[:3] + inner.code
        return self

    def code_with(self, other):
        self.code += other.code
        return self


THIS, FIRST, NULL, FALSE, TRUE, ADD, SUBTRACT, MULTIPLY, DIVIDE = 0xd0, 0xd1, 0x20, 0x27, 0x26, 0xa0, 0xa1, 0xa2, 0xa3
IF_FALSE, IF_TRUE, RETURN = 0x12, 0x11, 0x47


def patch_code(data):
    code = Code(data)
    screen = code.classes.get(SCREEN)
    if screen is None or 'ConfigUI' not in screen or 'PositionButtons' not in screen or not {'OnResumeClick', 'OnLoadGameClick'} <= set(screen):
        raise Strange('the menu has other parts')
    setup, place = screen['ConfigUI'], screen['PositionButtons']
    names = {}
    for method in [place, setup] + sorted(screen.values()):
        for name, number in code.used_names(method).items():
            names.setdefault(name, number)
    wanted, seen = ('SessionSettings', 'SetValue', 'GetValue', 'setInterval', 'PostServerCommand', 'MaxFontSize',
                    'Margin'), collections.Counter()
    for method in code.bodies:
        found = code.used_names(method)
        seen.update((name, found[name]) for name in wanted if name in found)
    for (name, number), _times in seen.most_common():
        names.setdefault(name, number)
    for name in ('graphics', 'clear', 'lineStyle', 'beginFill', 'endFill', 'currentTarget', 'ROLL_OVER', 'ROLL_OUT', 'MinimumSize',
                 'BackgroundPadding', 'TopRightBottomLeft', 'mcIcon', 'mcTextField', 'x', 'ButtonTextField', 'ButtonClip', 'alpha', 'width', 'height', 'Layout'):
        if name in code.public:
            names[name] = code.public[name]
    strings, more_names = list(code.strings), []
    if code.space is None:
        raise Strange('the menu has no public names')
    if 'drawRoundRect' not in code.public:      # every Flash player has it, only this menu never asked
        names['drawRoundRect'] = len(code.names) + len(more_names)
        more_names.append(b'\x07' + u30(code.space) + u30(len(strings)))
        strings.append('drawRoundRect')
    w = lambda: Writer(names, strings)

    # function () { CommunicationManager.PostServerCommand('housemates.play', UISettings.SessionSettings.GetValue(...)) }
    def noted():
        return w().lex('UISettings').get('SessionSettings').text(NOTE).text(NOTE).call('GetValue', 2)
    send = w().op(THIS, 0x30).lex('CommunicationManager').text(COMMAND).code_with(noted()).do('PostServerCommand', 2)
    functions = [bytes(send.op(RETURN).code)]

    # function (event) { if (nothing noted) setInterval(the one above, 2000); note the role; resume, or for the host show the saves }
    handlers = {}
    for role in ('alone', 'host', 'join'):
        start = w().name(0x5d, 'setInterval').op(0x40)
        start.code += u30(code.method_count)
        start.number(EVERY).do('setInterval', 2)
        body = w().op(THIS, 0x30).code_with(noted()).unless(IF_TRUE, start)
        body.lex('UISettings').get('SessionSettings').text(NOTE).text(role).text(NOTE).do('SetValue', 3)
        if role != 'alone':
            go = 'OnLoadGameClick' if role == 'host' else 'OnResumeClick'
            body.name(0x5d, go).op(NULL).do(go, 1)
        handlers[role] = code.method_count + len(functions)
        functions.append(bytes(body.op(RETURN).code))

    def box(button, over):
        """The shape behind the words, brighter under the mouse."""
        pen = lambda: button().get('graphics')
        white = lambda out: out.number(4096).number(4096).op(MULTIPLY).number(1).op(SUBTRACT)
        out = pen().do('clear', 0)
        out.code += white(pen().number(1)).part(EDGE).do('lineStyle', 3).code
        out.code += white(pen()).part(FILL_OVER if over else FILL).do('beginFill', 2).code
        out.code += pen().number(0).number(0).number(WIDE).number(HIGH).number(CORNER).number(CORNER).do('drawRoundRect', 6).code
        out.code += pen().do('endFill', 0).code
        return out
    hover = {}
    for event, over in (('ROLL_OVER', True), ('ROLL_OUT', False)):
        body = w().op(THIS, 0x30).code_with(box(lambda: w().op(FIRST).get('currentTarget'), over))
        hover[event] = code.method_count + len(functions)
        functions.append(bytes(body.op(RETURN).code))

    # At the end of ConfigUI: the new buttons, unless there is no household to play yet.
    local_play = b'\x62' + u30(9)
    add = w()
    button = lambda name: w().op(THIS).text(name).call('GetButton', 1)
    known = lambda name: lambda: w().op(THIS).lex(name).call('GetButton', 1)
    play = known('BUTTON_NAME_PLAY')

    def listen(make, event, function, first=0):
        out = make().lex('PushButtonEvent').get(event).op(0x40)
        out.code += u30(function)
        return out.op(FALSE).number(first).op(FALSE).do('addEventListener', 5)
    for role, name, order in (('host', HOST_ID, 11), ('join', JOIN_ID, 12)):
        add.op(THIS).text(name).lex('CLASS_LOAD_BUTTON').text(NAMES[role]).lex('GELauncherTunables')
        add.get('LAUNCHER_NAVIGATION_BUTTON_LARGE_CONFIG').number(order).lex('TOP_SECTION').do('SetButton', 6)
        add.code += listen(lambda: button(name), 'CLICK', handlers[role]).code
    for make in (play, known('BUTTON_NAME_LOAD'), known('BUTTON_NAME_NEWGAME')):    # before the game's own. Whoever backs out
        add.code += make().unless(IF_FALSE, listen(make, 'CLICK', handlers['alone'], 100)).code     # of hosting plays alone
    for make in (play, lambda: button(HOST_ID), lambda: button(JOIN_ID)):
        for event, function in sorted(hover.items()):
            add.code += listen(make, event, function).code
    add.op(THIS).do('PositionButtons', 0)
    extra_setup = w()
    extra_setup.code += local_play
    extra_setup.unless(IF_FALSE, add)

    # PositionButtons stacks whatever is visible, so ours are hidden while it does that and put next to Play afterwards.
    hide = w()
    for name in (HOST_ID, JOIN_ID):
        hide.code += button(name).unless(IF_FALSE, button(name).op(FALSE).set('visible')).code

    def fit(make, text, place):
        """One of the three: the same size for all, the words in the middle."""
        margin = lambda out, top, left: left(top(out.lex('Margin')).number(0).number(0)).call('TopRightBottomLeft', 4)
        nothing = lambda out: out.number(0)
        middle = lambda size, whole: lambda out: out.number(whole).code_with(make().get('ButtonTextField').get(size)).op(
            SUBTRACT).number(2).op(DIVIDE)
        out = make().op(TRUE).set('visible')
        out.code += make().number(FONT).set('MaxFontSize').code
        out.code += make().number(0).set('MaxTextWidth').code        # as wide as the words are, or it changes their height
        out.code += make().name(0x5d, 'Point').number(WIDE).number(HIGH).name(0x4a, 'Point', 2).set('MinimumSize').code
        out.code += make().code_with(margin(w(), nothing, nothing)).set('BackgroundPadding').code
        out.code += make().text(text).set('htmlText').code
        left = middle('width', WIDE)
        if text == NAMES['alone']:          # its words start further right, after a crystal that none of the others has
            left = lambda out: middle('width', WIDE)(out).code_with(make().get('mcTextField').get('x')).op(SUBTRACT)
            out.code += make().get('mcIcon').unless(IF_FALSE, make().get('mcIcon').op(FALSE).set('visible')).code
        out.code += make().code_with(margin(w(), middle('height', HIGH), left)).set('BackgroundPadding').code
        out.code += make().do('Layout', 0).code
        out.code += make().number(ACROSS + place * (WIDE + BETWEEN)).set('x').code
        out.code += make().code_with(play().get('y')).set('y').code
        out.code += make().get('ButtonClip').unless(IF_FALSE, make().get('ButtonClip').number(0).set('alpha')).code
        return out.code_with(box(make, False))
    row = fit(play, NAMES['alone'], 0).code_with(fit(lambda: button(HOST_ID), NAMES['host'], 1))
    show = button(HOST_ID).unless(IF_FALSE, row.code_with(fit(lambda: button(JOIN_ID), NAMES['join'], 2)))

    changed = {setup: (b'', bytes(extra_setup.code)), place: (bytes(hide.code), bytes(show.code))}
    out, at = bytearray(), code.bodies_from
    for method, (start, limits, body, tries, rest, end) in sorted(code.bodies.items(), key=lambda item: item[1][0]):
        out += code.data[at:start]
        at = end
        if method not in changed:
            out += code.data[start:end]
            continue
        before, after = changed[method]
        if tries or body[-1] != RETURN or body[:2] != bytes([THIS, 0x30]):
            raise Strange('the menu starts or ends in another way')
        body = body[:2] + before + body[2:-1] + after + body[-1:]
        limits = [max(limits[0], 16)] + limits[1:]
        out += u30(method) + b''.join(map(u30, limits)) + u30(len(body)) + body + rest
    depth = code.bodies[setup][1][2] + 1        # these functions live inside ConfigUI
    for number, body in enumerate(functions, code.method_count):
        out += u30(number) + b''.join(map(u30, (12, 2, depth, depth + 1, len(body)))) + body + u30(0) + u30(0)
    added = b''.join(u30(len(s.encode('utf-8'))) + s.encode('utf-8') for s in strings[len(code.strings):])
    methods = (u30(0) * 3 + b'\0') + (u30(1) + u30(0) * 3 + b'\0') * (len(functions) - 1)     # what they take: nothing, then the event
    return bytes(code.data[:code.strings_at] + u30(len(strings)) + code.data[code.strings_from:code.strings_to] + added +
                 code.data[code.strings_to:code.names_at] + u30(len(code.names) + len(more_names)) +
                 code.data[code.names_from:code.names_to] + b''.join(more_names) +
                 code.data[code.names_to:code.methods_at] + u30(code.method_count + len(functions)) +
                 code.data[code.methods_from:code.methods_to] + methods +
                 code.data[code.methods_to:code.bodies_at] + u30(code.body_count + len(functions)) + out)


def patch(menu):
    """The menu with our buttons."""
    if menu[:3] != b'GFX':
        raise Strange('not a Flash file')
    at = 8 + (5 + (menu[8] >> 3) * 4 + 7) // 8 + 4
    while at < len(menu):
        head = struct.unpack_from('<H', menu, at)[0]
        kind, size, start = head >> 6, head & 63, at + 2
        if size == 63:
            size, start = struct.unpack_from('<I', menu, start)[0], start + 4
        if kind == 82:
            script = menu.index(b'\0', start + 4) + 1
            body = menu[start:script] + patch_code(menu[script:start + size])
            out = menu[:at] + struct.pack('<HI', 82 << 6 | 63, len(body)) + body + menu[start + size:]
            return out[:4] + struct.pack('<I', len(out)) + out[8:]
        if kind == 0:
            break
        at = start + size
    raise Strange('no script in it')


def build(ui_package):
    return package(patch(read_menu(ui_package)))
