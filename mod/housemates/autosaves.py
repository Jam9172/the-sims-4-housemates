"""Keeps the joiner's own autosaves.

The game writes its autosave by itself when it loads another household, without asking any script. On the joiner's computer
that would put the host's world over what the joiner last played there. So those files are set aside first, and put back
once the lot has loaded, or the next time the game starts.

The computer may go off, or a file may be in use, at any moment. So a note in the folder says what it is, and it is changed
in one step: with names.json these are the player's own and have to go back, with done.json they are back and what is left
is rubbish. A name in names.json without its file here is still, or again, in its place in the saves folder. The folder itself says
nothing: it may stay because something else is in it.
"""
import filecmp
import io
import json
import os
import re
import shutil
import stat
import time

FOLDER, REPLACED = 'autosaves-kept', 'autosaves-replaced'
WAITING, DONE = 'names.json', 'done.json'
AUTOSAVE = re.compile(r'Slot_ffffffff\.save(\.(day\.|week\.|month\.)?ver\d+)?\Z')
SECONDS_TO_SETTLE = 5.0
SECONDS_TO_TRY_AGAIN = 30.0
BESIDE, LIST, TOLD, OURS = 'beside-the-saves', 'list.json', 'told', 'Housemates'
OF_A_SAVE = re.compile(r'(?i)(?<!time)slot[_-]?[0-9a-f]{8,16}(?![0-9a-z])(?![ _-]*(?:copy|kopie|\(\d+\)))')     # such as SomeMod/.../ModData_Slot_00000004.dat
KEPT_BESIDE = re.compile(r'(\d{1,4}\.kept|list\.json)(\.new)?\Z')
A_SAVE = re.compile(r'(?i)slot_[0-9a-f]{8,16}\.save(\..*)?\Z')      # the player's own collection of saves, which no mod writes to
MOST_BESIDE, LARGEST_BESIDE, MOST_BYTES_BESIDE, DEEPEST_BESIDE = 1000, 16 * 1024 * 1024, 64 * 1024 * 1024, 8
NONE_BEFORE = -1        # in the list: this file is the other world's, and the player had none


def real_folder(path):
    """Not a link or a Windows junction to one somewhere else."""
    return os.path.isdir(path) and not os.path.islink(path) and os.path.normcase(os.path.realpath(path)) == \
        os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))


class Autosaves(object):
    def __init__(self, folder, log):
        self.log, self.due, self.sure = log, None, True
        self.new = False        # the set in the folder was begun by this very call
        self.stay = False       # we go back and forth, so the copies are kept for the next time, and only what has changed is copied
        self.failed = self.safe = None      # what we said last about it, and the folder with the newest copies
        self.kept = os.path.join(folder, FOLDER)
        self.saves = os.path.join(os.path.dirname(folder), 'saves')

    @staticmethod
    def _names(folder):
        return sorted(name for name in os.listdir(folder) if AUTOSAVE.match(name) and os.path.isfile(os.path.join(folder, name))
                      and not os.path.islink(os.path.join(folder, name))) if os.path.isdir(folder) else []

    def _note(self, name):
        return os.path.join(self.kept, name)

    def _write(self, name, names):
        with io.open(self._note(name + '.new'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'names': names}))
        os.replace(self._note(name + '.new'), self._note(name))

    def waiting(self):
        """The names that were set aside and have to go back, perhaps none at all. None if nothing waits."""
        if not real_folder(os.path.dirname(self.kept)) or not real_folder(self.kept):
            return None
        if os.path.isfile(self._note(WAITING)):
            try:
                with io.open(self._note(WAITING), encoding='utf-8') as f:
                    return sorted(name for name in json.load(f)['names'] if AUTOSAVE.match(name))
            except (ValueError, KeyError, TypeError):
                return self._names(self.kept) or None
        if os.path.isfile(self._note(DONE)):
            return None
        return self._names(self.kept) or None       # early versions made no note. Then an empty folder may also be a finished one

    @staticmethod
    def _bring(a, b):
        """Copy a file over another in one step. If that can't be done, move it: that needs no room, and no right to read it."""
        try:
            Autosaves._bring_copy(a, b)
        except OSError:
            os.replace(a, b)

    @staticmethod
    def _bring_copy(a, b):
        try:
            shutil.copy2(a, b + '.new')
            os.chmod(b + '.new', os.stat(b + '.new').st_mode | stat.S_IWUSR)     # else we could not flush a read-only one
            with open(b + '.new', 'rb+') as f:
                os.fsync(f.fileno())        # size and date are what we go by later, so the contents have to be there first
            os.replace(b + '.new', b)
        except OSError:
            try:
                os.remove(b + '.new')
            except OSError:
                pass
            raise

    def set_aside(self):
        """False if they are not safe, so the other world must not come now."""
        self.due, self.new = None, False
        for _try in range(4):       # a file may be in use for a moment, and the other world is about to come
            try:
                self._set_aside()
                return True
            except OSError as e:
                problem = e
            time.sleep(0.1)
        self.log('could not set the autosaves aside: %s' % problem)
        if not (self.new and self._undo()):
            self.due, self.sure = time.time() + SECONDS_TO_TRY_AGAIN, False        # some may be here already
        return False

    def never_came(self):
        """The other world could not be loaded after all, so whatever the game saves from here on is the player's own."""
        if not (self.new and self._undo()):
            self.sure = False
        self.new = False

    def _undo(self):
        """The other world never came, so what is in its place is the player's, and newer than a copy. Only what was moved goes back."""
        try:
            for name in self._names(self.kept) if self.waiting() is not None else ():
                if not os.path.lexists(os.path.join(self.saves, name)):
                    self._bring(os.path.join(self.kept, name), os.path.join(self.saves, name))
            if os.path.isfile(self._note(WAITING)):
                os.replace(self._note(WAITING), self._note(DONE))
        except OSError:
            return False
        self._clear()
        return True

    def _set_aside(self):
        names = self.waiting()      # if some wait already, what is in their place now is not the player's
        if names is None:
            if not real_folder(os.path.dirname(self.kept)) or os.path.lexists(self.kept) and not real_folder(self.kept):
                raise OSError('%s is not a folder of ours' % FOLDER)       # we would not find them again there
            os.makedirs(self.kept, exist_ok=True)
            if self.waiting() is not None:
                raise OSError('%s was gone for a moment' % FOLDER)      # a network drive. The next try sees what is in it
            self._write(DONE, [])           # what is in there counts for nothing
            names = self._names(self.saves)
            for name in self._names(self.kept):
                if name not in names or not filecmp.cmp(os.path.join(self.kept, name), os.path.join(self.saves, name)):
                    os.remove(os.path.join(self.kept, name))
            self._write(WAITING, names)     # from now on it does, and what is not in there yet is still in its place
            self.sure = self.new = True
        for name in names:
            ours, now = os.path.join(self.kept, name), os.path.join(self.saves, name)
            if not os.path.lexists(ours) and os.path.isfile(now):
                self._bring(now, ours)
        self._drop(DONE)

    def landed(self):
        try:
            waits = self.waiting() is not None
        except OSError:
            waits = True        # the note is in use
        if waits:
            self.due = time.time() + SECONDS_TO_SETTLE

    def tick(self, now):
        if self.due is not None and now > self.due:
            self.due = None
            if not self.put_back(self.sure):
                self.due = now + SECONDS_TO_TRY_AGAIN

    def put_back(self, sure=True):
        """`sure`: what is there now is the other player's. After a crash the player may have made some of their own since, so
        those are kept as well. False if it has to be tried again."""
        self.sure = self.sure and sure
        try:
            waiting = self.waiting()
            if waiting is None:
                self._clear()
                return True
            self.sure = False       # if it does not work now, what is there later may be the player's
            kept = [name for name in self._names(self.kept) if name in waiting]
            if kept:
                os.makedirs(self.saves, exist_ok=True)
            if not sure:
                self._keep_newer(kept, waiting)
            there = self._names(self.saves)
            for name in kept:
                ours, now = os.path.join(self.kept, name), os.path.join(self.saves, name)
                if not os.path.exists(now) or not filecmp.cmp(ours, now):
                    self._bring(ours, now)
            for name in there:
                if name not in waiting:        # the game made it since, and everything that was here before is back
                    os.remove(os.path.join(self.saves, name))
            for name in waiting:            # half a copy
                if os.path.isfile(os.path.join(self.saves, name + '.new')):
                    os.remove(os.path.join(self.saves, name + '.new'))
            if os.path.isfile(self._note(WAITING)):
                os.replace(self._note(WAITING), self._note(DONE))       # from here on they are the player's to change again
            else:
                self._write(DONE, [])
        except OSError as e:
            if str(e) != self.failed:
                self.failed = str(e)
                self.log('could not put the autosaves back yet: %s' % e)
            return False
        self.failed = self.safe = None
        if not self.stay:
            self._clear()
        self.log('put %d autosaves back' % len(kept))
        return True

    def _keep_newer(self, kept, waiting):
        def same(folder, name):
            return os.path.isfile(os.path.join(folder, name)) and filecmp.cmp(
                os.path.join(folder, name), os.path.join(self.saves, name))      # a copy has the date of the file, so few are read
        newer = [name for name in self._names(self.saves) if not (same(self.kept, name) if name in kept else name in waiting)]
        for name in newer:
            if self.safe is not None and same(self.safe, name):
                continue            # from the try before this one
            if self.safe is None or not os.path.isdir(self.safe) or os.path.lexists(os.path.join(self.safe, name)):         # it has changed since
                base = folder = os.path.join(os.path.dirname(self.kept), REPLACED, time.strftime('%Y%m%d-%H%M%S'))
                number = 1
                while os.path.lexists(folder):
                    number += 1
                    folder = '%s-%d' % (base, number)
                os.makedirs(folder)
                self.safe = folder
                self.log('autosaves that are replaced by the player\'s own are kept in %s' % os.path.join(REPLACED, os.path.basename(folder)))
            self._bring(os.path.join(self.saves, name), os.path.join(self.safe, name))

    def _drop(self, name):
        try:
            os.remove(self._note(name))
        except OSError:
            pass

    def _clear(self):
        """Nothing waits, so what is left are copies. By name, and the note last, or half of them would look like a new set."""
        if not real_folder(self.kept):
            return
        try:
            for name in sorted(os.listdir(self.kept)):
                if AUTOSAVE.match(name[:-4] if name.endswith('.new') else name) and os.path.isfile(os.path.join(self.kept, name)):
                    os.remove(os.path.join(self.kept, name))
            for name in (WAITING + '.new', DONE + '.new', DONE):
                if os.path.isfile(self._note(name)):
                    os.remove(self._note(name))
            os.rmdir(self.kept)         # refuses if something else is in it, which does no harm
        except OSError:
            pass


class Beside(object):
    """Other mods keep a file of their own for each save, in folders beside the saves, and write it when the game is asked to save.
    On the joiner's computer that is refused, but they don't know, and put what belongs to the host's world into the player's file.

    From meeting a host until the game closes the player has nothing of their own to save. So the files are copied when that
    begins, and whatever was changed by the end goes back. The list is written last. While we are in the other world it says what
    the files look like there, and its date is moved on: what is newer than that by a minute, the player has made since, without us.
    Nothing is thrown away that may be the player's. It goes to the folder for replaced autosaves instead.
    """
    def __init__(self, folder, log):
        self.log, self.kept, self.next_sign = log, os.path.join(folder, BESIDE), 0.0
        self.saves, self.replaced = os.path.join(os.path.dirname(folder), 'saves'), os.path.join(folder, REPLACED)
        self.now = None         # what the list says, once we are in the other world and wrote it ourselves
        self.unwritten, self.draft, self.unsure, self.skipped = False, False, set(), set()

    def _path(self, name):
        return os.path.join(self.saves, *name.split('/'))

    @staticmethod
    def _draft(path):
        """The list that only got as far as its first name, if it is whole and from a later evening than the one that has the real name.

        With the same date it is the same evening, only with less in it, and the older one still knows whose every copy is."""
        try:
            if os.path.isfile(path) and os.path.getmtime(path) > os.path.getmtime(path + '.new') - 1.0:
                return None
            with io.open(path + '.new', encoding='utf-8') as f:
                known = json.load(f)
        except (FileNotFoundError, ValueError):
            return None
        return known if isinstance(known, dict) and all(isinstance(known.get(key), dict) for key in ('files', 'seen')) else None

    def _list(self):
        """None if there is none. ValueError if it is damaged, OSError if it can't be read right now."""
        path = os.path.join(self.kept, LIST)
        known, self.draft = self._draft(path), True     # one that was written, and could not get its name
        if known is None:
            self.draft = False
            try:
                with io.open(path, encoding='utf-8') as f:
                    known = json.load(f)
            except FileNotFoundError:
                return None
        if isinstance(known, list):         # from an early version
            known = {'files': {name: number for number, name in enumerate(known)}, 'seen': {}, 'from': None}
        if not isinstance(known, dict) or not all(isinstance(known.get(key), dict) for key in ('files', 'seen')):
            raise ValueError('strange list')
        for name, number in known['files'].items():
            if not isinstance(name, str) or '..' in name.split('/') or os.path.isabs(name) or ':' in name or not OF_A_SAVE.search(name.split('/')[-1]) or \
                    number is not None and type(number) is not int:
                raise ValueError('strange list')
        for key, kind in (('aside', dict), ('unsure', list)):
            if not isinstance(known.get(key), kind):
                known[key] = kind()
        return known

    def _write(self, known, stamp=None):
        """Its date means something, so with a stamp it keeps the one it had."""
        path = os.path.join(self.kept, LIST)

        def write():
            with io.open(path + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps(known))
                f.flush()
                os.fsync(f.fileno())
            if stamp is not None:
                os.utime(path + '.new', (stamp, stamp))
            os.replace(path + '.new', path)
        self._patiently(write)

    @staticmethod
    def _patiently(do, tries=4):
        """Another program, such as a virus scanner, may have a file open for a moment."""
        for left in reversed(range(tries)):
            try:
                return do()
            except OSError:
                if not left:
                    raise
                time.sleep(0.1)

    def _find(self):
        """What is there now, with size and date, and what we leave alone because it is too much."""
        found, over, room = {}, [], MOST_BYTES_BESIDE
        for base, folders, files in os.walk(self.saves):
            inside = os.path.relpath(base, self.saves)
            deep = 0 if inside == os.curdir else inside.count(os.sep) + 1
            here = sorted(name for name in folders if deep < DEEPEST_BESIDE and real_folder(os.path.join(base, name)))
            self.skipped.update(os.path.relpath(os.path.join(base, name), self.saves) for name in set(folders) - set(here))
            folders[:] = here
            for name in sorted(files) if deep else ():      # what is not in a folder is the game's
                path = os.path.join(base, name)
                if not OF_A_SAVE.search(name) or A_SAVE.match(name) or os.path.islink(path):
                    continue
                try:
                    state = os.stat(path)
                except OSError:
                    continue
                short = os.path.relpath(path, self.saves).replace(os.sep, '/')
                if state.st_size > min(LARGEST_BESIDE, room) or len(found) >= MOST_BESIDE:
                    over.append(short)
                    continue
                room -= state.st_size
                found[short] = [state.st_size, int(state.st_mtime)]
        return found, over

    def keep(self):
        """Before the host's world comes. Returns the files that could not be copied, so nothing protects them."""
        if self.now is not None:
            return []           # another host, the same evening
        try:
            if os.path.lexists(self.kept) and not real_folder(self.kept):
                return ['all']
            files, unsure = {}, []
            if not self.put_back():
                # Some can't go back yet, but the others need their copy now. Before we use a number again, the list on the disk must not
                # say any more that it is another file's
                before = self._list()
                if before is None or not os.path.isdir(self.saves):
                    return ['all']
                files = {name: number for name, number in before['files'].items() if number is not None}
                unsure = sorted(set(before['unsure']) | self.unsure & set(files))
                self._write(dict(before, files=files, unsure=unsure), os.path.getmtime(os.path.join(self.kept, LIST + ('.new' if self.draft else ''))))
            found, bad = self._find()
            if bad:
                self.log('too much to copy, so left as they are: %s' % ', '.join(bad[:20]))
            if self.skipped:
                self.log('not looked into, because they are links or too deep: %s' % ', '.join(sorted(self.skipped)[:20]))
            self._patiently(lambda: os.makedirs(self.kept, exist_ok=True))
            free = (number for number in range(10000) if number not in taken)
            taken = set(files.values())
            for name in sorted(set(found) - set(files)):
                number = next(free)
                files[name] = number if self._copy(name, number, 4 if len(bad) < 5 else 1) else None
                bad += [name] if files[name] is None else []
            for name in bad:
                files.setdefault(name, None)        # it was there, although we have no copy
            bad += unsure           # our copy is older than what is there now, perhaps, and that can't be copied
            self.now = {'files': files, 'seen': found, 'from': int(time.time()), 'aside': {}, 'unsure': unsure}
            try:
                self._write(self.now)
                self.unwritten = False
            except OSError as e:
                self.unwritten = True       # the copies are good, so we try again every half minute
                self.log('could not write down which files other mods have for each save: %s' % e)
                return ['all']
            return bad
        except (OSError, ValueError) as e:
            self.now = None
            self.log('could not keep the files other mods have for each save: %s' % e)
            return ['all']

    def _copy(self, name, number, tries):
        try:
            self._patiently(lambda: Autosaves._bring_copy(self._path(name), os.path.join(self.kept, '%d.kept' % number)), tries)
            return True
        except OSError as e:
            self.log('could not copy %s: %s' % (name, e))
            return False

    def tick(self, now):
        """We are still in the other world, and what the files look like is its doing."""
        if self.now is not None and now > self.next_sign:
            self.next_sign = now + SECONDS_TO_TRY_AGAIN
            try:
                seen = self._find()[0]
                if seen != self.now['seen'] or self.unwritten:
                    self.now['seen'] = seen
                    self._write(self.now)
                    self.unwritten = False
                else:
                    os.utime(os.path.join(self.kept, LIST), None)
            except OSError:
                pass

    def put_back(self, since=None):
        """Once the game is closed, or when it opens again. False if it has to be tried again. since: when that game
        was open. If the list is from that time, everything until now was done in the other world."""
        problem = None
        for _try in range(4):
            try:
                self._put_back(since)
                return True
            except OSError as e:
                problem = e
            time.sleep(0.1)
        self.log('could not put back the files other mods have for each save: %s' % problem)
        return False

    def _put_back(self, since=None):
        if not real_folder(self.kept):
            return
        if not os.path.isdir(self.saves):
            raise OSError('the folder with the saves is not there')
        try:
            known = self._list()
        except ValueError:
            aside = self._aside()
            try:
                os.replace(self.kept, os.path.join(aside, BESIDE))
            except OSError:
                os.rmdir(aside)
                raise
            self.log('the list of files that other mods keep for your saves is damaged. The copies are in %s' % self._short(aside))
            return
        found, aside, problem, self.unsure = self._find()[0], [], None, set()
        numbers = set(known['files'].values()) if known is not None else set()
        if known is not None:
            stamp = os.path.getmtime(os.path.join(self.kept, LIST + ('.new' if self.draft else '')))
            sure = since is not None and stamp >= since
            until, changed, before = float('inf') if sure else stamp + 2 * SECONDS_TO_TRY_AGAIN, 0, json.dumps(known, sort_keys=True)
            for name, number in sorted(known['files'].items()):
                if number is None:
                    continue
                try:
                    changed += self._one_back(name, number, known, found, until, sure, aside)
                    known['files'][name] = None         # done, also if we have to come again for the others
                except OSError as e:
                    problem = e
            for name in sorted(set(found) - set(known['files'])) if known['from'] is not None else ():
                now = self._path(name)
                try:
                    if os.path.getmtime(now) <= until and (known['seen'].get(name) == found[name] or found[name][1] >= known['from']):
                        self._once_aside(now, name, known, aside)       # there was none, so it is about the other world
                        os.remove(now)
                        changed += 1
                except OSError as e:
                    problem = e
                    known['files'][name] = NONE_BEFORE      # so it is not taken for the player's the next time
            if changed:
                self.log('put %d files back that other mods keep for your saves' % changed)
        for name in sorted(os.listdir(self.kept)) if problem is None else ():
            ours = os.path.join(self.kept, name)
            if name.endswith('.kept') and KEPT_BESIDE.match(name) and int(name[:-5]) not in numbers and os.path.isfile(ours) and \
                    not self._still_there(ours, found):
                self._set_aside(ours, name, aside)      # it is in no list, because that could not be written
                os.remove(ours)
        if aside:
            self.log('what may be yours of those that were replaced is in %s' % self._short(aside[0]))
        if problem is not None:
            if json.dumps(known, sort_keys=True) != before:
                self._write(known, stamp)
            raise problem
        for name in sorted(os.listdir(self.kept), key=lambda name: not name.startswith(LIST)):          # the numbers last
            if KEPT_BESIDE.match(name) and os.path.isfile(os.path.join(self.kept, name)):
                os.remove(os.path.join(self.kept, name))
        self.now = None
        try:
            os.rmdir(self.kept)
        except OSError:
            pass            # something else is in it, which does no harm

    def _one_back(self, name, number, known, found, until, sure, aside):
        """True if it was changed. One that can't go back must not keep the others from it."""
        ours, now = os.path.join(self.kept, '%d.kept' % number), self._path(name)
        if number == NONE_BEFORE:
            if not os.path.isfile(now) or os.path.getmtime(now) > until:
                return False
            self._once_aside(now, name, known, aside)
            os.remove(now)
            return True
        try:
            if not os.path.isfile(ours) or os.path.isfile(now) and filecmp.cmp(ours, now, False):
                return False
            newer = os.path.isfile(now) and os.path.getmtime(now) > until
        except OSError:
            self.unsure.add(name)       # whose it is
            raise
        if not real_folder(os.path.dirname(now)) or newer and name not in known['unsure']:
            self._set_aside(ours, name, aside)          # the player went on without us, or took the mod out
            return False
        if os.path.isfile(now) and (name in known['unsure'] or not sure and known['seen'].get(name) != found.get(name, 0)):
            self._once_aside(now, name, known, aside)   # it is not as we last saw it, so we can't be sure whose it is
        Autosaves._bring_copy(ours, now)
        return True

    def _still_there(self, ours, found):
        """Whether one of the files is the same as this copy, so nothing was changed."""
        size = os.path.getsize(ours)
        return any(state[0] == size and filecmp.cmp(ours, self._path(name), False) for name, state in found.items())

    def _once_aside(self, path, name, known, aside):
        """If it can't be replaced we come again and again, and one copy of it is enough."""
        state = os.stat(path)
        state = [state.st_size, int(state.st_mtime)]
        if known['aside'].get(name) != state:
            self._set_aside(path, name, aside)
            known['aside'][name] = state

    def unheard(self):
        """Once: where the copies are if the list was damaged, because then the saves still have the other world's files."""
        try:
            for folder in sorted(os.listdir(self.replaced)) if os.path.isdir(self.replaced) else ():
                kit = os.path.join(self.replaced, folder, BESIDE)
                if os.path.isdir(kit) and not os.path.exists(os.path.join(kit, TOLD)):
                    io.open(os.path.join(kit, TOLD), 'w').close()
                    return os.path.join(OURS, REPLACED, folder)
        except OSError as e:
            self.log('could not note what the player has been told: %s' % e)

    def _aside(self):
        base = folder = os.path.join(self.replaced, time.strftime('%Y%m%d-%H%M%S'))
        number = 1
        while os.path.lexists(folder):
            number += 1
            folder = '%s-%d' % (base, number)
        os.makedirs(folder)
        return folder

    def _short(self, folder):
        return os.path.join(REPLACED, os.path.basename(folder))

    def _set_aside(self, path, name, aside):
        """Copy a file that may be the player's to the folder for that. All of one time share one, which is made when it is needed."""
        if not aside:
            aside.append(self._aside())
        Autosaves._bring_copy(path, os.path.join(aside[0], name.replace('/', ' - ')))
