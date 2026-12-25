"""Saving, and handing the whole world from one game to the other.

Each time the game leaves a lot it writes a "scratch" save: the save itself, which it also keeps in
memory, and one file per lot with that lot's walls and objects. The next lot is loaded from those.
So one game's world can be packed up, sent over, and swapped in for the other game's scratch save;
that game's next loading screen then opens on it.
"""
import errno
import functools
import glob
import hashlib
import os
import re
import tempfile
import time
import traceback
import zlib

SCRATCH = 0
AUTOSAVE = 0xffffffff
TRIES_AT_ONCE = 7               # to read a file that something else has open, a tenth of a second apart
SECONDS_TO_TRY_AGAIN = 5.0
LOCKED = 3          # the game's word for "not right now", such as during a fire
FULL = 4            # ... and for a full disk
SAVE = 'save'
SLOT_NAME = 'Slot_%08x.save'
SECONDS_FOR_THE_FILE = 3.0      # a saved file may show up a moment after the game says so
HOUSE_NAME = 'zoneObjects-%016x-6.sav'
HOUSE_FILE = re.compile(r'zoneObjects-[0-9a-f]{16}-6\.sav\Z')
# Which save slot a game belongs to never changes hands, or one player's game could save over the other's.
KEPT = ('slot_id', 'slot_name', 'preferred_manual_slot_id', 'preferred_manual_slot_name')


class World(object):
    def __init__(self, may_save, log):
        self.may_save, self.log = may_save, log
        self.skipped = False        # the player asked for a save and did not get one
        self.parcel = None          # {name: bytes}: the world to swap in at our next scratch save
        self.merge = None           # or a function that changes our own world at that moment, and returns {name: bytes} of houses
        self.when_merged = None     # told whether that worked, once
        self.when_swapped = None    # the same for a parcel
        self.before_swap = None     # given the parcel and our own save, right before one takes the place of the other
        self.fresh = False          # the save in memory is how things were when the last lot closed, not older
        self._marks = {}            # {house file: (when it was written, size, mark)}
        self.when_saved = []        # called once, right after the next scratch save
        self.when_loading = None    # called whenever a lot is about to load
        self.mend = None            # given the save it is about to be loaded from, which it may change
        self.asked = False          # the next scratch save is one of ours
        self.waiting = []           # what wants a scratch save as soon as the game is free to make one
        self.next_try = 0.0         # the last one failed, so not before this
        self.failed = 0             # how badly, since the last one that worked. The player hears about it from 2
        self.write_failed = False   # the engine says that the disk did not take the one being made
        self.engine_tells = False   # ... which is only believed once it has also said that one worked
        self.swapped = None         # our own houses, while the joiner's are in their place for a save
        self.unrestored = {}        # ... and those that could not be put back yet
        self.next_restore = 0.0
        self.restore_failed = False
        self.tell = None            # shows the player a notice
        self.before_slot = None     # told that the player is saving, and what to call when it may go on. True if it should wait
        self.while_held = None      # called every turn while it waits, because the game gives nothing else a turn during a save
        self.slot = None            # the slot that is being written
        self.elsewhere = None       # who saves instead if this game may not (saving.py)
        self.after_slot = None      # told (slot, whether it worked) once a slot is on the disk
        self.slot_failed = False    # the engine says that the disk did not take the slot
        self.saves = None           # the folder with the save slots, to see for ourselves what is on the disk
        self.opened = None          # the slot our player has opened, until the lot is there
        self.current = None         # the slot this game belongs to, 0 if it was never saved. Only the main menu leads to another
        self.travelling = False     # our lot closes because our player goes to another one
        self.part_failed = False    # the slot that is being written gets our world only, because the two could not be put together
        self.for_slot = None        # given the save a slot is about to get; may return another one to write instead

    # --- hooks ---------------------------------------------------------------
    def install(self):
        import game_services
        import persistence_module
        import services
        from services.persistence_service import PersistenceService
        scratch = PersistenceService.save_to_scratch_slot_gen
        fill = PersistenceService._fill_and_send_save_game_protobufs_gen
        caches, stay, save_game = PersistenceService.build_caches, game_services.disable_shutdown, PersistenceService._save_game_gen
        operate, saving = persistence_module.run_persistence_operation, persistence_module.PersistenceOpType.kPersistenceOpSave

        @functools.wraps(scratch)
        def save_to_scratch_slot_gen(service, timeline):
            self.write_failed, ours, self.asked = False, self.asked, False
            result = yield from scratch(service, timeline)
            if result or self.write_failed:     # what the game has in memory may be half written
                self._not_saved(service, result or 'the disk did not take it', ours)
            else:
                self._saved(service, ours)
            return result

        @functools.wraps(save_game)
        def _save_game_gen(service, timeline, data, *args, **kwargs):
            if data.slot_id == SCRATCH:
                return (yield from save_game(service, timeline, data, *args, **kwargs))
            if data.slot_id != AUTOSAVE and not self.may_save and self.elsewhere is not None:
                return (yield from self._save_elsewhere(save_game, service, timeline))
            self.slot_failed, before = False, self._on_disk(data.slot_id)
            result = yield from save_game(service, timeline, data, *args, **kwargs)
            if not result[0] and self.may_save and before is not None and not self.slot_failed:
                yield from self._look_at_disk(timeline, data.slot_id, before)
            worked = not result[0] and not self.slot_failed and self.may_save
            if self.after_slot is not None:
                try:
                    self.after_slot(data.slot_id, worked)
                except Exception:
                    self.log(traceback.format_exc())
            if self.slot_failed and not result[0]:      # the game itself doesn't look, and would say that it was saved
                return FULL, service._get_failure_reason_for_result_code(FULL, None)
            return result

        @functools.wraps(fill)
        def fill_and_send(service, timeline, slot_id, slot_name, *args, **kwargs):
            if self.may_save:
                if slot_id not in (SCRATCH, AUTOSAVE) and self.before_slot is not None:
                    return self._ask_first(fill, service, timeline, slot_id, slot_name, *args, **kwargs)
                return fill(service, timeline, slot_id, slot_name, *args, **kwargs)
            if slot_id != SCRATCH:
                self.log('asked to save slot %s, kept it as it was' % slot_id)
                self.skipped = self.skipped or slot_id != AUTOSAVE
            return fill(service, timeline, SCRATCH, 'scratch')      # and no autosave beside it

        @functools.wraps(operate)
        def run_persistence_operation(kind, data, slot, done=None, *args, **kwargs):
            if kind == saving and slot != SCRATCH and not self.may_save:
                raise RuntimeError('Housemates: this game may not write save slot %s' % slot)
            if kind == saving and slot != SCRATCH and self.for_slot is not None:
                self.slot, self.part_failed = slot, False
                try:
                    data, done = self._for_both(data, done)
                except Exception:
                    self.part_failed = True
                    self.log(traceback.format_exc())    # better a save without it than none
                done = self._watch_slot(done)
            elif kind == saving and slot == SCRATCH and done is not None:
                done = self._watch(done)
            try:
                return operate(kind, data, slot, done, *args, **kwargs)
            except Exception:
                self._swap_back()
                raise

        @functools.wraps(caches)
        def build_caches(service):
            try:
                self.restore_houses()
                if self.when_loading is not None:
                    self.when_loading()
                if self.mend is not None:
                    self.mend(service.get_save_game_data_proto())
                about = service.get_save_slot_proto_buff()      # in a copied file only the second number is right
                if self.current is None:        # else our player has had it open all along, and only this lot is loaded again
                    self.opened = about.slot_id if about.slot_id == AUTOSAVE else about.preferred_manual_slot_id or None
                    self.current = about.preferred_manual_slot_id or 0
            except Exception:
                self.log(traceback.format_exc())    # never stand in the way of a loading screen
            return caches(service)

        @functools.wraps(stay)
        def disable_shutdown():
            """Travelling keeps the Sims in memory. A new world has to be read from the start instead."""
            self.travelling = True
            if self.parcel is None and (self.merge is None or services.get_persistence_service().is_save_locked()):
                stay()              # while saving is locked nothing can be merged, and they would be lost
        PersistenceService.save_to_scratch_slot_gen = save_to_scratch_slot_gen
        PersistenceService._fill_and_send_save_game_protobufs_gen = fill_and_send
        PersistenceService._save_game_gen = _save_game_gen
        PersistenceService.build_caches = build_caches
        persistence_module.run_persistence_operation = run_persistence_operation
        game_services.disable_shutdown = disable_shutdown

    def _watch(self, done):
        """The game wakes up when its disk is done, but does not look at whether that worked."""
        @functools.wraps(done)
        def watched(*answer, **kwargs):
            if len(answer) > 1 and answer[1] is not None:
                self.engine_tells = self.engine_tells or bool(answer[1])
                self.write_failed = self.engine_tells and not answer[1]
            return done(*answer, **kwargs)
        return watched

    def _watch_slot(self, done):
        if done is None:
            return None

        @functools.wraps(done)
        def watched(*answer, **kwargs):
            if len(answer) > 1 and answer[1] is not None:
                self.engine_tells = self.engine_tells or bool(answer[1])
                self.slot_failed = self.slot_failed or self.engine_tells and not answer[1]
            return done(*answer, **kwargs)
        return watched

    def _on_disk(self, slot):
        """What the file of a slot looks like from the outside, () if there is none, or None if we can't tell."""
        if self.saves is None or not os.path.isdir(self.saves):
            return None
        try:
            about = os.stat(os.path.join(self.saves, SLOT_NAME % slot))
        except OSError as e:
            return () if e.errno == errno.ENOENT else None
        return about.st_mtime_ns, about.st_size, about.st_ino

    def _look_at_disk(self, timeline, slot, before):
        """The engine says that a slot was written even if it could not touch the file. So see whether the file has changed."""
        same, until = lambda: self._on_disk(slot) == before, time.time() + SECONDS_FOR_THE_FILE
        if same():
            def watch(go_on):
                return lambda: go_on() if time.time() > until or not same() else None
            yield from self._hold(timeline, watch)
            if same():
                self.slot_failed = True
                self.log('slot %s was not written, although the game says so' % slot)

    def _hold(self, timeline, wait_for):
        """Let the save wait until somebody calls what `wait_for` is given. False from it: no need to. Or a function to call every
        turn. The game waits for its disk the same way, and meanwhile nothing but the save and our own messages get a turn."""
        import element_utils
        element = element_utils.soft_sleep_forever()
        try:
            wait = wait_for(element.trigger_soft_stop)
        except Exception:
            wait = self.log(traceback.format_exc())
        if not wait:
            return
        turns, ours = timeline.per_simulate_callbacks, [turn for turn in (self.while_held, wait) if callable(turn)]
        turns.extend(ours)
        try:
            yield from element_utils.run_child(timeline, element)
        finally:
            for turn in ours:
                if turn in turns:
                    turns.remove(turn)

    def _save_elsewhere(self, save_game, service, timeline):
        """Our player has pressed Save, but the save is on the other computer. Ends when it is there, or with the reason why not."""
        from sims4.localization import LocalizationHelperTuning
        refused = lambda text: (LOCKED, LocalizationHelperTuning.get_raw_text(str(text)))
        why = self.elsewhere.refuse()
        if why is not None:
            self.log('not saved: %s' % why)
            return refused(why)
        if self.elsewhere.needs_copy():
            from services.persistence_service import SaveGameData
            result = yield from save_game(service, timeline, SaveGameData(SCRATCH, 'scratch', True, None), check_cooldown=False)
            if result[0]:
                return result
            self.fresh = True

        def send(go_on):
            self.elsewhere.send(go_on)
            return True
        yield from self._hold(timeline, send)
        worked, text = self.elsewhere.result()
        self.log('the host has saved' if worked else 'not saved: %s' % text)
        return (0, None) if worked else refused(text)

    def _ask_first(self, fill, service, timeline, *args, **kwargs):
        """The player's own save, held until the joiner's part of the world is here."""
        yield from self._hold(timeline, self.before_slot)
        return (yield from fill(service, timeline, *args, **kwargs))

    def _for_both(self, data, done):
        """What to write into a slot instead, and what to call afterwards: our own houses are only swapped for that long."""
        both = self.for_slot(data)
        if both is None:
            return data, done
        data, houses = both
        self.restore_houses()
        if self.unrestored:
            raise OSError('our own houses are not back in place yet')
        before = {name: self._read(name) for name in houses}
        try:
            self.put_houses(houses)
        except Exception:
            self.unrestored = before
            self.restore_houses()
            raise

        self.swapped = before

        def written(*args, **kwargs):
            self._swap_back()
            return done(*args, **kwargs) if done is not None else None
        return data, written

    def _swap_back(self):
        if self.swapped is not None:
            self.unrestored, self.swapped = self.swapped, None
            self.restore_houses()

    def restore_houses(self):
        """Our own houses, back where the joiner's were for as long as a save took. Tried again until it works."""
        if not self.unrestored:
            return
        try:
            self.put_houses(self.unrestored)
        except Exception:
            self.next_restore = time.time() + SECONDS_TO_TRY_AGAIN
            if not self.restore_failed:
                self.restore_failed = True
                self.log('could not put our own houses back yet\n' + traceback.format_exc())
            return
        if self.restore_failed:
            self.log('our own houses are back')
        self.unrestored, self.restore_failed = {}, False

    def _not_saved(self, service, why, ours=False):
        """The game could not write its scratch save, so nothing may be made from it."""
        self.fresh = False
        self.log('the game could not make its scratch save: %s' % why)
        if ours:
            pass
        elif self.parcel is not None:
            self._swap_in(service)      # whole by itself, and needs nothing of ours
        elif self.merge is not None:
            done, self.merge, self.when_merged = self.when_merged, None, None
            if done is not None:
                done(False)
        self._try_later(0 if why == LOCKED else 2)

    def _try_later(self, how_bad):
        jobs, self.when_saved = self.when_saved, []
        before, self.failed = self.failed, self.failed + (how_bad if jobs else 0)
        if before < 2 <= self.failed and self.tell is not None:
            self.tell('The game could not write its working save, so the other player has to wait. Is the disk full? '
                      'It is tried again every few seconds.')
        self.waiting, self.next_try = jobs + self.waiting, time.time() + SECONDS_TO_TRY_AGAIN

    def _saved(self, service, ours=False):
        """`ours`: we asked for this save ourselves, see tick. The lot stays open after it and is written down once more when it closes,
        over whatever we would put there now. So another world waits for that one."""
        self.fresh = True
        if ours:
            pass
        elif self.parcel is not None:
            self._swap_in(service)
        elif self.merge is not None:
            self._merge_in(service)
        jobs, self.when_saved, self.next_try, self.failed = self.when_saved, [], 0.0, 0
        for done in jobs:
            try:
                done()
            except Exception:
                self.log(traceback.format_exc())    # the others still get their turn

    def landed(self):
        """A lot has loaded. What still waits for the save before that never got it, and must not go into a later one."""
        if self.parcel is not None:
            self.log('the last lot closed without a save, so the other game\'s world is not in')
            self.parcel = None
            self.swap_done(False)
        if self.merge is not None:
            self.log('the last lot closed without a save, so the two games are not put together')
            done, self.merge, self.when_merged = self.when_merged, None, None
            if done is not None:
                done(False)

    # --- a scratch save of our own accord -------------------------------------
    def save_then(self, done):
        self.waiting.append(done)

    def forget(self):
        """Another game is about to be loaded, or another side taken, so whoever was waiting for a save has no use for it."""
        self.waiting, self.when_saved = [], []
        self.parcel = self.merge = self.when_merged = self.when_swapped = self.before_swap = None

    def tick(self):
        now = time.time()
        if self.unrestored and now >= self.next_restore:
            self.restore_houses()
        if not self.waiting and not self.when_saved or now < self.next_try:
            return
        import services
        service = services.get_persistence_service()
        if self.when_saved:
            if service.save_timeline is None:       # it is over, and never got as far as telling us
                self.log('the scratch save broke off')
                self.asked = False
                self._try_later(1)      # or another save took its place, which happens and does no harm
            return
        if self.parcel is not None or self.merge is not None:
            return      # we are about to leave, and that makes a save
        if service.save_timeline is None and not service.is_save_locked():
            self.when_saved, self.waiting = self.waiting, []
            self.asked = True       # not as an argument: other mods hook that function too
            service.save_using(service.save_to_scratch_slot_gen)

    # --- packing and unpacking --------------------------------------------------
    @staticmethod
    def folder():
        """The running game's scratch folder: of all that are there, the one written to last."""
        places = {os.environ.get(name) for name in ('TMPDIR', 'TEMP', 'TMP')} | {tempfile.gettempdir()}
        saves = []
        for place in filter(None, places):
            saves += glob.glob(os.path.join(glob.escape(place), 'Electronic Arts', '*', 'scratch', '*', 'savegame-*.sav'))      # the game has another name in some languages
        return os.path.dirname(max(saves, key=os.path.getmtime)) if saves else None

    def pack(self, zone_ids=(), edit=None):
        """The save as it is in memory, and the houses on these lots as they were last written down.

        `edit` may change the copy that is packed. Our own stays as it is.
        """
        import services
        save = services.get_persistence_service().get_save_game_data_proto()
        if edit is not None:
            ours, save = save, type(save)()
            save.CopyFrom(ours)
            edit(save)
        files = {SAVE: save.SerializeToString()}
        for zone_id in set(zone_ids):
            house = self.house(zone_id)
            if house is None:
                self.log('no house file for lot %d' % zone_id)
            else:
                files[HOUSE_NAME % zone_id] = house
        return files

    @staticmethod
    def home_of(household_id):
        """Where this household lives, from the save in memory: 0 if nowhere, None if there is no such household."""
        import services
        for home in services.get_persistence_service().get_save_game_data_proto().households:
            if home.household_id == household_id:
                return home.home_zone
        return None

    def house(self, zone_id):
        return self._read(HOUSE_NAME % zone_id)

    def unreadable(self, zone_ids):
        """The lots whose house is there, but can't be read."""
        bad = set()
        for zone_id in zone_ids:
            try:
                self.house(zone_id)
            except OSError:
                bad.add(zone_id)
        return bad

    def _read(self, name):
        path = os.path.join(self.folder() or '', name)
        if not os.path.exists(path):
            return None
        for left in range(TRIES_AT_ONCE, -1, -1):
            try:
                with open(path, 'rb') as f:
                    return f.read()
            except OSError:
                if not left:
                    raise
                time.sleep(0.1)     # a virus scanner may be looking at it

    def put_houses(self, houses):
        """Lots that are not loaded here, into our scratch folder. None takes one of them out again."""
        for name, data in houses.items():
            path = os.path.join(self.folder(), name)
            if data is None:
                if HOUSE_FILE.match(name) and os.path.exists(path):
                    os.remove(path)
                continue
            with open(path + '.back', 'wb') as f:       # not .new, which _write may be using
                f.write(data)
            try:
                os.replace(path + '.back', path)
            except OSError:
                os.remove(path + '.back')
                raise

    def house_mark(self, zone_id, folder=None):
        """Tells two versions of a lot apart. None if there is no file for it."""
        name = HOUSE_NAME % zone_id
        path = os.path.join(folder or self.folder() or '', name)
        try:
            about = os.stat(path)
            if self._marks.get(name, (None,))[0] != (path, about.st_mtime, about.st_size):
                with open(path, 'rb') as f:
                    mark = '%x-%x' % (about.st_size, zlib.crc32(f.read()) & 0xffffffff)
                self._marks[name] = (path, about.st_mtime, about.st_size), mark
            return self._marks[name][1]
        except OSError:
            return None

    def house_marks(self):
        """The same for every lot there is, so the joiner can tell which of theirs are not ours."""
        folder = self.folder()
        zones = [int(name[12:28], 16) for name in (os.listdir(folder) if folder else ()) if HOUSE_FILE.match(name)]
        away = set(self.swapped or ()) | set(self.unrestored)      # the joiner's are in their place
        # one that is in use for a moment must not look like a lot that has no file at all, so it gets a mark that fits nothing
        return {str(zone_id): self.house_mark(zone_id, folder) or 'in use at %.6f' % time.time() for zone_id in zones if HOUSE_NAME % zone_id not in away}

    def walls(self, zone_id):
        """A fingerprint of a lot's walls, floors and roofs, to tell whether they changed. False if the file can't be read now."""
        try:
            house = self.house(zone_id)
        except OSError as e:
            self.log('the walls of lot %d can\'t be looked at right now: %s' % (zone_id, e))
            return False
        if house is None:
            return None
        from protocolbuffers import FileSerialization_pb2
        message = FileSerialization_pb2.ZoneObjectData()
        try:
            message.ParseFromString(house)
        except Exception as e:      # this is asked while a lot loads, and that has to go on
            self.log('the file of lot %d can\'t be read: %r' % (zone_id, e))
            return False
        return hashlib.sha256(b'|'.join(message.architecture_data)).hexdigest()

    def sound(self, files, household_id):
        """Whether this is a whole world with our household in it, before it gets anywhere near ours. None: with any."""
        import services
        try:
            save = type(services.get_persistence_service().get_save_game_data_proto())()
            save.ParseFromString(files[SAVE])
            if save.sims and (household_id is None or any(home.household_id == household_id for home in save.households)):
                return True
            self.log('a world without our household in it: %d Sims' % len(save.sims))
        except Exception:
            self.log('a world that can\'t be read\n' + traceback.format_exc())
        return False

    def _swap_in(self, service):
        files, self.parcel = self.parcel, None
        save = service.get_save_game_data_proto()
        before, self.before_swap = self.before_swap, None
        if before is not None:
            before(files, save)
        ours = {name: getattr(save.save_slot, name) for name in KEPT if save.save_slot.HasField(name)}
        try:
            new = type(save)()
            new.ParseFromString(files[SAVE])
            if not new.sims:
                raise ValueError('no Sims in it')
            for name in KEPT:
                if name in ours:
                    setattr(new.save_slot, name, ours[name])
                else:
                    new.save_slot.ClearField(name)
            self._write(service, new, {name: data for name, data in files.items() if HOUSE_FILE.match(name)})
        except Exception:
            self.log('could not load the other game\'s world, ours stays as it was\n' + traceback.format_exc())
            worked = False
        else:
            self.log('loading the other game\'s world: %d files, %d bytes' % (len(files), sum(map(len, files.values()))))
            worked = True
        self.swap_done(worked)

    def swap_done(self, worked):
        done, self.when_swapped = self.when_swapped, None
        if done is not None:
            done(worked)

    def _merge_in(self, service):
        merge, self.merge = self.merge, None
        done, self.when_merged = self.when_merged, None
        save = service.get_save_game_data_proto()
        copy = type(save)()
        copy.CopyFrom(save)
        try:
            self._write(service, copy, merge(copy))
            worked = True
        except Exception:
            self.log('the merge failed, our world stays as it was\n' + traceback.format_exc())
            worked = False
        if done is not None:
            done(worked)

    def _write(self, service, new, houses):
        """Make `new` the save in memory, and bring the scratch folder and the game's lookups in line with it.

        Everything is on disk before anything is replaced, so running out of room leaves our own world whole.
        """
        save, folder, files = service.get_save_game_data_proto(), self.folder(), dict(houses)
        for path in glob.glob(os.path.join(folder, 'savegame-*.sav')):
            files[os.path.basename(path)] = new.SerializeToString()
        before, moved = type(save)(), []
        before.CopyFrom(save)
        try:
            for name, data in files.items():
                with open(os.path.join(folder, name + '.new'), 'wb') as f:
                    f.write(data)
            save.CopyFrom(new)
            service.build_caches()
            for name in files:
                path = os.path.join(folder, name)
                if os.path.exists(path):
                    os.replace(path, path + '.was')
                    moved.append(path)
                os.replace(path + '.new', path)
            self.unrestored = {name: data for name, data in self.unrestored.items() if name not in files}
        except Exception:
            save.CopyFrom(before)
            service.build_caches()
            for path in moved:          # all of our own again, not half of them
                try:
                    os.replace(path + '.was', path)
                except OSError:
                    self.log('could not bring back %s' % os.path.basename(path))
            for name in files:
                if os.path.exists(os.path.join(folder, name + '.new')):
                    os.remove(os.path.join(folder, name + '.new'))
            raise
        for path in moved:
            try:
                os.remove(path + '.was')
            except OSError:
                pass            # the game empties that folder
