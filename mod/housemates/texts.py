"""What was written over the phone. The Messages app on the phone shows it.

It is one file on this player's own computer, Housemates/texts.json, with the texts of each Sim they play. It is never sent anywhere,
never logged, and not part of a save. What is said face to face is never in it.
"""
import io
import json
import os

FILE = 'texts.json'
MOST_LINES, MOST_SIMS = 500, 50         # of one Sim, and Sims. The oldest go first


def fits(line):
    return isinstance(line, list) and len(line) == 4 and all(isinstance(part, str) for part in line[:3]) and isinstance(line[3], bool)


class Texts(object):
    def __init__(self, folder):
        self.path = os.path.join(folder, FILE)
        self.unread_yet = {}        # what came while the file could not be read, put behind the rest as soon as it can
        self.sims = None            # {number of our Sim: {'unread': how many, 'lines': [[when, who, text, whether it was ours]]}}

    def all(self):
        if self.sims is None:
            found = self.read()
            if found is None:
                return self.unread_yet
            self.sims, later, self.unread_yet = found, self.unread_yet, {}
            for key, one in later.items():
                before = found.pop(key, {'lines': [], 'unread': 0})
                found[key] = {'lines': (before['lines'] + one['lines'])[-MOST_LINES:], 'unread': before['unread'] + one['unread']}
        return self.sims

    def read(self):
        try:
            with io.open(self.path, encoding='utf-8') as f:
                found = json.load(f)['sims']
            sims = {}
            for sim_id, one in found.items():
                lines, unread = [line for line in one['lines'] if fits(line)], one.get('unread')
                if lines:
                    sims[str(int(sim_id))] = {'lines': lines, 'unread': unread if type(unread) is int and unread > 0 else 0}
            return sims
        except FileNotFoundError:
            return {}
        except (IOError, OSError):
            return None         # in use, for a moment. That does not mean that there are none
        except (ValueError, KeyError, TypeError, AttributeError):       # not ours to read. Keep it, and start a new one
            try:
                os.replace(self.path, self.path + '.old')
            except OSError:
                pass
            return {}

    def write(self):
        """If the disk is full or the file is in use, it is still in memory, and the next text tries again."""
        if self.sims is None:
            return
        try:
            if not self.sims:
                if os.path.isfile(self.path):
                    os.remove(self.path)
                return
            half = os.open(self.path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)        # for nobody else on this computer
            with io.open(half, 'w', encoding='utf-8') as f:
                f.write(json.dumps({'sims': self.sims}, ensure_ascii=False))
            os.replace(self.path + '.new', self.path)
        except (IOError, OSError):
            pass

    def lines(self, sim_id):
        return self.all().get(str(sim_id), {}).get('lines', [])

    def unread(self, sim_id):
        return self.all().get(str(sim_id), {}).get('unread', 0)

    def add(self, sim_id, when, who, text, ours):
        sims, key = self.all(), str(sim_id)
        one = sims.pop(key, None) or {'lines': [], 'unread': 0}
        sims[key] = one             # the last one is the one who wrote last
        one['lines'] = (one['lines'] + [[when, who, text, ours]])[-MOST_LINES:]
        if not ours:
            one['unread'] += 1
        while len(sims) > MOST_SIMS:
            del sims[next(iter(sims))]
        self.write()

    def seen(self, sim_id):
        if self.unread(sim_id):
            self.all()[str(sim_id)]['unread'] = 0
            self.write()

    def forget(self, sim_id):
        if self.all().pop(str(sim_id), None) is not None:
            self.write()
