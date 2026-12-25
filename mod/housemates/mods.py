"""Whether both computers have the same mods and packs.

Things made with a mod or pack that one computer lacks are missing on that screen, and after time apart they can be gone from the
lots that were played there. Each game keeps a list of what it was started with. The two compare a fingerprint of it at every
connection, and only if that differs do they send the lists. Our players hear it once for each new difference, and the whole
list is in Housemates/mods.txt.
"""
import collections
import hashlib
import io
import json
import os
import re
import unicodedata

LIST = 'mods.txt'
KINDS = ('.package', '.ts4script')
OURS = ('housemates.ts4script', 'housemates menu.package', 'housemates_phone.package')      # the menu is built for each computer
DEEPEST = {'.package': 5, '.ts4script': 1}                      # so many folders down the game still finds them
MOST = 50000
LONGEST_NAME = 80               # the rest is cut off on both sides, so they still compare
LARGEST = 12 * 1024 * 1024      # as a message
PACKS_NAMED = 12
PACK = re.compile(r'[A-Z]{2,4}\d{2,3}\Z')         # all that can be in the list of the other computer
BIG_PACKS = {
    'EP01': 'Get to Work', 'EP02': 'Get Together', 'EP03': 'City Living', 'EP04': 'Cats & Dogs', 'EP05': 'Seasons',
    'EP06': 'Get Famous', 'EP07': 'Island Living', 'EP08': 'Discover University', 'EP09': 'Eco Lifestyle', 'EP10': 'Snowy Escape',
    'EP11': 'Cottage Living', 'EP12': 'High School Years', 'EP13': 'Growing Together', 'EP14': 'Horse Ranch', 'EP15': 'For Rent',
    'EP16': 'Lovestruck', 'EP17': 'Life & Death', 'EP18': 'Businesses & Hobbies', 'EP19': 'Enchanted by Nature',
    'EP20': 'Adventure Awaits', 'EP21': 'Royalty & Legacy',
    'GP01': 'Outdoor Retreat', 'GP02': 'Spa Day', 'GP03': 'Dine Out', 'GP04': 'Vampires', 'GP05': 'Parenthood',
    'GP06': 'Jungle Adventure', 'GP07': 'StrangerVille', 'GP08': 'Realm of Magic', 'GP09': 'Journey to Batuu',
    'GP10': 'Dream Home Decorator', 'GP11': 'My Wedding Stories', 'GP12': 'Werewolves'}


def find_mods(folder):
    """[[file name, size]] of all mods in there. The folders they are in don't matter to the game, nor do capital letters."""
    found = []
    for place, folders, files in os.walk(folder, followlinks=True):
        depth = 0 if place == folder else os.path.relpath(place, folder).count(os.sep) + 1
        if depth >= max(DEEPEST.values()):
            del folders[:]
        for name in files:
            key = unicodedata.normalize('NFC', name).lower()        # a Mac may spell an accent as two characters
            kind = os.path.splitext(key)[1]
            if kind in KINDS and depth <= DEEPEST[kind] and key not in OURS and not key.startswith('._'):
                try:
                    found.append([key[:LONGEST_NAME], os.path.getsize(os.path.join(place, name))])
                except OSError:
                    pass
    return sorted(found)[:MOST]


def find_packs():
    from sims4.common import get_available_packs
    return sorted(pack.name for pack in get_available_packs() if pack.name != 'BASE_GAME')


def difference(ours, theirs):
    """(only here, only there, another version) as file names."""
    ours, theirs = (collections.Counter((name, size) for name, size in mods) for mods in (ours, theirs))
    here, there = (sorted(name for name, _size in left.elements()) for left in (ours - theirs, theirs - ours))
    both = set(here) & set(there)
    return [name for name in here if name not in both], [name for name in there if name not in both], sorted(both)


def pack_names(packs):
    big = [BIG_PACKS.get(pack, pack) for pack in packs if not pack.startswith('SP')]
    small, more = len(packs) - len(big), len(big) - PACKS_NAMED
    if more > 0:
        big[PACKS_NAMED:] = ['%d more' % more]
    return ', '.join(big + ['%d small pack%s' % (small, '' if small == 1 else 's')] * bool(small))


class Mods(object):
    def __init__(self, mirror):
        self.mirror = mirror
        self.mods = self.packs = None
        self.compared = None        # the last list of theirs we looked at, as its fingerprint
        self.asked = None           # ... and the one we asked for on this connection
        self.news = None
        self.known = set()          # what our player has been told since the game started

    def look(self):
        """Once, when the game starts: what is put in the folder later doesn't count until the next start."""
        if self.mods is None:
            self.mods = find_mods(os.path.join(os.path.dirname(self.mirror.link.folder), 'Mods'))
            try:
                self.packs = find_packs()
            except Exception as e:
                self.packs = []
                self.mirror.log('could not tell which packs there are: %r' % (e,))

    def fingerprint(self):
        self.look()
        return hashlib.sha256(repr((self.mods, self.packs)).encode('utf-8', 'replace')).hexdigest()[:16]

    def heard(self, theirs):
        """The other game has said which list it has."""
        if not isinstance(theirs, str) or theirs in (self.compared, self.asked):
            return
        self.asked = theirs
        if theirs == self.fingerprint():
            self.compared = theirs
            self.write(None)
        else:
            self.mirror.link.send({'t': 'mods?'})

    def receive(self, message):
        if message['t'] == 'mods?':
            self.look()
            answer = {'t': 'mods', 'mods': self.mods, 'packs': self.packs}
            if len(json.dumps(answer)) > LARGEST:
                self.mirror.log('too many mods to compare')
            else:
                self.mirror.link.send(answer)
            return
        mods, packs = message.get('mods'), message.get('packs')
        if self.asked is None or self.asked == self.compared:
            return          # nobody asked
        if not (isinstance(mods, list) and isinstance(packs, list) and len(mods) <= MOST and all(
                isinstance(mod, list) and len(mod) == 2 and isinstance(mod[0], str) and len(mod[0]) <= LONGEST_NAME and
                type(mod[1]) is int for mod in mods) and
                all(isinstance(pack, str) for pack in packs)):
            return
        packs = [pack for pack in packs[:500] if PACK.match(pack)]
        self.look()
        self.compared = self.asked
        here, there, other = difference(self.mods, mods)
        # without a list of packs we can't say that any is missing
        packs_here = sorted(set(self.packs) - set(packs)) if packs else []
        packs_there = sorted(set(packs) - set(self.packs)) if self.packs else []
        parts = [('Mods only on this computer', here), ('Mods only on the other computer', there),
                 ('Mods with another version on the other computer', other),
                 ('Packs only on this computer', [BIG_PACKS.get(pack, pack) for pack in packs_here]),
                 ('Packs only on the other computer', [BIG_PACKS.get(pack, pack) for pack in packs_there])]
        parts = [(title, [''.join(c for c in name if c.isprintable()) for name in names]) for title, names in parts if names]
        self.mirror.log('compared mods and packs: ' + (', '.join('%s: %d' % (title, len(names)) for title, names in parts) or 'the same'))
        text = '\n\n'.join('%s:\n%s' % (title, '\n'.join('  ' + name for name in names)) for title, names in parts)
        if not self.write(text) or text in self.known:
            return
        self.known.add(text)
        words = ['The two computers don\'t have the same %s.' % (
            'mods and packs' if (here or there or other) and (packs_here or packs_there) else
            'mods' if here or there or other else 'packs')]
        counts = [words_ for names, words_ in ((here, '%d only here' % len(here)), (there, '%d only on the other one' % len(there)),
                                               (other, '%d in another version' % len(other))) if names]
        if counts:
            words.append('Mods: %s.' % ', '.join(counts))
        if packs_here:
            words.append('Packs only here: %s.' % pack_names(packs_here))
        if packs_there:
            words.append('Packs only on the other one: %s.' % pack_names(packs_there))
        words.append('You can play, but things made with them may not show, or may be gone after time apart. The full list is in '
                     'Housemates/mods.txt.')
        self.news = ' '.join(words)

    def write(self, text):
        """Keep the list for our player. False if it says nothing new."""
        path = os.path.join(self.mirror.link.folder, LIST)
        try:
            if not text:
                if os.path.exists(path):
                    os.remove(path)
                return False
            try:
                with io.open(path, encoding='utf-8') as f:
                    if f.read() == text + '\n':
                        return False
            except (OSError, ValueError):
                pass
            with io.open(path, 'w', encoding='utf-8') as f:
                f.write(text + '\n')
        except OSError as e:
            self.mirror.log('could not write %s: %s' % (LIST, e))
        return bool(text)

    def tick(self):
        """They hear it once both games have settled, because a loading screen would take it away."""
        mirror = self.mirror
        if self.news and mirror.zone_id is not None and not mirror.handover.going and (
                mirror.streaming or mirror.frozen or mirror.apart.on):
            news, self.news = self.news, None
            mirror.tell(news)
