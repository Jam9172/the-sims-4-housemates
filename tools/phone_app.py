"""Makes the package with our app on the phone in the game.

usage: phone_app.py <out.package> [picture.png to look at]

An app on the phone is a category of the pie menu with an icon. What it shows is put in by chat.py. The game needs four things for it: the
category for its scripts (XML), the same for its screen (binary), the name in every language, and the icon. The icon is drawn here.
"""
import math
import struct
import sys
import zlib

FILE = 'Housemates_Phone.package'
APP = 0xA7C3D1E94D5E0001        # the number of the category. chat.py has it too
ICON, NAME = 0xA7C3D1E94D5E0002, 0x9E4D5E03
TITLE, TUNING, PRIORITY = 'Messages', 'Housemates:phoneCategory_Messages', 9        # the game's own apps go from 1 to 7, the highest comes first
XML, DATA, TEXT, IMAGE = 0x03E9D964, 0x545AC67A, 0x220557DA, 0x00B2D882
LANGUAGES = (0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x12, 0x13, 0x15)
SIZE = 128
NOTHING = 0x80000000


def fnv32(text):
    value = 0x811C9DC5
    for byte in text.lower().encode():
        value = value * 0x01000193 & 0xffffffff ^ byte
    return value


# --- the category --------------------------------------------------------------------------
def tuning():
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<I c="PieMenuCategory" i="pie_menu_category" m="interactions.pie_menu_category" n="%s" s="%d">\n'
            '  <T n="_collapsible">False</T>\n  <T n="_display_name">0x%08X</T>\n  <T n="_display_priority">%d</T>\n'
            '  <T n="_icon">2f7d0004:00000000:%016X</T>\n</I>\n' % (TUNING, APP, NAME, PRIORITY, ICON)).encode()


# name, kind and place in the row, in the order of the game's own file
COLUMNS = (('_parent', 0x12, 32), ('_special_category', 0x08, 40), ('_collapsible', 0x00, 0), ('_display_priority', 0x06, 8), ('_icon', 0x13, 16),
           ('_display_name', 0x14, 4), ('mood_overrides', 0x0E, 52), ('always_show_disabled_interactions', 0x00, 48))
SCHEMA, SCHEMA_MARK, ROW = 'PieMenuCategory', 0xE2EAA141, 64


def screen_data(name=TUNING, title=NAME, priority=PRIORITY, icon=ICON):
    """One table with one row, a description of its columns, and the words those use. Places are counted from where they are written."""
    words, at = b'', {}
    columns = 0x98 + 20 * len(COLUMNS)
    for word in sorted(column[0] for column in COLUMNS) + [SCHEMA, name]:
        at[word] = columns + len(words)
        words += word.encode() + b'\0'
    row = bytearray(ROW)
    struct.pack_into('<Ii', row, 4, title, priority)
    struct.pack_into('<QII', row, 16, icon, IMAGE, 0)
    struct.pack_into('<I', row, 52, NOTHING)
    out = struct.pack('<4sIIIIIII', b'DATA', 0x101, 0x18, 1, 0x80 - 0x10, 1, 0, 0)
    out += struct.pack('<iIiIIiII', at[name] - 0x20, fnv32(name), 0x80 - 0x28, 0x0D, ROW, 0x40 - 0x34, 1, 0) + bytes(row)
    out += struct.pack('<iIIIiI', at[SCHEMA] - 0x80, fnv32(SCHEMA), SCHEMA_MARK, ROW, 0x98 - 0x90, len(COLUMNS))
    for column, kind, place in COLUMNS:
        out += struct.pack('<iIIII', at[column] - len(out), fnv32(column), kind, place, NOTHING)
    return out + words


def texts():
    word = TITLE.encode()
    return struct.pack('<4sHBQHI', b'STBL', 5, 0, 1, 0, len(word) + 1) + struct.pack('<IBH', NAME, 0, len(word)) + word


# --- the icon ------------------------------------------------------------------------------
def box(x, y, left, top, right, bottom, round_by):
    """How far outside this box with round corners a point is."""
    dx, dy = abs(x - (left + right) / 2) - (right - left) / 2 + round_by, abs(y - (top + bottom) / 2) - (bottom - top) / 2 + round_by
    return math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - round_by


def corner(x, y, a, b, c):
    """The same for a triangle, whose points go round clockwise."""
    return max(((q[1] - p[1]) * (x - p[0]) - (q[0] - p[0]) * (y - p[1])) / math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in ((a, b), (b, c), (c, a)))


def mix(a, b, part):
    part = max(0.0, min(1.0, part))
    return tuple(p + (q - p) * part for p, q in zip(a, b))


def draw():
    """A bubble with three dots in front of a darker one, on a round tile like those of the game's own apps."""
    picture = bytearray()
    for y in range(SIZE):
        for x in range(SIZE):
            u, v = x + 0.5, y + 0.5
            tile = box(u, v, 3, 2, 125, 122, 23)
            rim = box(u, v, 3, 5, 125, 125, 23)        # the shadow below
            colour = mix((255, 196, 226), (199, 38, 122), (u * 0.45 + v) / 165)
            colour = mix(colour, (255, 235, 246), 0.55 * max(0.0, 1 - math.hypot(u - 26, v - 20) / 62))
            colour = mix(colour, (255, 255, 255), 0.45 * max(0.0, 1 - abs(tile + 2.0) / 1.6))
            behind = min(box(u, v, 58, 58, 112, 97, 15), corner(u, v, (88, 90), (108, 90), (106, 110)))
            colour = mix(colour, (134, 18, 82), 0.80 * (0.5 - behind))
            front = min(box(u, v, 17, 23, 95, 76, 20), corner(u, v, (28, 66), (54, 70), (27, 95)))
            colour = mix(colour, (110, 10, 64), 0.30 * (1 - (front - 1.0) / 6) if front > 0 else 0)
            colour = mix(colour, (150, 24, 92), 2.6 - front)
            inside = mix((255, 255, 255), (255, 205, 229), (v - 28) / 52)
            colour = mix(colour, inside, 0.5 - front)
            for middle in 36, 56, 76:
                colour = mix(colour, (199, 38, 122), 0.5 - (math.hypot(u - middle, v - 50) - 6.2))
            solid = max(0.0, min(1.0, 0.5 - tile))
            shadow = 0.75 * max(0.0, min(1.0, 0.5 - rim))
            alpha = solid + shadow * (1 - solid)
            colour = mix((110, 16, 66), colour, solid / alpha if alpha else 0)
            picture += bytes(int(round(max(0, min(255, c)))) for c in colour) + bytes([int(round(alpha * 255))])
    return bytes(picture)


def squeeze(picture):
    """In blocks of 4 x 4 (BC3), with the parts of all the blocks sorted the way the game does (DST5)."""
    def short(colour):
        return int(colour[0]) * 31 // 255 << 11 | int(colour[1]) * 63 // 255 << 5 | int(colour[2]) * 31 // 255

    def full(value):
        return (value >> 11) * 255 / 31, (value >> 5 & 63) * 255 / 63, (value & 31) * 255 / 31
    ends, colours, alphas, which = [], [], [], []
    for top in range(0, SIZE, 4):
        for left in range(0, SIZE, 4):
            block = [tuple(picture[((top + i // 4) * SIZE + left + i % 4) * 4:][:4]) for i in range(16)]
            high, low = max(p[3] for p in block), min(p[3] for p in block)
            steps = [high, low] + ([((7 - k) * high + k * low) // 7 for k in range(1, 7)] if high > low else [])
            alphas.append(sum(min(range(len(steps)), key=lambda k: abs(steps[k] - p[3])) << 3 * i for i, p in enumerate(block)).to_bytes(6, 'little'))
            ends.append(bytes((high, low)))
            middle = [sum(p[c] for p in block) / 16 for c in range(3)]
            line = max(([p[c] - middle[c] for c in range(3)] for p in block), key=lambda way: sum(c * c for c in way))
            along = lambda p: sum((p[c] - middle[c]) * line[c] for c in range(3))
            first, last = short(max(block, key=along)), short(min(block, key=along))
            first, last = max(first, last), min(first, last)
            a, b = full(first), full(last)
            palette = [a, b, mix(a, b, 1 / 3), mix(a, b, 2 / 3)] if first > last else [a]
            colours.append(struct.pack('<HH', first, last))
            which.append(sum(min(range(len(palette)), key=lambda k: sum((palette[k][c] - p[c]) ** 2 for c in range(3))) << 2 * i
                             for i, p in enumerate(block)).to_bytes(4, 'little'))
    head = struct.pack('<4s7I44x2I4s5I5I', b'DDS ', 124, 0x00081007, SIZE, SIZE, SIZE * SIZE, 1, 1, 32, 4, b'DST5', 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0)
    return head + b''.join(ends + colours + alphas + which)


def png(picture):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = b''.join(b'\0' + picture[y * SIZE * 4:(y + 1) * SIZE * 4] for y in range(SIZE))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', SIZE, SIZE, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(rows)) +
            chunk(b'IEND', b''))


# --- the package ---------------------------------------------------------------------------
def package(resources):
    body, index = b'', struct.pack('<I', 0)
    for kind, group, number, data in resources:
        packed = zlib.compress(data, 9)
        index += struct.pack('<IIIIIIIHH', kind, group, number >> 32, number & 0xffffffff, 96 + len(body), len(packed) | 1 << 31, len(data), 0x5a42, 1)
        body += packed
    head = bytearray(96)
    head[:4] = b'DBPF'
    struct.pack_into('<II', head, 4, 2, 1)
    struct.pack_into('<III', head, 36, len(resources), 0, len(index))
    struct.pack_into('<I', head, 60, 3)
    struct.pack_into('<Q', head, 64, 96 + len(body))
    return bytes(head) + body + index


def build(picture=None):
    return package([(XML, 0, APP, tuning()), (DATA, 0x00E9D967, APP, screen_data()), (IMAGE, 0, ICON, squeeze(picture or draw()))] +
                   [(TEXT, 0x80000000, language << 56 | APP & (1 << 56) - 1, texts()) for language in LANGUAGES])


if __name__ == '__main__':
    drawn = draw()
    with open(sys.argv[1], 'wb') as f:
        f.write(build(drawn))
    if len(sys.argv) > 2:
        with open(sys.argv[2], 'wb') as f:
            f.write(png(drawn))
