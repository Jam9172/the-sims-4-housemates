"""Saving for both players, so either can close the game without thinking about the other.

Only the host's computer writes the save. The joiner's own Save button works all the same: it sends what they did, has the host's
game save, and says "saved" once that is really on the host's disk. If it can't be done, the game's save window says why, and
"Save and Exit" doesn't exit. The host's game also makes an autosave now and then, and as soon as the other player is gone. If an
evening ends without a save, the host is told about that one the next time they open the game.
"""
import io
import filecmp
import json
import os
import shutil
import time

from housemates.world import AUTOSAVE, SCRATCH

RECORD = 'evening.json'
RESCUED = os.path.join('apart-backups', 'evening-autosave.save')        # a copy of it, because the game makes autosaves of its own
REPLACED = os.path.join('apart-backups', 'replaced-autosave.save')     # what was in its place, should they want that one after all
AUTOSAVE_FILE = 'Slot_ffffffff.save'
HOST, JOIN = 'host', 'join'
SECONDS_FOR_THE_HOST = 75.0         # the joiner waits this long for the answer once the host has everything
SECONDS_TO_SEND = 180.0             # ... and until then this long, because our part of the world goes first
SECONDS_TO_FIND_A_MOMENT = 45.0     # the host tries this long, for example during a fire
SECONDS_NEWEST = 45.0               # a joiner's copy that came just now has everything in it
SECONDS_BETWEEN_AUTOSAVES = 600.0
SECONDS_EARLY = 180.0                # an autosave holds the game up for a second or two. While it is paused, nobody sees that
SECONDS_BEFORE_AUTOSAVE = 3.0       # after the other player has gone
SECONDS_AFTER_LANDING = 10.0        # until the loading screen is really gone. The game doesn't listen before that
SECONDS_FOR_AN_AUTOSAVE = 30.0      # after that it isn't coming
TRIES_TO_AUTOSAVE = 3
SECONDS_PAUSED = 2.0                # not in the moment they press it, because they may only be looking
SECONDS_ENOUGH = 60.0               # nothing much can have happened since a save before that
SAFE = 'Saved for both of you. You can both close the game now.'
SAFE_BUT = 'Saved for both of you. But leave your own game open: it still keeps what you did in another save or game, until that one is opened.'
BUILDING = 'The other player is still building or in Create a Sim, and that is not in the save. Save again when they are done.'
NO_AUTOSAVE = 'The autosave for both of you could NOT be written. Is the disk of this computer full? Free up some space, then press Save.'
NOT_ALL = 'Saved, but what the other player did last is not in it yet. Leave both games open, and save again in a moment.'


class Saving(object):
    def __init__(self, mirror):
        self.mirror = mirror
        self.waits = None           # joiner: (until when, what then): our player pressed Save, and the host is at it
        self.answer = None          # ... and how it went: (whether it worked, what to say)
        self.number = 0             # which press of the button we wait for, so that a late answer isn't taken for another one
        self.wanted = None          # host: until when we try to save for the joiner
        self.under_way = False      # ... and that save is running
        self.asked_for, self.next_one = None, False     # their number, and whether they pressed it again during that
        self.shared = False         # host: there is something of both players that no save has yet
        self.last = time.time()     # host: the last save or autosave
        self.next_auto = None       # host: an autosave is due then, because the other player is gone
        self.asked = None           # host: when we asked for one that isn't there yet
        self.missed = 0             # ... and how many never came
        self.visit, self.landed = None, 0.0     # which lot this is, and since when
        self.told = False           # about an evening that ended without a save
        self.rescue = False         # the autosave of that evening is the only one that has it, and our player has opened the save before it
        self.failing = False        # the last autosave could not be written, and our player knows
        self.reminded = False       # joiner: that they still keep something, when they wanted to save and close the game
        self.record = None
        world = mirror.world
        world.elsewhere, world.after_slot = self, self.done
        world.saves = os.path.join(os.path.dirname(mirror.link.folder), 'saves')

    def switched(self):
        self.finish(False, 'You are no longer in that game.')
        self.wanted, self.under_way, self.next_auto, self.asked, self.next_one = None, False, None, None, False

    def left(self):
        """Our player is at the main menu, so whatever they open next is another evening. Its autosaves must not take the place of the
        last one of this evening, which may be the only place that has all of it."""
        self.switched()
        self.put_back()
        self.shared = self.rescue = self.failing = False

    # --- the joiner's Save button --------------------------------------------------------
    def refuse(self):
        """Why this game can't save, or None if the host can do it."""
        mirror = self.mirror
        if mirror.role != JOIN:
            return 'You joined someone else\'s game before, so nothing can be saved here until you restart the game.' if mirror.joined \
                else 'Housemates is in test mode, so nothing is saved.'
        if not mirror.linked:
            return 'You are not connected to the other player right now, and the game is saved on their computer. Leave this game open ' \
                   'until the connection is back, then save again.'
        if mirror.their_away:
            return 'The other player is in a loading screen. Save again in a moment.'
        if mirror.handover.errand is not None or mirror.handover.asked_to_build:
            return 'What you are building is only saved when you are done. Close build mode or Create a Sim first, then save again.'
        return None

    def needs_copy(self):
        """Whether we have a part of the world that the host doesn't."""
        apart = self.mirror.apart
        return apart.on and apart.landed and not apart.homeward

    def send(self, go_on):
        """Our part is written down. Send it, and have the host save."""
        self.number += 1
        self.answer, self.waits = None, (time.time() + SECONDS_TO_SEND, go_on)
        if self.needs_copy():
            self.mirror.apart.send_now()
        self.mirror.link.send({'t': 'save', 'n': self.number})
        self.mirror.log('asked the host to save')

    def finish(self, worked, text=None):
        waits, self.waits = self.waits, None
        if waits is not None:
            self.answer = worked, text
            waits[1]()

    def result(self):
        answer, self.answer = self.answer, None
        if answer is not None and answer[0] and self.mirror.elsewhere and not self.reminded:
            self.reminded = True        # only a save that didn't work keeps the game from closing after Save and Exit
            return False, SAFE_BUT + ' If you want to close it anyway, save once more.'
        return answer or (False, 'That did not work. Save again in a moment.')

    # --- the host saves for both ----------------------------------------------------------
    def receive(self, message):
        kind, mine = message.get('t'), message.get('n') in (None, self.number)      # an older host doesn't number its answers
        if kind == 'save' and self.mirror.role == HOST:
            self.asked_for = message.get('n')
            self.mirror.link.send({'t': 'saving', 'n': self.asked_for})
            if self.under_way:
                self.next_one = True        # what they did since the last time may not be in this one
            else:
                self.wanted = self.wanted or time.time() + SECONDS_TO_FIND_A_MOMENT
        elif kind == 'saving' and self.mirror.role == JOIN and mine and self.waits is not None:
            self.waits = time.time() + SECONDS_FOR_THE_HOST, self.waits[1]
        elif kind == 'saved' and self.mirror.role == JOIN and mine:
            self.finish(message.get('ok') is True, message.get('text'))

    def reply(self, worked, text=None):
        self.wanted, self.under_way = None, False
        if self.next_one:
            self.next_one, self.wanted = False, time.time() + SECONDS_TO_FIND_A_MOMENT      # they only wait for that one now
            return
        self.mirror.link.send({'t': 'saved', 'ok': worked, 'text': text, 'n': self.asked_for})

    def why_not_now(self):
        import services
        mirror, service = self.mirror, services.get_persistence_service()
        if mirror.zone_id is None or mirror.handover.going or mirror.apart.pending is not None or mirror.apart.held is not None:
            return 'The other player is in a loading screen. Save again in a moment.'
        if service.is_save_locked():
            return 'The game can\'t save at this moment, for example because of a fire. Save again when that is over.'
        if service.save_timeline is not None:
            return 'The other game is busy saving. Save again in a moment.'
        return None

    def save_for_them(self, now):
        import services
        if not self.mirror.world.may_save:
            return self.reply(False, 'The other player\'s game can\'t save anything until they restart it.')
        if self.rescue:
            self.mirror.tell('The other player wants to save. That would give up the evening that is only in the autosave, so it is up to '
                             'you: go to the main menu and pick Autosave, or save here yourself to go on from this.')
            return self.reply(False, 'Your last evening was not saved, and the other player has to decide first whether you go on from the '
                                     'autosave of it. If they save once themselves, you can save here too.')
        why = self.why_not_now()
        if why is not None:
            return self.reply(False, why) if now > self.wanted else None
        service = services.get_persistence_service()
        about = service.get_save_slot_proto_buff()
        slot = about.preferred_manual_slot_id
        if slot in (None, SCRATCH, AUTOSAVE):
            return self.reply(False, 'The other player has not saved this game yet, so their computer doesn\'t know where to put it. They '
                                     'have to save once themselves.')
        from services.persistence_service import SaveGameData
        self.under_way = True
        self.mirror.log('saving for the joiner, in slot %d' % slot)
        service.save_using(service.save_game_gen, SaveGameData(slot, about.preferred_manual_slot_name, True, None),
                           send_save_message=False, check_cooldown=False)

    def done(self, slot, worked):
        """A save slot was written, or not. This is the disk's answer, not only the game's."""
        mirror, now, ours = self.mirror, time.time(), self.under_way
        if mirror.role == JOIN:
            return
        if slot == AUTOSAVE:
            self.asked, self.missed = None, 0
            if worked and mirror.world.current == 0:
                self.decided()      # of a new game that was never saved, so it is the only place that has it
            if worked and (mirror.world.merge is not None or mirror.world.parcel is not None):
                self.last, self.next_auto = now - SECONDS_ENOUGH, now       # the game made it just before the joiner's part comes in
            elif worked:
                self.last, self.next_auto = now, None
                if self.shared and not self.rescue and not mirror.world.part_failed:
                    self.note(autosaved=now)
                    mirror.log('made an autosave for both')
            else:
                self.last, self.next_auto = now, None       # the next one is due as always, not in the next turn
                mirror.log('the autosave could not be written')
                if self.shared and not self.failing:
                    mirror.tell(NO_AUTOSAVE)
            self.failing = not worked
            return
        if worked:
            self.decided()          # they go on from here
            mirror.apart.saved_in(slot)
            self.last, self.next_auto, whole = now, None, self.whole(now)
            self.note(saved=now)
            self.shared = self.shared and not whole
        else:
            whole = False
        if mirror.role != HOST or not mirror.linked and not ours:
            return
        if whole:
            mirror.tell(SAFE)
            mirror.link.send({'t': 'tell', 'text': SAFE})
        elif worked and not mirror.apart.lacking:
            mirror.tell(BUILDING if mirror.handover.loan is not None else NOT_ALL)
        if ours:
            self.reply(whole, None if whole else
                       'The other computer could not write the save. Is its disk full? Leave the game open, and save again.' if not worked else
                       'What you were building is not in the save yet. Save again in a moment.' if mirror.handover.loan is not None else
                       'The other player is in your house, so what you have built there is not in the save. Everything else is. Ask them to '
                       'go somewhere else, then save again.' if mirror.apart.lacking == 'house' else
                       'Your part could not be added to the save yet. Leave the game open, and save again in a moment.')
        if not worked:
            mirror.tell('The game could NOT be saved. Is the disk full? Leave the game open on both computers, and save again.')

    def whole(self, now):
        """Whether what the joiner has done is in the save that was just written."""
        mirror, apart = self.mirror, self.mirror.apart
        if mirror.handover.loan is not None or apart.pending is not None or apart.held is not None or apart.merging is not None or \
                mirror.world.merge is not None or mirror.world.part_failed or apart.lacking or apart.stray or apart.awaited():
            return False
        return apart.stuck is None and (not apart.on or apart.latest is not None and now - apart.latest_at < SECONDS_NEWEST)

    def heard_safe(self, text):
        """Joiner: the host says that all is saved. That is so, but we may keep something for another save or another host."""
        return SAFE_BUT if text == SAFE and self.mirror.role == JOIN and self.mirror.elsewhere else text

    # --- autosaves ------------------------------------------------------------------------
    def lost(self):
        """The other player is gone, for a moment or for good."""
        self.finish(False, 'The connection was lost, so it is not sure that this was saved. Leave this game open until it is back, then '
                           'save again.')
        self.wanted, self.under_way = None, False
        if self.mirror.role == HOST and self.shared:
            self.next_auto = time.time() + SECONDS_BEFORE_AUTOSAVE

    def autosave(self):
        """The game's own screen makes it, because it knows how. Only ours: the joiner's would do the same."""
        from protocolbuffers import Distributor_pb2, DistributorOps_pb2, S4Common_pb2
        mirror = self.mirror
        message, value = Distributor_pb2.ViewUpdate(), S4Common_pb2.BoolValue()
        value.value = True
        entry = message.entries.add()
        entry.primary_channel.id.manager_id = entry.primary_channel.id.object_id = 0
        op = entry.operation_list.operations.add()
        op.type, op.data = DistributorOps_pb2.Operation.REQUEST_AUTOSAVE, value.SerializeToString()
        mirror._send(mirror._client().id, mirror.ids['view'], message.SerializeToString())
        mirror.log('asked for an autosave')

    def tick(self, now):
        mirror = self.mirror
        if self.waits is not None and now > self.waits[0]:
            self.finish(False, 'The other computer did not answer, so it is not sure that this was saved. Leave this game open, and try again.')
        if mirror.role != HOST:
            return
        if self.under_way:
            import services
            if services.get_persistence_service().save_timeline is None and self.under_way:
                self.reply(False, 'The other game could not finish saving. Save again in a moment.')
        elif self.wanted is not None:
            self.save_for_them(now)
        if mirror.streaming or mirror.apart.on and mirror.apart.heard:
            self.shared = True
        if self.visit != mirror.visits:
            self.visit, self.landed = mirror.visits, now
        if self.asked is not None:
            if now - self.asked < SECONDS_FOR_AN_AUTOSAVE:
                return
            mirror.log('there was no autosave')
            self.asked, self.missed, self.next_auto = None, self.missed + 1, now
            if self.missed >= TRIES_TO_AUTOSAVE:
                self.last, self.next_auto, self.missed = now, None, 0
        due = self.next_auto if self.next_auto is not None else self.last + SECONDS_BETWEEN_AUTOSAVES
        if now < due and self.next_auto is None and now >= due - SECONDS_EARLY and mirror.paused_for(now, SECONDS_PAUSED) and \
                mirror.paused_since > self.last:        # else nothing has happened since the last one
            due = now
        if now < due or not self.shared or self.rescue or not mirror.world.may_save or self.wanted is not None:
            return
        if now - self.last < SECONDS_ENOUGH:
            self.next_auto = None
        elif not mirror.building and now - self.landed >= SECONDS_AFTER_LANDING and self.why_not_now() is None:
            self.asked, self.next_auto = now, None
            self.autosave()

    # --- an evening that ended without a save ----------------------------------------------
    def path(self):
        return os.path.join(self.mirror.link.folder, RECORD)

    def read(self):
        if self.record is None:
            try:
                with io.open(self.path(), encoding='utf-8') as f:
                    record = json.load(f)
                self.record = {name: record[name] for name in ('slot', 'saved', 'autosaved', 'rescue') if type(record.get(name)) in (int, float)}
            except (OSError, ValueError, TypeError, AttributeError):
                self.record = {}
        return self.record

    def note(self, **news):
        import services
        slot = services.get_persistence_service().get_save_slot_proto_buff().preferred_manual_slot_id
        record = self.read()
        if record.get('slot') != slot:
            record = {'slot': slot}
        if not self.shared and 'autosaved' not in record:
            return                      # our player has only been alone, which is none of our business
        self.write(dict(record, **news))

    def write(self, record):
        self.record = record
        try:
            with io.open(self.path() + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps(self.record))
            os.replace(self.path() + '.new', self.path())
        except OSError as e:
            self.mirror.log('could not note down the save: %s' % e)

    def rescued(self):
        return os.path.join(self.mirror.link.folder, RESCUED)

    @staticmethod
    def is_from(path, when):
        try:
            return abs(os.path.getmtime(path) - when) <= SECONDS_ENOUGH
        except OSError:
            return False

    def copy(self, path, to):
        try:
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(path, to + '.new')
            os.replace(to + '.new', to)
            return True
        except OSError as e:
            self.mirror.log('could not copy the autosave: %s' % e)
            return False

    def put_back(self):
        """At the main menu, where our player may pick Autosave now. The game has made others since, for example before a trip."""
        auto, record = os.path.join(self.mirror.world.saves or '', AUTOSAVE_FILE), self.read()
        if not (self.rescue or record.get('rescue')) or not self.mirror.world.saves or not self.is_from(self.rescued(), record.get('autosaved', 0)):
            return
        try:
            same = filecmp.cmp(auto, self.rescued(), shallow=False)
        except OSError:
            same = False
        if not same:
            if os.path.isfile(auto) and not self.copy(auto, os.path.join(self.mirror.link.folder, REPLACED)) or \
                    not self.copy(self.rescued(), auto):
                return          # what is there now is not kept yet, or ours did not get there. The next time at the main menu
            self.mirror.log('put the autosave of the last evening back')

    def decided(self):
        """Our player goes on from one of the two, so nothing has to be put back any more. It outlasts the game, which may crash before."""
        self.rescue = False
        if self.read().get('rescue'):
            self.write({name: value for name, value in self.read().items() if name != 'rescue'})

    def opened(self, slot):
        """Our player has opened a save, and its lot is there. `slot` is what they picked."""
        record, mirror = self.read(), self.mirror
        if slot not in (None, SCRATCH, record.get('slot')):
            self.decided()          # that autosave itself, or another save, whose own autosaves count from now on
        if mirror.role == JOIN or slot in (None, SCRATCH, AUTOSAVE) or slot != record.get('slot') or \
                record.get('autosaved', 0) < record.get('saved', 0) + SECONDS_ENOUGH:
            return
        auto = os.path.join(mirror.world.saves, AUTOSAVE_FILE)
        if self.is_from(auto, record['autosaved']):
            if not self.copy(auto, self.rescued()):
                return                  # so there is nothing we could promise
        elif not self.is_from(self.rescued(), record['autosaved']):
            return                      # there has been another one since, perhaps of another family
        self.rescue = True              # ours would take its place
        self.note(rescue=1)
        if self.told:
            return
        self.told = True
        mirror.tell('The last time you two played, the game closed without saving, so this is how it was before that. To go on from where '
                    'you stopped, go to the main menu WITHOUT saving, click Host Online and pick Autosave. If you would rather go on from here, save once. '
                    'Until then there are no autosaves for both.')
