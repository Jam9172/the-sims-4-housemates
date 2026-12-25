"""Being on different lots.

Normally only the host's game runs the Sims (mirror.py). When one player leaves without the other's Sim, the joiner is
lent a copy of the world and both games run, each on its own lot:

  Who may be where   Each game says which Sims are on its lot, and which of them spent time with its player. The other
                     game keeps those off its own lot: they are not picked, and a spawn that is asked for is refused.
  A double anyway    The Sim stays with the player who spent time with them, otherwise with the host. It is logged with
                     what spawned them, so that way in can be closed.
  Clock              clock_sync.py: the same speed and time on both.
  Money              Each change is sent across as an amount, never as a total. A Sim's pay counts only where he is played.
                     Changes are numbered, and sent again until the other game says it has them.
  Meeting up         As soon as both are on one lot, the joiner's Sims, whoever they spent time with and the lots they
                     were on are put into the host's world (merge.py), and the joiner is shown the host's game again.
                     The joiner keeps its copy, and sends it again if need be, until the host says it is in. The host
                     remembers the split on disk (apart.json), so that works after a crash too.
"""
import functools
import io
import json
import os
import re
import shutil
import sys
import time
import zlib

from housemates import merge
from housemates.clock_sync import NORMAL, PAUSED, SPEED3, SUPER_SPEED3, ClockSync, plain_speed
from housemates.spool import PROTOCOL
from housemates.world import AUTOSAVE, HOUSE_NAME

HOST, JOIN = 'host', 'join'
SECONDS_BETWEEN_LOOKS = 0.25
SECONDS_BETWEEN_STATUSES = 1.0
SECONDS_OF_SILENCE = 2.2        # two missing statuses are enough to leave the game's fastest speed
SECONDS_TO_CLEAR_OUT = 5.0
SECONDS_TO_SAY_IT_AGAIN = 30.0
SECONDS_TO_RESEND_MONEY = 3.0
SECONDS_TO_BE_MET = 20.0
SECONDS_TO_BE_COPIED = 15.0
SECONDS_BETWEEN_COPIES = 300.0
SECONDS_AFTER_A_TRIP, SECONDS_TO_TRY_A_COPY = 30.0, 10.0
SECONDS_EARLY, SECONDS_PAUSED = 120.0, 2.0      # making one holds the game up for a moment, which nobody sees while it is paused
HOURS_TO_WORK = 2.0     # that is when Sims set off at the latest
SECONDS_IN_A_WINDOW, SECONDS_FOR_NEWS = 0.5, 30.0       # who leaves the game opens a window for it first, and what came after the last copy is lost
SECONDS_AFTER_BUILDING = 20.0       # for a copy, so going in and out a few times makes one
SECONDS_UNTIL_HINT = 180.0     # without the other player, before the host hears how to go on without them
SECONDS_TO_LOOK_AROUND = 4.0         # after a lot has loaded, until everybody is on it
SECONDS_FOR_A_HOUSE = 15.0
TRIES_TO_READ = 15          # two seconds apart, then the joiner's copy goes without what can't be read
OLDER_SPLITS = 5            # so many that never came back are kept in mind
MANY_LOTS = 20              # a real game has some 300
SECONDS_TO_LOAD = 105.0             # so much longer, if the other game is in a loading screen
SECONDS_BETWEEN_TRIES = 30.0, 60.0, 180.0       # to put the same copy in, once that has failed. After that they play on without it
SECONDS_BETWEEN_REMINDERS = 120.0       # that the disk is full
ROOM_FOR_A_MERGE = 200 * 1000 * 1000    # bytes on the disk. With less it is not worth another loading screen
SECONDS_BETWEEN_SPLITS = 60.0
THEIR_QUESTION = 'Time stands still for both of you, because the other player has a question to answer. It runs again when they have.'
THEIR_WINDOW = 'Time stands still for both of you, because the other player has a window open, such as the map or build mode. ' \
               'It runs again when they close it.'
THEIR_LOOK = 'Time stands still for both of you, because the other player is in Create a Sim. It runs again when they are back. ' \
             'Press play if you don\'t want to wait.'
SECONDS_TO_OPEN_IT, SECONDS_STOOD_STILL = 15.0, 10.0       # from the game's order until the lot closes; longer than that and a player paused
SECONDS_BETWEEN_EXCUSES = 20.0
SECONDS_TO_WONDER = 6.0                 # so long time may stand still for a window the player can't see before we say why
SECONDS_OF_WAITING = 90.0                # then we say again that a question on the other screen is still open
STATUSES_TO_WONDER = 10
SECONDS_TO_FETCH_ALL = 60.0
TICKS_TO_ROUND = 30 * 60 * 25       # half a Sim hour, so the note is not written anew every second
TICKS_TOGETHER = 2 * 60 * 60 * 25    # two Sim hours: played together for that long, an older time apart no longer fits
TICKS_IN_A_MINUTE = 60 * 25
TICKS_TO_LEAVE = 30 * 60 * 25       # half a Sim hour, for a guest to be off our lot
TICKS_TO_ARRIVE = 60 * 60 * 25       # a Sim hour, for a guest to show up on the other lot
RECORD = 'apart.json'
ANY_SAVE, SAVES_KEPT_IN_MIND = '?', 20
IN_THEIR_HOUSE = 'What the other player has built in their house could not be saved, because you are in it. Save again when you are ' \
                 'somewhere else.'
KINDS = ('house?', 'house', 'changed', 'invite', 'guests', 'home', 'status', 'time', 'want_speed', 'money', 'stay', 'meet', 'busy', 'copy', 'copy?')
# Household money that belongs to nobody in particular. Both games would count it, so only the host's does.
SHARED_MONEY = ('sims.bills', 'services.roommate_service', 'services.fire_service')
BACKUPS, BACKUPS_KEPT = 'apart-backups', 8
SECONDS_BETWEEN_NOTES = 3.0
BACKUP_NAME = re.compile(r'\d{8}-\d{6}\Z')
BACKUP_FILE = re.compile(r'(host-save|joiner-save|joiner-zoneObjects-[0-9a-f]{16}-6\.sav)\Z')
MOST_GIVEN_BACK = 200


def ids(values):
    try:
        return {value for value in values or () if type(value) is int}
    except TypeError:       # from the other game, so it can be anything
        return set()


def callers(count=4):
    """The game's own functions that led here, nearest first."""
    frame, names = sys._getframe(1), []
    while frame is not None and len(names) < count:
        module = frame.f_globals.get('__name__', '')
        if module and not module.startswith('housemates'):
            names.append('%s.%s' % (module, frame.f_code.co_name))
        frame = frame.f_back
    return ' < '.join(names)


def fair(message):
    """A copy comes with lists. One of another shape must not stop us half way, when some of it has been put in already."""
    whole = lambda one, count: isinstance(one, list) and len(one) == count and all(type(n) is int for n in one)
    if 'money' in message:
        message['money'] = [one for one in message['money'] or () if whole(one, 3)] if isinstance(message['money'], list) else []
    if 'zones' in message:
        message['zones'] = [one for one in message['zones'] if whole(one, 2)] if isinstance(message['zones'], list) else []
    if 'last' in message:
        last = message['last'] if isinstance(message['last'], dict) else {}
        message['last'] = {lot: when for lot, when in last.items() if lot.isdigit() and type(when) is int}


def remove_backup(folder):
    """Only files we wrote ourselves, by name. Anything else in there stays, and so does the folder then."""
    try:
        for name in os.listdir(folder):
            if BACKUP_FILE.match(name):
                os.remove(os.path.join(folder, name))
        os.rmdir(folder)
    except OSError:
        pass


def pause_after(tries):
    """How long to wait for a file that is in use. Each try holds the game up for a moment, so not for ever this often."""
    return 2 if tries < TRIES_TO_READ else 15


class Locked(PermissionError):
    """A house of our world can't be read, most often because another program has the file open."""


class Apart(object):
    def __init__(self, mirror):
        self.hinted_twice = False
        self.told_missing, self.hinted_at = False, 0.0      # host: they have read who is missing at home
        self.mirror = mirror
        self.sync = ClockSync(mirror.role, mirror.link.send if mirror.link is not None else None)
        self.speed = NORMAL         # the last speed anyone was playing at
        self.alone_since, self.said_bye, self.hinted = None, False, False       # host: see tell_way_back
        self.host_sim = None        # joiner: the Sim the host was playing when we split up
        self.homeward = False       # joiner: our copy has gone back, so nothing we do here counts any more
        self.pending = None         # host: what to do as soon as we are on a lot: ('merge', message, world) or ('cancel',)
        self.last_notes, self.next_note = {}, 0.0
        self.backed_up = None       # (which files the newest backup is of, whether it was made)
        self.last_token = None      # host: the last copy that was put into our world
        self.merging = None         # host: ... and the one that is being put in
        self.put_in = False         # host: it is in our world, and our lot is about to load again with it
        self.stuck = None           # host: a copy we could not put into our world yet. Until then nobody plays together
        self.debt = 0               # household money both players spent at once, so nobody has paid for it yet
        self.debtor = None          # ... and the household that owes it
        self.moved = 0              # all changes counted so far, to tell a payment inside another one from the outer one
        self.older = None           # host: the note of an earlier split whose copy has not come back yet
        self.odd = 0                # host: reports of the joiner about another time apart than ours, in a row
        self.next_split = 0.0       # host: they could not get away the last time, so not before this
        self.counted = set()        # host: times apart whose money is in this running game already
        self.tried = None           # host: the copy that `tries` is about
        self.tries = 0              # host: how often a copy could not be put in, in a row
        self.together = None        # host: since when both are playing on one lot, in Sim time
        self.failed = None          # ... and its token, and until when it is not tried again, for the same connection
        self.given_up = set()       # host: the copies we do not try any more
        self.turned_down = set()    # host: ... and those that don't fit this save
        self.built_on = None        # host: the lot our player has opened build mode on, last
        self.next_note, self.stay = 0.0, None   # host: since when we have been on this lot without the joiner
        self.kept = None            # host: the copy we could not put into our world, and whose it is: (message, files, session)
        self.since = {}             # host: since when these housemates have been around without the joiner, in Sim time
        self.noted = None           # host: the last split we noted, also if the disk would not take it
        self.unwritten = None       # ... and the note itself, until the disk takes it
        self.news = None            # what to tell our player once we are on a lot
        self.stray = False          # host: the joiner is still apart although we are not, until they ask for our picture
        self.lacking = False        # host: the save being written lacks something of the joiner's, and our player has been told what
        self.saving = None          # host: (until when, what then): our player is saving, and we asked for the joiner's part
        mirror.world.before_slot, mirror.world.for_slot = self.ask, self.complete
        self.reset()

    def reset(self):
        self.on = False
        self.on_arrival = None      # what to tell our player on one lot: (which, what, the Sims it is about)
        self.our_fast = self.their_fast = self.only_asking = False      # the lot is ready for the game's fastest speed
        self.our_window = self.their_window = None      # what holds the clock on this screen: 'question', 'window' or None
        self.dressing = 0.0         # when our player opened Create a Sim. The clock stands still for both until they are back
        self.their_look = None      # they are in there: whether time runs again when they are back, else None
        self.sleepers, self.slowed = [], False      # what asks for it here, and whether we play slowly because the joiner is loading
        self.token = None
        self.landed = False         # this game is on its lot, ready to play
        self.heard = False          # host: the joiner has reached their lot
        self.session = None         # host: the joiner's game when we split up
        self.whose = None           # joiner: whose world this is, if they said so
        self.relinked = False       # the connection dropped since, so the joiner may never have got the order
        self.house = set()          # everyone in the household
        self.own = set()            # host: those who stayed with us, so the joiner's game has no say about them
        self.joiners = set()        # ... and those of them who are with the joiner
        self.stayed = set()         # ... of whom these were on the joiner's lot before them, so nobody has to bring them back
        self.start = None           # joiner: the lot that was
        self.shared = set()         # host: ... and these our player has had around since, after a crash or a failed merge
        self.here, self.met = set(), set()              # on our lot; spent time with our player
        self.their_here, self.their_met = set(), set()
        self.their_zone = None
        self.visited = {}           # {lot: when we first got there, in Sim time}
        self.houses = {}            # joiner: {lot: the mark of the host's version of it}, because our save has its own
        self.known = set()          # ... lots of which we have the host's version
        self.strange = set()        # ... and those we were on without it. The host doesn't want them back
        self.fetching = None        # ... (until when, our trip to a lot we have asked the host for)
        self.sent_marks = {}        # host: what we last told the joiner about our lots
        self.last = {}              # ... and {lot: when we were last there}
        self.their_last = {}        # ... and when the joiner last said they were there, by our clock: theirs stops while a lot loads
        self.unfetched = set()      # joiner: a home of ours that is from our own save, not the host's
        self.just_built = set()     # host: ... built on since the last lot was written down
        self.overruled = set()      # host: lots the players were told about, because only one version of them can count
        self.built = set()          # ... lots we have opened build mode on
        self.made = {}              # host: {lot: its mark when our player had just built on it}
        self.base = {}              # ... {lot: which version of the host's we found when we first got there}
        self.purge = None           # ... a lot of our own save that has to go before it is loaded
        self.short = False          # ... the host named so few lots that its list can't be whole, so none has to go
        self.wanted = []            # ... lots whose version of the host we still have to ask for, one by one
        self.asked = None           # ... (which one, until when we wait for it)
        self.came_to_them = False   # host: the joiner was on this lot when we got here
        self.held = None            # host: (until when, our trip to the joiner's lot), waiting for their copy
        self.clearing = None        # host: (sims on their way out, until when, what then)
        self.money = []             # changes that arrived while a lot was loading
        self.money_out = []         # changes we made that the other game has not confirmed: [number, amount, reason]
        self.money_number = 0       # the number of our last one
        self.money_heard = 0        # ... and of the last one of theirs that counted here
        self.money_sent = 0.0
        self.recorded, self.stay = None, None
        self.being_saved = 0        # ... and what of it is in the slot that is being written
        self.unsaved = 0            # host: what the joiner earned and spent that is in none of our save slots yet
        self.was_far = False
        self.waited_for = False     # joiner: told to close build mode, so the host can have our copy
        self.paying = False
        self.spawned_by = {}
        self.refused = set()
        self.next_look = self.next_status = 0.0
        self.home = None            # the joiner's own household, if they have one (homes.py)
        self.emergency = False      # the players know why it takes so long
        self.cut_off = None         # when the connection went down, in Sim time, with guests of ours over there
        self.homeless = False       # joiner: we have a household but no home yet, and are still on the lot we moved out on
        self.pick_at = None         # ... so this is when the map opens
        self.latest = None          # host: the joiner's world as they last sent it: (message, files)
        self.latest_sim = self.gone_sim = None      # host: what time it was in the game then, and when they left
        self.split_sim = None       # host: and when we split up
        self.landed_on = None       # joiner: the lot we were on last
        self.latest_at = 0.0        # ... and when that was
        self.invites = []           # invitations of ours that wait for the other game: (Sims, the game's own call)
        self.guests = {}            # our Sims who are visiting the other lot: {Sim: whether they have been seen there}
        self.due = {}               # ... and by when they have to have been
        self.visitors = set()       # Sims of the other player who are visiting us like that
        self.hosted = set()         # ... and everyone who did since we split up
        self.packing = {}           # ... and those still on their way out of here, until when in Sim time
        self.slow = set()           # ... and those who took so long that they are ours again, but may still go
        self.late = None            # an invitation that came while we were loading: [Sims, from whom, when to answer it]
        self.promise = None         # whom our player is asking over right now: (the game's action, Sims)
        self.work = False           # we split up because the joiner's Sim is on their way to work
        self.told = {}              # what an invitation has said lately, and when. A second click says it no sooner
        self.copying = False        # joiner: ... and the next one is being made
        self.next_copy = 0.0
        self.sync.linked, self.sync.nudge = False, 1.0
        if self.mirror.role == JOIN:
            self.debt = 0           # the host's to settle
        self.go_on_saving()

    # --- hooks ---------------------------------------------------------------
    def install(self):
        from clock import GameClock
        from filters.sim_filter_service import _SimFilterRequest
        from interactions.utils.tunable import GameSpeedLiability
        from sims.funds import FamilyFunds
        from sims.sim_spawner import SimSpawner
        from sims.sim_spawner_service import SimSpawnerService
        from interactions.utils.outcome import InteractionOutcomePartial
        from ui.ui_dialog_service import UiDialogService
        wrap = self.mirror._wrap
        from server.client import Client
        from venues.venue_tuning import Venue
        wrap(Venue, 'summon_npcs', 'apart.invite')
        wrap(Client, 'set_active_sim_info', 'apart.play')
        wrap(InteractionOutcomePartial, '_get_error_and_string', 'apart.see_answer')
        wrap(InteractionOutcomePartial, '_send_notification', 'apart.see_promise')
        wrap(SimSpawnerService, '_cleanup_submitted_requests', 'apart.turn_away')
        wrap(SimSpawner, 'spawn_sim', 'apart.spawn')
        wrap(_SimFilterRequest, '_calculate_sim_filter_score', 'apart.score')
        wrap(FamilyFunds, '_update_money', 'apart.money_moves')
        wrap(UiDialogService, 'dialog_show', 'apart.show_dialog')
        wrap(GameClock, 'current_clock_speed_scale', 'apart.clock_scale')
        wrap(GameClock, '_update_speed', 'apart.speed_set')
        wrap(GameClock, 'game_speed_requests_gen', 'apart.speeds')
        wrap(GameSpeedLiability, 'handle_special_case_sims', 'apart.park')

    # --- who belongs to whom ----------------------------------------------------
    def ours(self, sim_id):
        return sim_id in self.house and (sim_id in self.joiners) == (self.mirror.role == JOIN)

    def theirs(self, sim_id):
        return sim_id in self.house and not self.ours(sim_id)

    def locked(self, sim_id):
        """Whether this Sim is the other game's to run."""
        if not self.on or self.ours(sim_id):
            return False
        if self.theirs(sim_id):
            return True
        return (sim_id in self.their_here or sim_id in self.their_met) and not self.wins(sim_id)

    def wins(self, sim_id):
        """Who keeps a Sim both games have. Both sides come to the same answer."""
        if sim_id in self.house:
            return self.ours(sim_id)
        if sim_id not in self.here:
            return False
        if (sim_id in self.met) != (sim_id in self.their_met):
            return sim_id in self.met
        return self.mirror.role == HOST

    # --- hooks: Sims --------------------------------------------------------------
    def turn_away(self, original, service, *args, **kwargs):
        """The queue of Sims about to appear. Whoever asked for a locked one is told no, and can pick someone else."""
        if self.on:
            for request in [r for r in service._submitted_requests if self.locked(r._sim_info.id)]:
                service._submitted_requests.remove(request)
                self.note_refusal(request._sim_info, 'asked for: %s' % request._spawn_reason)
                service._customer_denied_notification(request, 'Housemates: on the other lot')
        return original(service, *args, **kwargs)

    def spawn(self, original, sim_info, *args, **kwargs):
        """Every way for a Sim to appear ends here, also the ones that skip the queue."""
        if not self.on:
            return original(sim_info, *args, **kwargs)
        if self.locked(sim_info.id):
            self.note_refusal(sim_info, callers())
            return False
        self.spawned_by[sim_info.id] = callers()
        self.next_look = 0.0        # tell the other game at once
        return original(sim_info, *args, **kwargs)

    def score(self, original, request, sim_info, filter_terms, *args, **kwargs):
        if not self.locked(sim_info.id) or self.theirs(sim_info.id) and self.for_invitation(request):
            return original(request, sim_info, filter_terms, *args, **kwargs)
        result = original(request, sim_info, (), *args, **kwargs)
        result.score = 0
        return result

    # --- invitations -------------------------------------------------------------------
    @staticmethod
    def for_invitation(request):
        """The phone's list of who can be invited over is made the same way as the game's own choices of who shows up. And the
        relationships panel asks about the one Sim that was clicked, before it offers "Invite Over to Current Lot"."""
        if len(getattr(request, '_sim_constraints', None) or ()) == 1 and (
                getattr(getattr(request, '_sim_filter', None), '__name__', '') == 'filter_compatible_region'):
            return True
        source = getattr(request, '_gsi_source_fn', None)
        # the game's own kind of class method is a partial with the class in front
        asks = [getattr(source, '__self__', None)] + list(getattr(source, 'args', ()))
        return any('invite_over' in getattr(one, '__name__', type(one).__name__).lower() for one in asks)

    def see_answer(self, original, outcome, interaction, sim, *args, **kwargs):
        """The game's own check of an invitation that was clicked, before it calls anybody. About a Sim who is with the other player it
        can only guess: by the hour it takes them for asleep. So that is for the other game to say."""
        answer = original(outcome, interaction, sim, *args, **kwargs)
        if self.promise is None or self.promise[0] is not interaction:
            self.promise = interaction, set()
        self.promise[1].add(getattr(sim, 'id', None))
        if self.mirror.role != 'alone' and 'invite_over' in type(interaction).__name__.lower():
            self.mirror.log('an invitation to %s was clicked, and the game says %s' % (getattr(sim, 'id', '?'), 'yes' if answer[0] else 'no'))
            if not answer[0] and self.on and self.theirs(getattr(sim, 'id', None)):
                return True, True
        return answer

    def see_promise(self, original, outcome, *args, **kwargs):
        """The game is about to say "... will be right over!". About Sims who are with the other player our own note says what is true."""
        (interaction, asked), self.promise = self.promise or (None, set()), None
        if self.mirror.role != 'alone' and 'invite_over' in type(interaction).__name__.lower() and self.on and self.landed and \
                asked and all(self.theirs(sim_id) for sim_id in asked):
            self.mirror.log('did not say that they will be right over: %s' % sorted(asked))
            return None
        return original(outcome, *args, **kwargs)

    def invite(self, original, venue, npc_infos, purpose, host_sim_info=None, *args, **kwargs):
        """Our player asks someone over who is on the other lot. The other game has to let them go first."""
        npc_infos = list(npc_infos)
        asked = {info.sim_id for info in npc_infos if self.theirs(info.sim_id)} if self.on else set()
        if 'invite' in str(purpose).lower() and self.mirror.role != 'alone':
            self.mirror.log('the game calls over %s. Apart: %s, landed: %s, connected: %s, theirs: %s, both players\' Sims: %s' % (
                [info.sim_id for info in npc_infos], self.on, self.landed, self.mirror.linked, sorted(asked), sorted(self.house)))
        if asked and self.landed and not self.mirror.linked:
            self.mirror.tell('The other player is not connected right now, so nobody from their game can come over. Invite them again when they '
                             'are back.')
        if not asked or not self.landed or not self.mirror.linked:
            return original(venue, npc_infos, purpose, host_sim_info, *args, **kwargs)
        self.mirror.log('inviting %s' % ', '.join(self.name(self.info(sim_id)) for sim_id in sorted(asked)))
        self.invites = [(others - asked, go_on) for others, go_on in self.invites if others - asked]
        self.invites.append((asked, lambda infos: original(venue, infos, purpose, host_sim_info, *args, **kwargs)))
        self.mirror.link.send({'t': 'invite', 'token': self.token, 'sims': sorted(asked),
                               'by': self.name(host_sim_info or self.info(self.mirror.our_sim_id()))})
        self.tell_once('The other player got your invitation. Housemates nobody plays come by themselves in a moment, and take home '
                       'only friendships and skills. The Sim the other player plays comes when they travel to you.', asked)
        others = [info for info in npc_infos if info.sim_id not in asked]
        return original(venue, others, purpose, host_sim_info, *args, **kwargs) if others else None

    @staticmethod
    def info(sim_id):
        import services
        return services.sim_info_manager().get(sim_id)

    def tell_once(self, text, sims):
        now, said = time.time(), (text, tuple(sorted(sims)))
        if now - self.told.get(said, 0.0) > SECONDS_TO_SAY_IT_AGAIN:
            self.told[said] = now
            self.mirror.tell(text)

    def invited(self, sims, by):
        """The other player asks our Sims over. Our player decides for the one they play, the others just go."""
        if self.homeward:
            return
        if not self.landed:         # they have read that it got here, so it has to count
            self.late = [sims | (self.late[0] if self.late is not None else set()), by, None]
            return
        for sim_id in sorted(sim_id for sim_id in sims if self.ours(sim_id)):
            if sim_id == self.mirror.our_sim_id():
                self.tell_once('%s invites %s over. Travel to the lot they are on to visit them.' % (
                    by, self.name(self.info(sim_id))), {sim_id})
                continue
            sim = self.instance_of(sim_id)
            if sim is None and self.at_work(sim_id):
                self.mirror.link.send({'t': 'tell', 'text': '%s is at work or at school right now. Invite them again when they are home.'
                                                            % self.name(self.info(sim_id))})
                continue
            if sim is not None and getattr(sim, 'sleeping', False):
                self.mirror.link.send({'t': 'tell', 'text': '%s is asleep right now. Invite them again when they are awake.'
                                                            % self.name(self.info(sim_id))})
                continue
            self.guests[sim_id] = False
            self.house.discard(sim_id)
            self.met.discard(sim_id)
            self.packing[sim_id] = self.sim_time() + TICKS_TO_LEAVE     # nobody leaves while the game is paused
            if sim is not None:
                self.send_away(sim, self.their_zone)

    def at_work(self, sim_id):
        """Or at school. They come home by themselves, and would lose the day if we took them away from there."""
        try:
            return bool(self.info(sim_id).career_tracker.currently_at_work)
        except AttributeError:
            return False

    def play(self, original, client, sim_info, *args, **kwargs):
        """Our player takes over another Sim. Not one who is on the way out: they are the other game's in a moment."""
        before = client.active_sim_info
        if self.on and sim_info is not None and sim_info is not before and sim_info.id in self.packing:
            self.tell_once('The other player has invited %s over, and they are just leaving. Travel to the lot they go to, or play them '
                           'when they are back.' % self.name(sim_info), {sim_info.id})
            return False
        answer = original(client, sim_info, *args, **kwargs)
        if sim_info is not None and sim_info is not before and self.mirror.role != 'alone':
            self.mirror.log('our player plays %s now' % sim_info.id)
        return answer

    def see_guests(self, now):
        """Tell the other game who has left here, and take back who has left there."""
        for sim_id in list(self.slow):          # we had given up on them, and now they went after all
            info = self.info(sim_id)
            asked_again = info is None or sim_id in self.guests or not self.ours(sim_id)
            if not asked_again and self.instance(info) is not None:
                continue
            self.slow.discard(sim_id)
            if not asked_again and info.zone_id != self.mirror.zone_id and self.at_home():       # sent off by us, not gone to work
                from sims.sim_spawner import SimSpawner
                SimSpawner.spawn_sim(info)
                self.mirror.log('%s left later than expected, and is back' % self.name(info))
        gone = [sim_id for sim_id in self.packing if self.instance_of(sim_id) is None]
        if gone:
            for sim_id in gone:
                del self.packing[sim_id]
                self.due[sim_id] = self.sim_time() + TICKS_TO_ARRIVE
            self.mirror.link.send({'t': 'guests', 'token': self.token, 'sims': gone})
        for sim_id in [sim_id for sim_id, until in self.packing.items() if self.sim_time() > until]:
            del self.packing[sim_id]
            self.slow.add(sim_id)
            self.take_back(sim_id)
        for sim_id, seen in list(self.guests.items()):
            if sim_id in self.their_here:
                self.guests[sim_id] = True
            elif seen or sim_id in self.due and self.sim_time() > self.due[sim_id]:
                self.take_back(sim_id)

    def guests_cut_off(self):
        """The connection is down, and our guests with it. They come home by themselves after a while."""
        now = self.sim_time()
        if self.cut_off is None:
            self.cut_off = now
        elif now - self.cut_off > TICKS_TO_ARRIVE:
            self.packing.clear()
            for sim_id in list(self.guests):
                self.take_back(sim_id)

    def linked_again(self):
        """Whoever came home in the meantime could not say so."""
        self.mirror.link.send({'t': 'home', 'token': self.token, 'sims': sorted(s for s in self.house if self.ours(s))})
        if self.mirror.role == HOST and self.sent_marks:        # what we said about our lots may not have got there
            self.sent_marks = self.mirror.world.house_marks()
            self.mirror.link.send({'t': 'changed', 'token': self.token, 'houses': self.sent_marks})

    def take_back(self, sim_id):
        from sims.sim_spawner import SimSpawner
        self.guests.pop(sim_id, None)
        self.due.pop(sim_id, None)
        self.house.add(sim_id)
        self.mirror.link.send({'t': 'home', 'token': self.token, 'sims': [sim_id]})
        info = self.info(sim_id)
        if info is not None and self.instance(info) is None and self.at_home():
            SimSpawner.spawn_sim(info)
        self.mirror.log('%s is back from their visit' % self.name(info))

    def at_home(self):
        import services
        household = services.active_household()
        return household is not None and household.home_zone_id == self.mirror.zone_id

    def coming(self, sims):
        """The other game let them go, so our player's own invitation goes ahead, only without who stays."""
        self.house -= sims
        self.their_here -= sims
        self.their_met -= sims
        self.refused -= sims
        self.visitors |= sims
        self.hosted |= sims
        waiting, self.invites = self.invites, []
        for asked, go_on in waiting:
            if asked - sims:        # the others may still follow
                self.invites.append((asked - sims, go_on))
            if not asked & sims:
                continue
            go_on([info for info in map(self.info, sorted(asked & sims)) if info is not None])

    def note_refusal(self, sim_info, why):
        if sim_info.id not in self.refused:
            self.refused.add(sim_info.id)
            self.mirror.log('kept %s off this lot (%s)' % (self.name(sim_info), why))

    @staticmethod
    def name(sim_info):
        return '%s %s' % (sim_info.first_name, sim_info.last_name) if sim_info is not None else 'someone'

    def why_not(self, info):
        """What our player reads who wants to play one of the other player's Sims."""
        if not self.mirror.linked:
            return '%s is in the other player\'s game, and that is not connected right now.%s' % (self.name(info), self.way_back())
        if info.id in self.their_here or info.id == self.mirror.their_sim_id:
            return '%s is with the other player right now, so only they can play them. Invite them over, or travel there to meet up.' \
                % self.name(info)
        return '%s stays in the other player\'s game until you play together again, so only they can play them. Invite them over, or ' \
               'travel to the other player to meet up.' % self.name(info)

    def way_back(self):
        """The other player may have stopped for today. Only the host's save can go on without them. It takes in what they did, but
        not the lot the host is standing on (`complete`), so this is best done before going home."""
        if self.mirror.role != HOST:
            return ' You can play them again once you play together.'
        if self.something_waits():
            return ' Wait a moment and stay in the game: the two games are being put together.'
        import services
        household = services.active_household()
        home = household.home_zone_id if household is not None else None
        # if they were there after us, their version of it counts, as long as we don't go back
        been_home = self.at_home() or home in self.visited and self.their_last.get(home, 0) <= self.last.get(home, 0)
        return ' If only the line dropped, wait, and nothing is lost. If they have stopped for today, ' + (
            'save, go to the main menu and open your save again: everyone is back. But what the other player built or bought at your '
            'home since you split up can be lost.' if been_home else
            'save now, before you go home, then go to the main menu and open your save again: everyone is back.')

    def something_waits(self):
        """Host: the joiner's copy is here and not in our world yet, so going to the main menu now would lose it."""
        return self.pending is not None or self.stuck is not None or self.kept is not None

    def tell_missing(self):
        """We came home, and part of the family is not there."""
        import services
        linked = self.mirror.linked
        if self.home or not self.at_home() or linked and self.came_to_them:     # or they are back in a moment
            return
        with_them = set() if not linked else ids([self.mirror.their_sim_id if self.mirror.role == HOST else self.host_sim])
        gone = [self.name(info) for info in services.active_household() if self.theirs(info.id) and info.id not in with_them]
        if not gone:
            return
        self.told_missing = not linked
        self.mirror.tell('Not at home, because the other player\'s game has them: %s.%s' % (
            ', '.join(gone), ' They are back once you play together again.' if linked else self.way_back()))

    def not_alone(self):
        self.alone_since, self.said_bye, self.hinted, self.told_missing, self.hinted_twice = None, False, False, False, False

    def tell_way_back(self, now):
        """Host: the other player has been gone for a while, and we are not home yet. Now is when saving keeps the most."""
        import services
        if self.alone_since is None:
            self.alone_since = now
        if self.hinted or self.mirror.role != HOST or self.home or self.told_missing or self.something_waits() or \
                self.mirror.handover.going or not self.said_bye and now - self.alone_since < SECONDS_UNTIL_HINT:
            return
        self.hinted, self.hinted_at = True, now
        gone = [self.name(info) for info in services.active_household() or () if self.theirs(info.id)]
        if gone:
            self.mirror.tell('The other player is gone, and their game still has %s.%s' % (', '.join(gone), self.way_back()))

    def gone_home(self, sims):
        """The other game has its guests back, or gave up on them."""
        self.house |= sims
        self.visitors -= sims
        self.met -= sims

    def show_dialog(self, original, service, dialog, *args, **kwargs):
        """A question about the other player's Sim is asked in the other game."""
        if self.on and self.theirs(getattr(getattr(dialog, 'owner', None), 'id', None)):
            return None
        return original(service, dialog, *args, **kwargs)

    def send_away(self, sim, zone_id):
        """The way the game itself takes a single Sim off the lot."""
        info = sim.sim_info
        info.inject_into_inactive_zone(zone_id, start_away_actions=False, skip_instanced_check=True)
        info.save_sim()
        sim.schedule_destroy_asap(source=self, cause='Housemates: on the other lot')

    # --- hooks: money -----------------------------------------------------------------
    def money_moves(self, original, funds, amount, reason, sim=None, *args, **kwargs):
        if not self.on or self.paying or self.home or funds._household_id != self.household_id():
            result = original(funds, amount, reason, sim, *args, **kwargs)
            if not self.paying and (not self.on or self.home):
                self.settle(funds)
            return result
        module = callers(3)
        if self.theirs(self.earner(sim)):
            return None
        if self.mirror.role == JOIN and any(name in module for name in SHARED_MONEY):
            return None
        before, seen = funds.money, self.moved
        result = original(funds, amount, reason, sim, *args, **kwargs)
        change = funds.money - before - (self.moved - seen)     # a reward paid in there has been counted already
        if change:
            self.moved += change
            self.money_number += 1
            self.money_out.append([self.money_number, int(change), int(reason or 0)])
            self.send_money(self.money_out[-1:])
            self.settle(funds)
        return result

    def send_money(self, changes):
        self.money_sent = time.time()
        for number, amount, reason in changes:
            self.mirror.link.send({'t': 'money', 'token': self.token, 'n': number, 'amount': amount, 'reason': reason})

    def take_money(self, number, amount, reason):
        """A change the other game made. Each counts once, and in order: a missing one is on its way again."""
        if not type(number) is type(amount) is type(reason) is int or number != self.money_heard + 1:
            return
        self.money_heard = number
        if self.home:
            return          # they have a purse of their own
        self.unsaved += amount
        if self.landed and not self.mirror.handover.going:
            self.pay(amount, reason)
        else:
            self.money.append((amount, reason))

    @staticmethod
    def earner(sim):
        """Pay for a Sim who is off the lot comes without the Sim, but the code paying it knows who it is about."""
        frame, steps = sys._getframe(1), 0
        while sim is None and frame is not None and steps < 12:
            sim = frame.f_locals.get('sim_info') or getattr(frame.f_locals.get('self'), '_sim_info', None)
            frame, steps = frame.f_back, steps + 1
        return getattr(sim, 'sim_id', None) or getattr(sim, 'id', None)

    def household_id(self):
        client = self.mirror._client()
        return client.household_id if client is not None else None

    def pay(self, amount, reason):
        import services
        household = services.active_household()
        if household is None:
            return
        funds, before = household.funds, self.debt
        short = max(0, -amount - funds.money)       # both games come to the same sum
        if short:
            self.debt, self.debtor = short + (self.debt if self.debtor == funds._household_id else 0), funds._household_id
        self.move_money(funds, max(amount, -funds.money), reason)
        if self.debt > before:
            self.mirror.tell('You both spent the same money while the connection was down. \u00a7%d is still owed, and comes out '
                             'of what comes in next.' % self.debt)
        self.settle(funds)

    def move_money(self, funds, amount, reason):
        self.paying = True
        try:
            funds._update_money(amount, reason, None, count_as_earnings=False)
        finally:
            self.paying = False

    def settle(self, funds):
        due = min(self.debt, funds.money) if funds._household_id == self.debtor else 0
        if due > 0:
            self.debt -= due
            self.moved -= due
            self.move_money(funds, -due, 0)

    # --- hooks: the clock ---------------------------------------------------------
    def clock_scale(self, original, clock, *args, **kwargs):
        return original(clock, *args, **kwargs) * (self.sync.nudge if self.on and self.landed else 1.0)

    def speed_set(self, original, clock, *args, **kwargs):
        result = original(clock, *args, **kwargs)
        if self.on and self.landed and not self.opening_cas():      # the game lets the clock go as the lot closes. Nobody has pressed play
            self.sync.speed_changed(clock)
            self.speed = plain_speed(clock.clock_speed) or self.speed
        if self.landed and int(clock.clock_speed) != NORMAL:
            self.slowed = False         # somebody has pressed something since. On a trip of our own it is only the loading screen
        return result

    def dress(self):
        """The game is about to open Create a Sim for our player."""
        if self.on and self.landed:
            self.dressing = time.time()

    def opening_cas(self):
        return 0 <= time.time() - self.dressing < SECONDS_TO_OPEN_IT

    def they_dress(self):
        """The other player is in Create a Sim, for minutes perhaps. Without this they would come back hours behind."""
        if not self.on or not self.landed:
            return
        clock = self.mirror._clock()
        stood = self.mirror.paused_for(time.time(), SECONDS_STOOD_STILL)       # their game has just paused us on the way there
        self.their_look, self.their_window = self.speed != PAUSED and not stood, None
        self.sync._set_speed(clock, PAUSED)
        self.mirror.tell(THEIR_LOOK)

    def they_are_dressed(self):
        go_on, self.their_look = self.their_look, None
        clock = self.mirror._clock()
        # a host who comes back sets the clock for both anyway
        if go_on and self.landed and self.mirror.role == HOST and plain_speed(clock.clock_speed) == PAUSED:
            self.sync._set_speed(clock, NORMAL)
            self.sync._send_time(clock)

    # The game has a speed above the third: as soon as everybody on the lot is asleep or out, time runs several times as fast, and it looks
    # like speed 3. Each of our two games would do that whenever its own lot is ready for it, and the clocks would be hours apart.
    def speeds(self, original, clock):
        """What the game may choose its speed from. The fastest only if the other lot is ready for it too."""
        requests = list(original(clock))
        if not self.on or not self.landed or not self.mirror.linked:
            self.our_fast = False
            return iter(requests)
        self.sleepers = fast = [request for request in requests if int(request.speed) == SUPER_SPEED3]
        ready = bool(fast) and self.ready_for_more(requests, fast)
        if ready != self.our_fast:
            self.our_fast, self.next_look, self.next_status = ready, 0.0, 0.0       # they hear it at once
        others = [request for request in requests if request not in fast]
        return iter(fast + others if ready and self.their_fast else others)

    def ready_for_more(self, requests, fast):
        """Whether this game alone would run at the fastest speed now. Only looked at: nobody is sent to rest for it."""
        valid = lambda request: request.validity_check is None or request.validity_check()
        self.only_asking = True
        try:
            chosen = next((request for request in requests if valid(request)), None)
            speed = int(chosen.speed) if chosen is not None else PAUSED
            return speed == SUPER_SPEED3 or speed == SPEED3 and any(valid(request) for request in fast)
        finally:
            self.only_asking = False

    def park(self, original, liability):
        """Pets and roommates are sent to rest when the game goes to its fastest speed, but not when we only ask."""
        return None if self.only_asking else original(liability)

    def hear_fast(self, ready):
        if ready != self.their_fast:
            self.their_fast = ready
            clock = self.mirror._clock()
            if self.landed and clock is not None:
                before, self.sync._applying = self.sync._applying, True     # nobody has pressed anything, so there is nothing to tell them
                try:
                    clock._update_speed(immediate=True)
                finally:
                    self.sync._applying = before

    def watch_fast(self, now):
        """Hours go by in seconds at that speed, so it is over as soon as the other game is loading or silent. Its next status says more."""
        if not self.their_fast:
            return
        away = self.mirror.their_away
        if away or now - self.mirror._last_heard > SECONDS_OF_SILENCE:
            both = self.our_fast
            self.hear_fast(False)
            if away and both:       # slowly, or we would be far ahead when they have landed
                self.sync._set_speed(self.mirror._clock(), NORMAL)
                self.slowed = self.mirror.role == HOST      # our speed is the one that counts when they are back

    def speed_up_again(self):
        """The joiner has landed. If our lot still sleeps and nobody has pressed anything, the night goes on as before."""
        slowed, self.slowed = self.slowed, False
        if not slowed:
            return
        self.only_asking = True
        try:
            asleep = any(request.validity_check is None or request.validity_check() for request in self.sleepers)
        finally:
            self.only_asking = False
        if asleep:
            self.sync._set_speed(self.mirror._clock(), SPEED3)

    def sim_time(self):
        return int(self.mirror._clock().now().absolute_ticks())

    def game_time(self):
        """The same, or None while there is no clock, as at the main menu."""
        try:
            return self.sim_time()
        except Exception:
            return None

    def they_left(self):
        """Host: the connection is gone. What they did after their last copy is what can be missing."""
        self.gone_sim = self.game_time()

    def missing(self):
        """Host: how much of the joiner's time we don't have, in the time of the game. '' if it is next to nothing."""
        since = self.split_sim if self.latest is None else self.latest_sim
        if since is None or self.gone_sim is None or self.gone_sim < since:
            return None
        minutes = (self.gone_sim - since) // TICKS_IN_A_MINUTE
        if minutes < 3:
            return ''
        return '%d minutes' % minutes if minutes < 100 else 'about %d hours' % ((minutes + 30) // 60)

    # --- splitting up ---------------------------------------------------------------
    def begin(self, token, house, joiners):
        self.not_alone()
        self.reset()
        self.on, self.token, self.house, self.joiners, self.since = True, token, set(house), set(joiners), {}
        self.own = self.house - self.joiners
        self.split_sim = self.game_time()
        self.mirror.homes.welcome(())
        if self.mirror.role == HOST:            # nobody waits for their turn at our house any more
            self.mirror.handover.lend_later = self.mirror.handover.loan = None
        self.homeward, self.whose = False, self.mirror.handover.host
        if self.mirror.building and self.mirror.zone_id is not None:        # opened before we split up
            self.built.add(self.mirror.zone_id)
            self.just_built.add(self.mirror.zone_id)
        self.speed = PAUSED         # nobody starts until a player presses play

    def order(self):
        """What the joiner has to know along with the world."""
        self.money_out = []     # all of these are in the world we are about to send
        self.mirror.homes.note()
        more = {'home': self.home, 'household': self.home} if self.home else {}
        if self.debt and not self.home and self.debtor == self.mirror.homes.ours:
            more['debt'] = self.debt
        self.sent_marks = self.mirror.world.house_marks()
        return {**more, 'house': sorted(self.house), 'joiners': sorted(self.joiners), 'player': self.mirror.our_sim_id(),
                'stayed': sorted(self.stayed), 'money': self.money_number,
                'houses': self.sent_marks,
                'here': sorted(self.here), 'met': sorted(self.met), 'work': self.work}

    def work_is_near(self, info):
        """Whether this Sim has to be at work or at school about now. The game sends them home for that from any other lot."""
        try:
            for career in list(info.career_tracker.careers.values()):
                if career.currently_at_work or career.is_work_time:
                    return True
                until = career.get_next_work_time()[0]
                if until is not None and until.in_hours() <= HOURS_TO_WORK:
                    return True
        except Exception:       # only for a text
            self.mirror.trouble()
        return False

    def split(self, zone_id, sim_ids, trip=False, work=False):
        """Host: the joiner left for another lot without our Sim. Take their Sims off ours, then lend them the world.
        `trip`: they did that in the Travel window, so their screen waits for a trip (see Handover.trip_first).
        `work`: nobody ordered it, the Sim is on their way to work, so that has to be said over there.

        If they have moved out and have no home yet, they start on this lot, in a world of their own, and pick one.
        """
        import services
        from housemates.handover import new_token
        mirror, handover, manager = self.mirror, self.mirror.handover, services.sim_info_manager()
        home = mirror.homes.theirs()
        people = {info.id for info in home} if home is not None else set()
        if home is not None:
            if mirror.their_sim_id not in people:
                mirror.their_sim_id = min(people) if people else None
            zone_id = zone_id or home.home_zone_id
            going = [sim_id for sim_id in sorted(people) if sim_id in ids(sim_ids) or sim_id == mirror.their_sim_id
                     or self.instance(manager.get(sim_id)) is not None]
        else:
            going = [sim_id for sim_id in sorted(ids(sim_ids) | ids([mirror.their_sim_id])) if manager.get(sim_id) is not None]
        # whoever of a shared family is on that lot already is theirs as well, or it would be empty but for their own Sim
        there = {info.id for info in services.active_household() or () if home is None and zone_id and info.zone_id == zone_id and
                 zone_id != mirror.zone_id and info.id not in going and info.id != mirror.our_sim_id() and self.instance(info) is None}
        stay = []       # we are at their house, and only some of them go out. The others are at home in the joiner's game
        if home is not None and sim_ids and home.home_zone_id == mirror.zone_id != zone_id:
            stay = [sim_id for sim_id in going if sim_id not in ids(sim_ids) and sim_id != mirror.their_sim_id]
            going = [sim_id for sim_id in going if sim_id not in stay]
        house = {info.id for info in services.active_household()} | people
        self.begin(new_token(), house, people or house.intersection(going) | there)
        self.stayed, self.work = there, work
        self.home, start = home.id if home is not None else None, zone_id or mirror.zone_id
        self.session = self.session_of(mirror.their_lot)
        mirror.streaming = False
        self.land()
        self.their_here = set(going) | there
        mirror._pause()
        mirror.log('splitting up: %s go to lot %d' % (', '.join(self.name(manager.get(s)) for s in going), start))
        mirror.tell('The other player went somewhere without you. Travel to the same lot to meet up again.' if home is None else
                    'The other player is with their own household on another lot now. Travel there to visit them.')
        for sim_id in going + stay:
            info = manager.get(sim_id)
            sim = self.instance(info)
            if sim is not None:
                self.send_away(sim, zone_id if sim_id in going else mirror.zone_id)
            elif sim_id in going and info.zone_id != zone_id:
                info.inject_into_inactive_zone(zone_id, start_away_actions=False)

        token = self.token

        def lend():
            if not self.on or self.token != token:
                return      # they have connected anew since, and that has settled where they go
            self.look()
            self.send_order(start, sims=going, trip=trip,
                            edit=None if zone_id else functools.partial(merge.put_on, sims=people, zone_id=start))
        self.clearing = going + stay, time.time() + SECONDS_TO_CLEAR_OUT, functools.partial(mirror.world.save_then, lend)

    def stay_behind(self, zone_id, present, house, going):
        """Host: we left without the joiner's Sim, so they keep the old lot. Called while our next lot is loading."""
        from housemates.handover import new_token
        mirror = self.mirror
        note = mirror.homes.note()
        if note is not None:
            self.leave_home(note, zone_id, house, going)
            return
        self.begin(new_token(), house, (present & house) - going)
        self.session = mirror.their_session
        if mirror.world.home_of(mirror.homes.ours) == zone_id:      # from a club or the like they come home together
            self.stayed = self.joiners - {mirror.their_sim_id}
        self.here, self.their_here, self.their_zone = set(going), present - going, zone_id
        mirror.log('splitting up: the joiner stays on lot %d' % zone_id)
        self.when_fresh(lambda: self.send_order(zone_id, sims=[]))

    def send_order(self, zone_id, tries=1, **more):
        """Host: lend the joiner our world to play on. They have nothing until then, so a file that is in use is waited for."""
        mirror, token = self.mirror, self.token
        try:
            mirror.handover.send_off('apart', [zone_id], token, **more, **self.order())
        except Locked as e:
            mirror.log('our world can\'t be lent right now, so it is tried again: %s' % e)
            if tries == TRIES_TO_READ:
                mirror.tell('The house the other player is going to can\'t be read from this computer\'s disk, so they have to wait. '
                            'Perhaps another program has it open.')
                mirror.link.send({'t': 'tell', 'text': 'The host\'s computer can\'t read the house you are going to yet, so please wait.'})
            mirror.world.save_then(lambda: self.send_order(zone_id, tries + 1, **more)
                                   if self.on and self.token == token and self.pending is None else None)
            mirror.world.next_try = time.time() + pause_after(tries)

    def when_fresh(self, send):
        """During a fire the game can't save, and what it has in memory is older than what the players have seen. Then the world
        goes over as soon as it can.
        """
        if self.mirror.world.fresh:
            send()
            return
        token = self.token
        self.mirror.log('our save is not up to date, so the joiner gets it later')
        self.mirror.world.save_then(lambda: send() if self.on and self.token == token else None)

    def leave_home(self, note, zone_id, house, going):
        """Host: the same, but the joiner has a household of their own. They stay here, or go home if this was our place."""
        from housemates.handover import new_token
        mirror, people, ours = self.mirror, set(note['people']), self.mirror.homes.ours
        their_home, our_home = mirror.world.home_of(note['home']) or 0, mirror.world.home_of(ours)
        self.begin(new_token(), house | people, people)
        self.home, self.session = note['home'], mirror.their_session
        stay = zone_id if not their_home or zone_id != our_home else their_home
        if mirror.their_sim_id not in people:
            mirror.their_sim_id = min(people)
        self.here, self.their_here, self.their_zone = set(going), set(people), stay
        mirror.log('splitting up: the joiner is at lot %d as household %d' % (stay, note['home']))

        edit = functools.partial(merge.put_on, sims=people, zone_id=stay) if stay != zone_id else None
        self.when_fresh(lambda: self.send_order(stay, edit=edit, sims=sorted(people) if stay != zone_id else []))

    def live_apart(self):
        """Host: the joiner is here, but has a household of their own, so they play that."""
        if self.stuck is None and time.time() > self.next_split:
            self.split(self.mirror.homes.theirs().home_zone_id, ())

    def ordered(self, message):
        """Joiner: we have been lent the world to play on, and are about to load our lot from it."""
        self.begin(message.get('token'), ids(message.get('house')), ids(message.get('joiners')))
        self.home, self.known, self.stayed = message.get('home'), {message.get('zone')}, ids(message.get('stayed'))
        self.start, self.host_sim, self.work = message.get('zone'), message.get('player'), message.get('work') is True
        self.houses = message['houses'] if isinstance(message.get('houses'), dict) else {}
        ours = len(self.mirror.world.house_marks()) if self.houses else 0
        self.short = ours > MANY_LOTS and 2 * len(self.houses) < ours
        if self.short:
            self.known = {zone for zone in self.known if str(zone) in self.houses}
            self.mirror.log('the host names only %d lots and we have %d, so ours stay' % (len(self.houses), ours))
        self.their_here, self.their_met = ids(message.get('here')), ids(message.get('met'))
        self.money_heard = message.get('money') or 0
        self.debt = message['debt'] if type(message.get('debt')) is int else 0
        self.debtor = message.get('household') or self.household_id()
        if self.houses and str(message.get('zone')) not in self.houses:
            self.purge = message.get('zone')        # once the lot we are on has been written down, because it may be this one

    def take_out(self, zone_id):
        """Joiner: the host has nothing on this lot, so what we have there is from some other game of ours."""
        if zone_id in self.visited or self.short:
            return      # no, from this one, or the host's list is broken
        try:
            self.mirror.world.put_houses({HOUSE_NAME % zone_id: None})
            self.known.add(zone_id)
        except (OSError, TypeError) as e:
            self.mirror.log('could not take our own lot %s out: %s' % (zone_id, e))

    def compare_houses(self):
        """Joiner: which lots differ from the host's. They are fetched in the background, because not every way to a lot goes
        by the scripts: the map loads one by itself."""
        here, ours, address = self.mirror.zone_id, self.mirror.world.house_marks(), self.address()
        for name in set(ours) | set(self.houses):
            if name not in self.houses:
                if int(name) not in (here, address):
                    self.take_out(int(name))
            elif ours.get(name) == self.houses[name]:
                self.known.add(int(name))
            elif name.isdigit() and int(name) != here and int(name) not in self.wanted:
                self.wanted.append(int(name))
        self.wanted.sort(key=lambda zone_id: (zone_id != address, zone_id))

    @staticmethod
    def session_of(lot):
        return str((lot or {}).get('visit')).split(' ')[0]

    # --- arriving and leaving ---------------------------------------------------------
    def land(self):
        self.landed, self.next_look, self.next_status = True, 0.0, 0.0
        # a trip doesn't put it off, or somebody who travels a lot would never send one
        self.next_copy = max(self.next_copy, time.time() + SECONDS_AFTER_A_TRIP) if self.next_copy else time.time() + SECONDS_BETWEEN_COPIES
        self.dressing = 0.0
        if self.landed_on == self.mirror.zone_id:       # the same lot again: they were in Create a Sim, which is as bad to lose as a house
            self.next_copy = min(self.next_copy, time.time() + SECONDS_AFTER_BUILDING)
        self.landed_on = self.mirror.zone_id
        self.visited.setdefault(self.mirror.zone_id, self.sim_time())
        self.sync.linked = True
        waiting, self.money = self.money, []
        for amount, reason in waiting:
            self.pay(amount, reason)

    def arrived(self):
        """A lot has loaded while we are apart."""
        if self.hinted and not self.hinted_twice and time.time() - self.hinted_at < SECONDS_TO_LOAD and self.mirror.zone_id is not None and not self.told_missing:
            self.hinted, self.hinted_twice = False, True        # it may have gone with the loading screen, so they hear it again
        first = self.mirror.role == JOIN and not self.visited
        self.land()
        self.came_to_them = self.their_zone == self.mirror.zone_id
        if self.mirror.role == HOST:
            self.tell_changes()
        if first and self.houses:
            self.compare_houses()
        if self.houses and self.mirror.zone_id not in self.known | self.strange and \
                self.houses.get(str(self.mirror.zone_id)) != self.mirror.world.house_mark(self.mirror.zone_id):
            if self.home and self.mirror.zone_id == self.address():
                if str(self.mirror.zone_id) in self.houses:
                    self.unfetched.add(self.mirror.zone_id)
                    self.mirror.tell('Your home could not be fetched from the other computer, so it may look different there. Theirs '
                                     'counts, unless you change yours in build mode.')
            else:
                self.strange.add(self.mirror.zone_id)
                self.mirror.tell('This lot could not be fetched from the other computer, so it may look different there. What you '
                                 'change about the building here is not kept.')
        if self.mirror.zone_id not in self.strange and str(self.mirror.zone_id) in self.houses:
            # what we really found, not what the host said last
            self.base.setdefault(str(self.mirror.zone_id), self.mirror.world.house_mark(self.mirror.zone_id))
        if self.mirror.zone_id in self.wanted:      # what is here now is newer than what would come
            self.wanted.remove(self.mirror.zone_id)
        if self.mirror.zone_id not in self.strange:
            self.known.add(self.mirror.zone_id)
        if self.home and self.mirror.role == JOIN and self.household_id() != self.home:
            self.mirror.tell('This is not your household. Open Manage Worlds, give the one that moved out a home, and play it.')
            return
        if self.home and self.mirror.role == HOST and self.household_id() == self.home:
            self.mirror.tell('The other player is playing this household right now, so don\'t save here. To swap with them: go back to '
                             'your own household, save there, exit to the main menu, click Host Online and pick this one on the map.')
        if self.mirror.role == HOST:
            # not before the joiner is there too, or their clock starts out behind ours
            self.sync._set_speed(self.mirror._clock(), self.speed if self.heard else PAUSED)
        if first and self.home and not self.mirror.homes.address():
            self.homeless, self.pick_at = True, time.time() + SECONDS_TO_LOOK_AROUND
            self.mirror.tell('This is your own household now, and it needs a place to live. Pick a lot on the map.')
        elif first and self.work:
            self.mirror.tell('%s has to go to work, so you went home with them. The two games keep the same time. Travel to the other '
                             'player\'s lot to meet up again.' % self.name(self.info(self.mirror.our_sim_id())))
        elif first and self.home:
            self.mirror.tell('You play your own household here, and both games keep the same time. Travel to the other player\'s '
                             'lot to visit them. Either of you can save for both.')
        elif first:
            self.mirror.tell('You are on your own lot now, and both games keep the same time. '
                             'Travel to the other player\'s lot to meet up again.')
        try:
            self.tell_missing()
        except Exception:       # it is only a message, and the lot has to go on loading
            self.mirror.trouble()

    def left(self):
        self.landed = self.homeward = self.sync.linked = self.homeless = False
        self.pick_at, self.sleepers = None, []
        self.held = self.fetching = None
        self.here = {sim_id for sim_id in self.here if self.ours(sim_id)}

    # --- every tick -------------------------------------------------------------------
    def tick(self, now):
        mirror = self.mirror
        if self.on_arrival is not None and mirror.zone_id == self.on_arrival[0] and not mirror.handover.going:
            (_lot, text, sims), self.on_arrival = self.on_arrival, None
            if self.their_zone != mirror.zone_id:       # else they are here after all
                mirror.tell(text + (' Wait until they are home again.' if any(sim_id in self.guests for sim_id in sims) else
                                    ' Invite them over from here.' if mirror.linked else ''))
        if self.news and self.pending is None and mirror.zone_id is not None and not mirror.handover.going:
            news, self.news = self.news, None
            mirror.tell(news)
        if self.saving is not None and now > self.saving[0]:
            mirror.log('saving with what the joiner sent before')
            self.old_part('did not answer in time')
            self.go_on_saving()
        if self.clearing is not None:
            going, until, then = self.clearing
            if now > until or not any(self.instance_of(sim_id) for sim_id in going):
                self.clearing = None
                then()
        if self.pending is not None and self.saving is None and mirror.zone_id is not None and not mirror.handover.going and \
                not (mirror.handover.loan and mirror.linked):       # what the joiner makes on their copy would be left out
            if self.save_locked():
                self.wait_for_quiet()
                if self.held is not None:       # or the clock would stand still, and the emergency would never end
                    self.set_off(self.held[1])
                    return
            elif mirror.building and self.held is None and not (self.home and self.pending[0] == 'cancel'):
                self.wait_for_builder()
            else:
                job, self.pending = self.pending, None
                self.waited_for = False
                try:
                    self.reload(*job)
                except Exception:
                    self.merging = None     # or every later copy would be taken for one that is being put in already
                    raise
                return
        if self.held is not None and now > self.held[0] and not mirror.handover.arriving_now(now):
            mirror.handover.incoming = None
            mirror.log('travelling without waiting for the joiner\'s copy')
            self.set_off(self.held[1])
            return
        if not self.on or not self.landed or mirror.zone_id is None:
            return
        self.last[mirror.zone_id] = self.sim_time()
        self.watch_fast(now)
        if self.late is not None and self.late[2] is None:
            self.late[2] = now + SECONDS_TO_LOOK_AROUND
        elif self.late is not None and now > self.late[2] and mirror.linked:       # else they could not take anybody in
            (sims, by, _when), self.late = self.late, None
            self.invited(sims, by)
        if self.asked is None and self.wanted and mirror.linked and not self.homeward and self.fetching is None:
            self.ask_for(self.wanted[0])
        elif self.asked is not None and now > self.asked[1]:
            if self.asked[0] in self.wanted:        # the others first
                self.wanted.append(self.wanted.pop(self.wanted.index(self.asked[0])))
            self.asked = None
        if self.fetching is not None and now > self.fetching[0] + (SECONDS_TO_LOAD if mirror.their_away and mirror.linked else 0) \
                and not mirror.handover.arriving_now(now):
            mirror.log('travelling without the host\'s version of that lot')
            self.go_there()
            return
        if not mirror.linked:
            self.tell_way_back(now)
            if self.guests:
                self.guests_cut_off()
            if now >= self.next_look:       # who and where we have been counts all the same, also after a restart
                self.next_look = now + SECONDS_BETWEEN_LOOKS
                self.look()
                self.remember()
            return
        self.cut_off = None
        if now >= self.next_look:
            self.next_look = now + SECONDS_BETWEEN_LOOKS
            before = set(self.here), set(self.met)
            self.look()
            self.settle_doubles()
            self.see_guests(now)
            window, self.our_window = self.our_window, mirror.own_window()
            if before != (self.here, self.met) or window != self.our_window or now >= self.next_status:
                self.next_status = now + SECONDS_BETWEEN_STATUSES
                self.remember()
                mirror.link.send({'t': 'status', 'zone': mirror.zone_id, 'token': self.token, 'money': self.money_heard,
                                  'gone': self.given_back(),
                                  'here': sorted(self.here), 'met': sorted(self.met),
                                  'plays': mirror.our_sim_id(), 'fast': self.our_fast, 'window': self.our_window})
        self.sync._last_heard = now     # the mirror looks after lost connections
        if self.money_out and now - self.money_sent > SECONDS_TO_RESEND_MONEY:
            self.send_money(self.money_out)
        self.sync.tick(mirror._clock(), now)
        if self.sync.too_far != self.was_far:
            self.was_far = self.sync.too_far
            if self.was_far:
                text = 'The clocks of the two games are hours apart after that loading screen. They are catching up.'
                mirror.tell(text)
                mirror.link.send({'t': 'tell', 'text': text})
        if self.pick_at is not None and now > self.pick_at + (      # they may pick a lot that is still on its way
                SECONDS_TO_FETCH_ALL if self.wanted and mirror.linked else 0):
            self.pick_at = None
            if mirror.homes.pick_home(mirror._client(), self.home) is False:
                self.pick_at = now + 60
        if mirror.role != JOIN or self.homeless:
            pass        # or on this lot only because we have no other, so this is no visit
        elif self.their_zone == mirror.zone_id:
            if self.save_locked():
                self.wait_for_quiet()
            elif not mirror.building:
                self.meet_up()
            elif not self.waited_for:
                self.waited_for = True
                mirror.tell('The other player is here. Close build mode when you are ready, and the two games are put together.')
                mirror.link.send({'t': 'tell', 'text': 'The other player is building here right now. You see them, and whoever is with them, as soon as '
                                                       'they are done.'})
        elif now >= self.next_copy or self.good_moment(now):
            self.send_copy()

    def good_moment(self, now):
        """Joiner: whether to make the next copy early. Not if nothing has happened since the last one."""
        last = self.next_copy - SECONDS_BETWEEN_COPIES
        if not self.mirror.paused_for(now, SECONDS_IN_A_WINDOW) or self.mirror.paused_since <= last or self.mirror.building:
            return False
        if self.our_window:
            return now >= last + SECONDS_FOR_NEWS
        return now >= self.next_copy - SECONDS_EARLY and self.mirror.paused_for(now, SECONDS_PAUSED)

    def built_here(self):
        """Joiner: our player has left build mode. That is a lot of work to lose, so the host gets it soon."""
        if self.on and self.landed:
            self.next_copy = min(self.next_copy, time.time() + SECONDS_AFTER_BUILDING)

    @staticmethod
    def save_locked():
        """The game does not save during a fire, a burglary and the like, and without that no world changes hands."""
        import services
        return services.get_persistence_service().is_save_locked()

    def built_late(self):
        """Joiner: our player opens build mode while the two games are being put together."""
        if self.on and self.homeward and self.mirror.handover.stopped is None:
            return      # our copy has not been made yet, so it waits until they are done
        self.mirror.tell('The two games are being put together right now, so what you build here is not kept. Wait until you see '
                         'the other player\'s game.')

    def wait_for_quiet(self):
        if not self.emergency:
            self.emergency = True
            text = 'Something is going on that keeps the game from saving, such as a fire. The two games are put together ' \
                   'as soon as it is over.'
            self.mirror.tell(text)
            self.mirror.link.send({'t': 'tell', 'text': text})

    def wait_for_builder(self):
        if not self.waited_for:
            self.waited_for = True
            zone_id, news = self.mirror.zone_id, self.pending[1] if self.pending[0] == 'merge' else {}
            theirs = self.came_to_them and any(lot == zone_id and type(when) is int and when < self.visited.get(zone_id, 0)
                                               for lot, when in news.get('zones') or ())
            self.mirror.tell('The other player is coming over. Close build mode when you are ready, then they are brought in.' + (
                ' They were here before you, so this lot goes by how they left it, and what you build right now is not kept.'
                if theirs else ''))
            self.mirror.link.send({'t': 'tell', 'text': 'The other player is building right now. You are brought over when they '
                                                        'are done.'})

    # --- the host's version of a lot --------------------------------------------------------
    def tell_changes(self):
        """Host: the lot we just left has been written down. The joiner may go there, or even move in."""
        now = self.mirror.world.house_marks()
        for lot in self.just_built:
            self.made[str(lot)] = now.get(str(lot))
        self.just_built = set()
        changed = {name: mark for name, mark in now.items() if self.sent_marks.get(name) != mark}
        if self.sent_marks and changed:
            self.sent_marks = now
            self.mirror.link.send({'t': 'changed', 'token': self.token, 'houses': changed})

    def address(self):
        """Joiner: where our own household lives, also while our player has another one of this save open."""
        if not self.home or self.household_id() == self.home:
            return self.mirror.homes.address()
        return self.mirror.world.home_of(self.home) or 0

    def own_home(self):
        """Joiner: the lot of our own household, also while a lot is loading. None if we share one with the host."""
        return (self.address() or self.mirror.world.home_of(self.home)) if self.home else None

    def lots_changed(self, houses):
        """Joiner: those are not as we have them any more, unless we have been there ourselves."""
        for name, mark in houses.items() if self.houses and isinstance(houses, dict) else ():
            if type(name) is not str or not name.isdigit() or type(mark) is not str:
                continue
            if mark in (self.houses.get(name), self.base.get(name)):
                self.houses[name] = mark        # we have heard that, or have built on it since
                continue
            self.houses[name], zone_id = mark, int(name)
            if zone_id in self.visited and zone_id not in self.built and zone_id not in (self.mirror.zone_id, self.own_home()):
                del self.visited[zone_id]       # we only looked around there, and the host has done something since
                self.base.pop(name, None)
            if zone_id not in self.visited:
                self.known.discard(zone_id)
                if zone_id not in self.wanted and zone_id != self.mirror.zone_id:
                    self.wanted.insert(0, zone_id)

    def fetch_house(self, message):
        """Joiner: our player is off to another lot. We were sent the host's world, but only the houses we needed right away: the
        others are still from our own save. True if the trip waits until this one is here."""
        zone_id, world = message.zone_id, self.mirror.world
        if self.mirror.role != JOIN or not self.on or not self.landed or self.homeward or self.mirror.handover.going:
            return False
        if self.fetching is not None:
            return True
        if not self.houses or zone_id == self.mirror.zone_id or zone_id in self.known | self.strange:
            return False
        mark = self.houses.get(str(zone_id))
        if mark == world.house_mark(zone_id):
            self.known.add(zone_id)
            return False
        if mark is None:
            self.take_out(zone_id)
            return False
        if not self.mirror.linked:
            return False
        trip = type(message)()
        trip.CopyFrom(message)
        self.fetching = time.time() + SECONDS_FOR_A_HOUSE, trip
        self.mirror.log('asking the host for lot %d' % zone_id)
        if self.asked is None or self.asked[0] != zone_id:
            self.ask_for(zone_id)
        return True

    def ask_for(self, zone_id):
        self.asked = zone_id, time.time() + SECONDS_FOR_A_HOUSE
        self.mirror.link.send({'t': 'house?', 'token': self.token, 'zone': zone_id})

    def send_house(self, zone_id):
        house = self.mirror.world.house(zone_id) if type(zone_id) is int else None
        if house is not None:
            self.mirror.handover.send_world({HOUSE_NAME % zone_id: house})
        self.mirror.link.send({'t': 'house', 'token': self.token, 'zone': zone_id})

    def house_came(self, zone_id):
        files, self.mirror.handover.arrived = self.mirror.handover.arrived, None
        if self.asked is not None and self.asked[0] == zone_id:
            self.asked = None
        if not self.landed or type(zone_id) is not int or zone_id == self.mirror.zone_id or self.mirror.handover.going:
            return      # it may be the lot that is being loaded right now
        if zone_id in self.wanted:
            self.wanted.remove(zone_id)
        if zone_id in self.visited:
            files = None        # ours is newer
        if files and list(files) == [HOUSE_NAME % zone_id]:
            try:
                self.mirror.world.put_houses(files)
                self.known.add(zone_id)
                self.strange.discard(zone_id)       # from here on it is the host's
                self.unfetched.discard(zone_id)
            except OSError as e:
                self.mirror.log('no room for the host\'s version of that lot: %s' % e)
        if self.fetching is not None and self.fetching[1].zone_id == zone_id:
            self.go_there()

    def go_there(self):
        (_until, trip), self.fetching = self.fetching, None
        self.mirror.handover.go_on(trip)

    @staticmethod
    def instance(info):
        from objects import ALL_HIDDEN_REASONS
        return info.get_sim_instance(allow_hidden_flags=ALL_HIDDEN_REASONS) if info is not None else None

    def instance_of(self, sim_id):
        import services
        return self.instance(services.sim_info_manager().get(sim_id))

    def look(self):
        """See who is here, and who is spending time with our player's Sims."""
        import services
        from interactions import ParticipantType
        from objects import ALL_HIDDEN_REASONS
        new = {info.id for info in services.active_household() or ()} - self.house - set(self.guests) - self.visitors
        if new:         # born or moved in since we split up, so they are with whoever plays them here
            self.house |= new
            self.joiners |= new if self.mirror.role == JOIN else set()
        sims = list(services.sim_info_manager().instanced_sims_gen(allow_hidden_flags=ALL_HIDDEN_REASONS))
        self.here = {sim.id for sim in sims}
        self.went_along()
        for sim in sims:
            if not self.ours(sim.id):
                continue
            company = {other.id for group in sim.get_groups_for_sim_gen() for other in group}
            for interaction in list(sim.si_state):
                company.update(other.id for other in interaction.get_participants(ParticipantType.AllSims) or ())
            self.met |= {sim_id for sim_id in company if type(sim_id) is int and sim_id in self.here} - self.house - set(self.guests)

    def around(self, sim_ids):
        """Which of these Sims are on our lot."""
        return {sim_id for sim_id in sim_ids if self.info(sim_id) is not None and self.instance(self.info(sim_id)) is not None}

    def went_along(self):
        """Joiner: whoever is with our player on another lot did not stay at home, so they come back together."""
        if self.mirror.role == JOIN and self.mirror.zone_id != self.start:
            self.stayed -= self.here

    def settle_doubles(self):
        import services
        leaving = self.clearing[0] if self.clearing is not None else ()
        for sim_id in self.here & (self.their_here | self.their_met | self.house):
            if sim_id in leaving or self.ours(sim_id) or self.wins(sim_id):
                continue
            info = services.sim_info_manager().get(sim_id)
            sim = self.instance(info)
            if sim is None or sim.is_being_destroyed:
                continue
            self.mirror.log('SLIP: %s was on both lots and stays on the other one. Came here by: %s' % (
                self.name(info), self.spawned_by.get(sim_id, 'was here before')))
            self.met.discard(sim_id)
            self.send_away(sim, self.their_zone if self.their_zone not in (None, self.mirror.zone_id)
                           else info.household.home_zone_id or 0)

    # --- messages -----------------------------------------------------------------------
    def given_back(self):
        """What our game gave a Sim back from the lot the others are on: the game made a new one, and theirs still has the old one."""
        try:
            import services
            return sorted(services.get_object_lost_and_found_service().clones_to_delete_by_zone.get(self.their_zone) or ())[:MOST_GIVEN_BACK]
        except Exception:       # only a wish. Without it, the old one goes when the two games are put together
            return []

    def take_away(self, things):
        """Host: the joiner's Sim has these back already, so the old ones go now, before somebody here takes them as well. Only what
        our own game has noted as forgotten by one of the joiner's Sims."""
        if self.mirror.role != HOST or not things:
            return
        try:
            import services
            lost = services.get_object_lost_and_found_service()
            for note in list(lost.registered_object_locators):
                if note.object_id not in things or note.sim_id not in self.joiners or note.zone_id != self.mirror.zone_id:
                    continue
                thing = services.object_manager().get(note.object_id)
                if thing is None or thing.in_use:       # it is said again and again, so it goes when they are done with it
                    continue
                lost.remove_object(note.object_id)
                thing.destroy(source=self, cause='Its owner has it back in the other game')
                self.mirror.log('thing %d went from this lot, its owner has it back' % note.object_id)
        except Exception:
            self.mirror.trouble()

    def receive(self, message):
        kind = message.get('t')
        if not self.on:
            if kind == 'status' and self.mirror.role == HOST and message.get('token') is not None:
                self.stray = True       # we gave that time apart up, and they are playing it all the same
            return
        if message.get('token', self.token) != self.token:
            if kind == 'status' and self.mirror.role == HOST:
                self.odd += 1
                if self.odd % STATUSES_TO_WONDER == 0:      # they are apart as well, but on some other copy. Have them bring it
                    self.mirror.link.send({'t': 'where', 'protocol': PROTOCOL, 'game': self.mirror.game_version(),
                                           'mods': self.mirror.mods.fingerprint()})
            return
        self.odd = 0
        if kind == 'house?' and self.mirror.role == HOST:
            self.send_house(message.get('zone'))
        elif kind == 'changed' and self.mirror.role == JOIN:
            self.lots_changed(message.get('houses'))
        elif kind == 'house' and self.mirror.role == JOIN:
            self.house_came(message.get('zone'))
        elif kind == 'status':
            self.mirror.callers.hear(message.get('plays'))
            heard = message.get('money')
            if type(heard) is int:
                self.money_out = [change for change in self.money_out if change[0] > heard]
            if self.their_zone == self.mirror.zone_id != message.get('zone'):
                self.waited_for = False         # they have left again, so the next time is said again
            self.their_zone = message.get('zone')
            if self.mirror.role == HOST and self.landed and type(self.their_zone) is int:
                self.their_last[self.their_zone] = self.sim_time()
            if self.their_zone != self.mirror.zone_id:
                self.came_to_them = False       # they have left, so from now on the lot is as we make it
            self.their_here, self.their_met = ids(message.get('here')), ids(message.get('met'))
            self.hear_fast(message.get('fast') is True)
            self.their_window = message.get('window') if message.get('window') in ('question', 'window') else None
            if self.their_look is not None:
                self.they_are_dressed()
            if self.landed:
                self.speed_up_again()
                self.take_away(ids(message.get('gone')))
            if not self.heard and self.mirror.role == HOST:
                self.heard = True
                if self.landed:
                    self.sync._set_speed(self.mirror._clock(), self.speed)
        elif kind == 'money':
            self.take_money(message.get('n'), message.get('amount'), message.get('reason'))
        elif kind == 'invite':
            by = message.get('by')
            self.invited(ids(message.get('sims')), by if isinstance(by, str) else 'The other player')
        elif kind == 'guests':
            self.coming(ids(message.get('sims')) & self.house)
        elif kind == 'home':
            self.gone_home(ids(message.get('sims')) & self.visitors)
        elif kind == 'stay' and self.mirror.role == HOST and self.pending is None:      # or we know already, and it is said again
            self.cancel(stayed=True)
            self.next_split = time.time() + SECONDS_BETWEEN_SPLITS
        elif kind == 'meet' and self.mirror.role == JOIN and not self.homeward:
            here = self.landed and message.get('zone') == self.mirror.zone_id
            if here and not self.mirror.building and not self.save_locked():
                self.meet_up('The other player is on their way to you. One moment while the two games are put together.')
            else:
                self.mirror.link.send({'t': 'busy', 'token': self.token})
        elif kind == 'copy?' and self.mirror.role == JOIN and self.mirror.saving.waits is not None and self.landed:
            self.send_now()             # both players save at the same time, and ours is written down already
        elif kind == 'copy?' and self.mirror.role == JOIN:
            if self.landed and self.mirror.building:
                self.mirror.link.send({'t': 'busy', 'token': self.token, 'what': 'copy'})
            self.send_copy()
        elif kind == 'copy' and self.mirror.role == HOST:
            fair(message)
            files = self.mirror.handover.take()
            if files is not None:
                self.latest, self.latest_at, self.latest_sim, self.gone_sim = (message, files), time.time(), self.game_time(), None
            elif self.saving is not None:
                self.old_part('could not send their part whole')
            self.go_on_saving()
        elif kind == 'busy' and message.get('what') == 'copy':
            if self.saving is not None:
                self.old_part('is building right now')
                self.go_on_saving()
        elif kind == 'busy' and self.held is not None:
            self.held = 0.0, self.held[1]
        elif kind in ('time', 'want_speed') and self.landed:
            self.sync.receive(self.mirror._clock(), message)
            self.sync._last_heard = time.time()
            if kind == 'want_speed' and message.get('speed'):
                self.explain_pause()

    def explain_pause(self):
        """Host: the joiner pressed play, but a window that is open here holds the clock, and they can't see it."""
        now = time.time()
        if plain_speed(self.mirror._clock().clock_speed) == PAUSED and now >= self.mirror._excused.get(JOIN, 0.0):
            self.mirror._excuse(JOIN, now)

    def lot_said(self, message):
        """Host: the joiner asks for our picture, so unless it asked before we split up, their copy is gone."""
        self.stray = False
        if self.pending is not None:
            if self.pending[0] == 'cancel':
                self.mirror.their_lot = message     # they are ready for whatever comes next
            return      # or they have just handed it back
        if self.mirror.handover.asked_again and self.session in (None, self.session_of(message)):
            return      # ... and are about to do it again
        if self.heard or self.relinked or self.session_of(message) != self.session and self.session is not None:
            self.cancel(stayed=not self.heard and self.session_of(message) == self.session)
            self.mirror.their_lot = message

    # --- so a crash of the host's game does not cost the joiner their time apart -----------
    def record_path(self):
        return os.path.join(self.mirror.link.folder, RECORD)

    def remember(self):
        """Host: what we need to know to put the joiner's copy into our world, also in a game started later."""
        if self.mirror.role != HOST or self.pending is not None and self.pending[0] == 'cancel':
            return      # the note is the one of the time apart before this by now
        record = {'token': self.token, 'money': self.money_heard, 'household': self.household_id(), 'met': sorted(self.met),
                  'own': sorted(self.own), 'hosted': sorted(self.hosted), 'unsaved': self.unsaved, 'built': sorted(self.built), 'made': self.made,
                  'stayed': sorted(self.stayed), 'shared': sorted(self.shared), 'home': self.home,
                  'heard': self.heard, 'last': {str(lot): when - when % TICKS_TO_ROUND for lot, when in self.last.items()},
                  'their_last': {str(lot): when - when % TICKS_TO_ROUND for lot, when in self.their_last.items()},
                  'visited': sorted([zone_id, when] for zone_id, when in self.visited.items())}
        self.counted.add(self.token)
        if self.recorded is None:
            self.keep_older()
        if self.older is not None:
            record['older'] = self.older
        if record != self.recorded and not 0 < self.next_note - time.time() < SECONDS_BETWEEN_NOTES:
            self.noted = record
            try:
                self.write_record(record)
                self.recorded = record
            except OSError as e:
                self.next_note = time.time() + SECONDS_BETWEEN_NOTES        # not four times a second, for as long as the disk refuses
                self.mirror.log('could not note down the split: %s' % e)

    def keep_older(self):
        """A note about another split is still there, so our game was restarted and the joiner's copy of that one may still come."""
        record = self.read_record()
        if record.get('token') not in (None, self.token) and record.get('household') == self.household_id():
            self.older, last = record, record
            for _ in range(OLDER_SPLITS - 1):
                last = last['older'] if isinstance(last.get('older'), dict) else last
            last.pop('older', None)

    def waits_for(self, token):
        """Host: whether this is a time apart from before a restart that never came back."""
        older = self.older
        while isinstance(older, dict):
            if older.get('token') == token:
                return True
            older = older.get('older')
        return False

    def write_record(self, record):
        self.unwritten = json.dumps(record)     # a full disk must not make us forget it while this game is open
        notes, slot = self.sure_notes(), self.slot()
        before = notes.pop(slot, None)      # the newest goes last, because the first ones are forgotten
        notes.pop(self.aside(slot, record.get('household')), None)      # that one is in `record`, see keep_older
        if before is not None and before.get('household') != record.get('household'):
            notes[self.aside(slot, before.get('household'))] = before   # in the same save, but it waits for that household
        self.write_notes(dict(notes, **{self.slot(): record}))
        self.unwritten = None

    def read_record(self):
        """The note for the save that is open."""
        try:
            if self.unwritten is not None:
                return json.loads(self.unwritten)
        except ValueError:
            return {}
        notes, slot = self.read_notes(), self.slot()
        note = notes.get(slot) or notes.get(ANY_SAVE) or {}
        if note.get('household') != self.household_id():
            return notes.get(self.aside(slot, self.household_id())) or note
        return note

    @staticmethod
    def aside(slot, household):
        """Where the note of a household is while another one of the same save has a newer one."""
        return '%s/%s' % (slot, household)

    def slot(self):
        """Each save has its own note, because what the joiner did in one must not end up in another of the same family."""
        current = self.mirror.world.current
        return ANY_SAVE if current is None else str(current)

    def read_notes(self):
        """{save slot: its note}. Early versions had only one, and it did not say which save it was about."""
        try:
            return self.sure_notes()
        except OSError:
            return json.loads(json.dumps(self.last_notes))      # in use for a moment, so as they were when we could read them last

    def sure_notes(self):
        """The same for who writes them again. OSError if they can't be read right now: the notes of other saves must not get lost."""
        path = self.record_path()
        for left in (2, 1, 0):
            try:
                with io.open(path, encoding='utf-8') as f:
                    notes = json.load(f)
                notes = notes['saves'] if 'saves' in notes else {ANY_SAVE: notes}
                notes = {slot: note for slot, note in notes.items() if isinstance(note, dict)}
                break
            except FileNotFoundError:
                notes = {}
                break
            except OSError:
                if not left:
                    raise
                time.sleep(0.03)
            except (ValueError, TypeError, AttributeError):
                self.mirror.log('%s is damaged. It is kept as %s.old' % (RECORD, RECORD))
                os.replace(path, path + '.old')
                notes = {}
                break
        self.last_notes = json.loads(json.dumps(notes))
        return notes

    def write_notes(self, notes):
        path = self.record_path()
        if self.slot() != ANY_SAVE:
            notes.pop(ANY_SAVE, None)       # by now it is in the one for this save, or over
        if not notes:
            os.remove(path)
            return
        for slot in list(notes)[:-SAVES_KEPT_IN_MIND]:
            del notes[slot]
        with io.open(path + '.new', 'w', encoding='utf-8') as f:
            f.write(json.dumps({'saves': notes}))
        os.replace(path + '.new', path)

    def money_is_saved(self):
        """Only now that the slot is on the disk. If it is not, the same money has to count again in a game started later."""
        saved, self.being_saved = self.being_saved, 0
        if not saved:
            return
        if self.on:
            self.unsaved -= saved
            self.remember()
            return
        record = self.read_record()         # put together, or it could not be: only the note is left
        if record.get('token') in self.counted and record.get('unsaved'):
            try:
                self.write_record(dict(record, unsaved=int(record['unsaved']) - saved))
            except OSError as e:
                self.mirror.log('could not note that the money is saved: %s' % e)

    def saved_in(self, slot):
        """Our player has saved. If that was in another slot, this game belongs to that one now, and what we wait for fits both."""
        self.money_is_saved()
        before, record = self.slot(), self.read_record()
        self.mirror.world.current = slot
        if before == str(slot):
            return
        try:
            notes = self.sure_notes()
        except OSError as e:
            self.mirror.log('could not note which save the split is in: %s' % e)
            return
        ours = {key: note for key, note in notes.items() if key.split('/')[0] == before}
        for key in [key for key in notes if key.split('/')[0] == str(slot) or before == '0' and key in ours]:
            del notes[key]              # what was in there is gone, and slot 0 is none of its own
        notes.update((str(slot) + key[len(before):], note) for key, note in ours.items())
        if record and record not in ours.values():
            notes[str(slot)] = record
        try:
            self.write_notes(notes)
        except OSError as e:
            self.mirror.log('could not note which save the split is in: %s' % e)

    def in_other_save(self, token):
        """Host: whether this time apart began in another save than the one that is open, or with another household of ours."""
        for slot, note in self.read_notes().items():
            here = slot.split('/')[0] in (self.slot(), ANY_SAVE)
            while isinstance(note, dict):
                if token is not None and note.get('token') == token:
                    return not here or not note.get('together') and note.get('household') != self.household_id()
                note = note.get('older')
        return False

    def awaited(self):
        """Host: our game was restarted while we were apart, and the joiner has not brought back what they did.

        Also if we never heard that they reached their lot: we may have left while it was loading, and they have played since. Whether
        they still have something is up to them, and until they say so nobody is told that all is saved."""
        if self.on or not self.mirror.linked or (self.mirror.their_lot or {}).get('owes') is False:
            return False
        record = self.read_record()
        return bool(record.get('token') and not record.get('together') and record.get('household') == self.household_id())

    def recall(self, token):
        """Host: true if this is the copy we lent before a crash or a failed merge, and it belongs to this household."""
        try:
            record = self.noted if self.noted is not None and self.noted['token'] == token else self.read_record()
            known = token in self.counted
            since, built, last, shared = [], [], {}, []
            while record.get('token') != token and isinstance(record.get('older'), dict):
                if record.get('heard') or record.get('together'):
                    return False        # the joiner has played a newer one since
                since, built = since + record['visited'], built + record.get('built', [])      # where our player has been later on
                last, shared = {**(record.get('last') or {}), **last}, shared + record.get('shared', [])
                record = record['older']
            if record['token'] != token or record['household'] != self.household_id() or record.get('together'):
                return False
            self.token, self.met, self.money_heard = token, ids(record['met']), int(record['money'])
            self.hosted, self.stayed = ids(record.get('hosted')), ids(record.get('stayed'))
            self.own = ids(record.get('own'))
            self.shared = ids(record.get('shared', []) + shared)
            self.home = record['home'] if type(record.get('home')) is int else None
            self.visited = {zone_id: when for zone_id, when in since}
            self.visited.update((zone_id, when) for zone_id, when in record['visited'])
            self.last = {int(lot): when for lot, when in {**(record.get('last') or {}), **last}.items()}
            self.their_last = {int(lot): when for lot, when in (record.get('their_last') or {}).items()}
            self.built, self.made = ids(record.get('built', []) + built), dict(record.get('made') or {})
            self.unsaved = int(record.get('unsaved') or 0)
            if self.unsaved and not known:      # it counted in a game that was closed before it was saved
                self.pay(self.unsaved, 0)
            return True
        except (IOError, OSError, ValueError, KeyError, TypeError):
            return False

    def watch_alone(self, now):
        """Host, or on our own: after a crash or a failed merge the joiner's copy may still come. Lots our player has spent time on
        since then stay as we have them."""
        mirror = self.mirror
        if now < self.next_note or self.on or mirror.role == JOIN or mirror.joined or mirror.zone_id is None:
            return
        self.next_note = now + 10
        self.note_lot()
        self.try_again(now)     # after that, or it would not know yet that our player is building right here

    def note_lot(self):
        mirror = self.mirror
        try:
            record = self.read_record()
            if record['household'] != self.household_id():
                return
            built = record.setdefault('built', [])
            zone_id, when = mirror.zone_id, self.sim_time()
            if not mirror.streaming:
                self.together = None
            elif self.together is None:
                self.together = when
            elif when - self.together > TICKS_TOGETHER and not record.get('together'):
                record['together'] = True
                self.noted = record if self.noted is not None else None     # first, because the disk may refuse the note
                self.write_record(record)
                mirror.log('they have played together since, so an older time apart no longer fits')
            if self.stay is None or self.stay[0] != zone_id:
                self.stay = zone_id, when
            here = self.around(ids(record.get('stayed')))
            self.since = {sim_id: self.since.get(sim_id, when) for sim_id in here}
            with_us = {sim_id for sim_id in here if when - self.since[sim_id] > TICKS_TO_ARRIVE // 2} - ids(record.get('shared'))
            if with_us:
                record['shared'] = sorted(with_us | ids(record.get('shared')))
                if record.get('token') == self.token:
                    self.shared |= with_us      # the copy has arrived already, and waits for something
            new = zone_id not in {lot for lot, _when in record['visited']}
            if new and when - self.stay[1] > TICKS_TO_ARRIVE // 2 or self.built_on == zone_id and (new or zone_id not in built):
                if new:
                    record['visited'].append([zone_id, self.stay[1]])
                if self.built_on == zone_id and zone_id not in built:
                    built.append(zone_id)
                if self.noted is not None:
                    self.noted = record
                self.write_record(record)
                mirror.log('lot %d stays as it is here if the joiner\'s copy still comes' % zone_id)
            elif with_us or self.unwritten is not None:
                self.noted = record if self.noted is not None else None
                self.write_record(record)       # there may be room by now
        except (IOError, OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def other_household(self):
        """Host: our player has another household of this save open right now, and may well come back."""
        household = self.read_record().get('household')
        return household is not None and household != self.household_id()

    def try_again(self, now):
        """Host: a copy could not be put into our world. The joiner still has it, so ask for it once that may work."""
        handover = self.mirror.handover
        if self.failed is None or now < self.failed[1] or self.pending is not None or self.merging is not None or handover.loan or \
                handover.going or self.kept is None and (not self.mirror.linked or self.mirror.their_away):
            return
        try:
            room = shutil.disk_usage(self.mirror.world.folder() or os.path.dirname(self.record_path())).free
        except OSError:
            room = ROOM_FOR_A_MERGE
        if room < ROOM_FOR_A_MERGE:
            self.failed = self.failed[0], now + SECONDS_BETWEEN_REMINDERS
            self.mirror.tell('The disk of this computer is full, so the two games can\'t be put together yet. Free up some space, '
                             'then it goes on by itself.')
            return
        if self.stuck is not None and self.other_household():
            return
        self.failed = None
        if self.kept is not None:       # we have it ourselves, whatever became of the joiner's
            (message, files, _session), self.kept = self.kept, None
            if self.recall(message.get('loan')):
                self.mirror.log('trying to add their time apart again')
                self.merging, self.pending = self.token, ('merge', message, files)
                return
        self.mirror.log('asking for the time apart that could not be added')
        self.mirror.link.send({'t': 'again'})

    def drop(self):
        """Our player leaves for the main menu, and whatever waits here belongs to the save that was open."""
        self.pending = self.merging = self.stuck = self.kept = self.failed = self.older = None
        self.next_split, self.tries, self.together = 0.0, 0, None
        self.counted, self.given_up, self.turned_down = set(), set(), set()
        self.stray = False
        self.built_on = self.news = self.their_zone = None
        self.reset()

    def forget(self, called_off=False):
        """This time apart is over. If it was called off, one from before it may still come back."""
        older = self.older if called_off else None
        if older is not None:
            known = {lot for lot, _when in older['visited']}
            older = dict(older, visited=older['visited'] + [[lot, when] for lot, when in self.visited.items() if lot not in known],
                         built=sorted(set(older.get('built', [])) | self.built),
                         last={**(older.get('last') or {}), **{str(lot): when for lot, when in self.last.items()}})
        self.noted = self.older = self.unwritten = None
        try:
            if older is not None:
                self.write_record(older)
            else:
                notes = self.sure_notes()
                key = self.aside(self.slot(), self.household_id())      # a note of the other household stays
                if key not in notes:
                    key = self.slot()
                    if notes.get(key, {}).get('household') not in (None, self.household_id()):
                        return
                if notes.pop(key, None) is not None or ANY_SAVE in notes:
                    self.write_notes(notes)
        except OSError:
            pass

    # --- so the host can save for both -----------------------------------------------------------
    def report(self, kind):
        """Joiner: what our copy of the world is, to go with it. The host's Sims who visited us are still the host's."""
        return {'t': kind, 'what': 'apart', 'loan': self.token, 'token': self.token, 'world': True, 'zone': self.mirror.zone_id,
                'joiners': sorted(self.joiners), 'stayed': sorted(self.stayed - {self.mirror.our_sim_id()}),
                'met': sorted(self.met - self.hosted), 'hosted': sorted(self.hosted),
                'sim': self.mirror.our_sim_id(), 'address': self.address() if self.home else 0,
                'base': self.base, 'built': sorted(self.built), 'last': {str(lot): when for lot, when in self.last.items()},
                'unfetched': sorted(self.unfetched),
                'zones': [[zone_id, when] for zone_id, when in self.visited.items() if zone_id not in self.strange]}

    def send_copy(self):
        """Joiner: the host gets to keep our time apart as it is now, and we play on."""
        if not self.landed or self.homeward or self.copying or self.mirror.building:
            self.next_copy = time.time() + SECONDS_TO_TRY_A_COPY       # as soon as that is over
            return
        self.next_copy = time.time() + SECONDS_BETWEEN_COPIES
        self.copying = True

        def pack():
            self.copying = False
            if self.on and self.landed and not self.homeward and self.mirror.linked:
                self.look()
                self.mirror.handover.send_world(self.mirror.world.pack(set(self.visited) - self.strange))
                self.mirror.link.send(self.report('copy'))
        self.mirror.world.save_then(pack)

    def send_now(self):
        """Joiner: the same, while our player saves. The world has just been written down for that."""
        self.look()
        self.mirror.handover.send_world(self.mirror.world.pack(set(self.visited) - self.strange))
        self.mirror.link.send(self.report('copy'))
        self.next_copy = time.time() + SECONDS_BETWEEN_COPIES

    def ask(self, go_on):
        """Host: our player is saving. True if that waits a moment for the joiner's latest."""
        self.lacking = False
        if self.mirror.role == HOST and self.stuck is not None:
            self.lacking = True
            self.mirror.tell('What the other player did while you were apart is not in this save yet, because the two games could not '
                             'be put together. Wait until you are playing together again and save once more, before you both quit.')
            return False
        if self.mirror.role == HOST and self.on and self.landed and self.heard and (not self.mirror.linked or self.mirror.their_away):
            self.old_part('is not connected right now' if not self.mirror.linked else 'is in a loading screen')
            return False
        if self.mirror.role != HOST or not self.on or not self.landed or not self.heard or not self.mirror.linked or \
                self.mirror.their_away or self.held is not None or self.pending is not None or \
                self.mirror.saving.under_way and self.mirror.saving.whole(time.time()):     # they have sent it along with their wish
            return False
        self.saving = time.time() + SECONDS_TO_BE_COPIED, go_on
        self.mirror.link.send({'t': 'copy?', 'token': self.token})
        return True

    def old_part(self, why):
        """Host: our player's save goes on without the joiner's latest, and they should know."""
        self.lacking = True
        minutes = int((time.time() - self.latest_at) // 60) + 1
        if self.said_bye:       # so saving again would change nothing
            missing = self.missing()
            self.mirror.tell('The other player has left, so %s' % (
                'their part of this save is from when they left.' if missing == '' else
                'their part of this save is from %s (in the game) before they left.' % missing if missing else
                'their part of this save is from up to %d minute%s before they left.' % (minutes, '' if minutes == 1 else 's') if self.latest is not None else
                'what they did since you split up is not in this save. If their game is still open, it comes in when they join you again.'))
            return
        self.mirror.tell('The other player %s, so %s Save again in a while, before you both quit.' % (
            why, 'their part of this save is up to %d minute%s old.' % (minutes, '' if minutes == 1 else 's')
            if self.latest is not None else 'what they have done since you split up is not in this save yet.'))

    def go_on_saving(self):
        saving, self.saving = self.saving, None
        if saving is not None:
            saving[1]()

    def complete(self, save):
        """Host: a save slot is about to be written. The same save with what the joiner did since we split up, and the houses
        that go with it."""
        if self.mirror.role != HOST:
            return None
        if self.mirror.world.slot != AUTOSAVE:      # nobody opens that one unless the others are lost
            note = {} if self.on else self.read_record()        # after a merge that failed, only the note still has it
            self.being_saved = self.unsaved if self.on else int(note.get('unsaved') or 0) if note.get('token') in self.counted else 0
        if not self.on:
            return None
        if self.latest is None:
            return None
        message, files = self.latest
        both = type(save)()
        both.CopyFrom(save)
        zones = [lot for lot in self.new_lots(message) if lot != self.mirror.zone_id]
        if message.get('address') == self.mirror.zone_id and self.mirror.world.slot != AUTOSAVE and \
                message['address'] in ids(message.get('built')):
            self.lacking = 'house'
            self.mirror.tell(IN_THEIR_HOUSE)
        self.join(both, files, dict(message, were=sorted(self.joiners), own=sorted(self.own)), ids(message.get('met')) - self.met, zones, self.hosted)
        self.mirror.log('saving the joiner\'s part too')
        return both, merge.houses(files, zones)

    def their_note(self, people=()):
        """The joiner's household as of the split this is about. Our player may have picked it on the map since: then it is ours
        to play from now on, but in the joiner's copy it is still the one they played, and ours is only a neighbour there."""
        note = self.mirror.homes.note()
        if self.home and (note is None or note['home'] != self.home):
            return {'home': self.home, 'people': sorted(people or self.joiners)}
        return note

    def join(self, save, files, message, met, zones, hosted=(), note=None):
        """Put what the joiner did into this save of ours."""
        theirs, us = merge.read(type(save), files), (self.household_id(), self.mirror.our_sim_id())
        homes, sims = {home.household_id for home in save.households}, {sim.sim_id for sim in save.sims}
        # Who stayed with us was only played here, whatever the other game says.
        own = ids(message.get('own'))
        message, met = dict(message, joiners=sorted(ids(message.get('joiners')) - own)), met - own
        note, were = note or self.their_note(ids(message.get('joiners'))), ids(message.get('joiners')) | ids(message.get('were'))
        if note is not None:
            for line in merge.born_twice(save, theirs, note['home']):
                self.mirror.log('merge: %s' % line)
        for line in merge.merge(save, theirs, ids(message.get('joiners')), met, zones, hosted, ids(message.get('hosted')),
                                self.household_id() if note is None else None):
            self.mirror.log('merge: %s' % line)
        if note is not None:
            for line in merge.take_home(save, theirs, note['home'], were):
                self.mirror.log('merge: %s' % line)
        if us[0] in homes and us[0] not in {home.household_id for home in save.households} or \
                us[1] in sims and us[1] not in {sim.sim_id for sim in save.sims}:
            raise ValueError('our own household or Sim would be gone')
        return note

    def new_lots(self, message, zone_id=None):
        """The lots the joiner was on that count: not the ones we changed too, unless what we did is in theirs already.
        The house they lived in when we split up is always theirs. One they have moved into since is not, if we built on it."""
        zones, marks = [], self.mirror.world.house_marks()
        base = message['base'] if isinstance(message.get('base'), dict) else {}
        note, built = self.mirror.homes.note(), ids(message.get('built'))
        home = self.home or note and note['home']       # after a restart only the note knows
        lived = self.mirror.world.home_of(home) if home else None
        last = message['last'] if isinstance(message.get('last'), dict) else {}
        unfetched = ids(message.get('unfetched'))
        for lot, when in message.get('zones') or ():
            ours = self.visited.get(lot)
            if lot in unfetched and marks.get(str(lot)) is not None:        # it never was our version of it
                if lot not in built:
                    self.mirror.log('lot %s is from the joiner\'s own save, keeping ours' % lot)
                    continue
                if lot not in self.overruled:
                    self.overruled.add(lot)
                    self.mirror.tell('The second player\'s home could not be fetched in time, and they have built there. It goes by how '
                                     'they left it.')
            first = ours is not None and type(when) is int and when < ours
            # only they have built there, and our player has not been back since
            built_last = lot in built and lot not in self.built and lot != self.mirror.zone_id and ours is not None and \
                type(last.get(str(lot))) is int and max(last[str(lot)], self.their_last.get(lot, 0)) > max(ours, self.last.get(lot, 0))
            same = lot != self.mirror.zone_id and base.get(str(lot)) is not None and base[str(lot)] == marks.get(str(lot))
            if ours is None or same or lot in unfetched and lot in built or lot == message.get('address') and (
                    lot == lived or lot not in self.built or first and lot in built or
                    # they moved into what our player has built, so theirs is the newer one
                    base.get(str(lot)) is not None and base[str(lot)] == self.made.get(str(lot))) or \
                    built_last or lot == zone_id and self.came_to_them and first:
                zones.append(lot)
                if lot in self.built and ours is not None and not same and lot not in self.overruled:
                    self.overruled.add(lot)
                    self.mirror.tell('You have built on %s while you were apart. It goes by how they left it.' % (
                        'the second player\'s home' if lot == message.get('address') else 'a lot the second player was on'))
            else:
                self.mirror.log('lot %s changed in both games, keeping ours' % lot)
                if lot in self.overruled or lot != message.get('address') and lot not in built:
                    continue        # they know, or have only looked around there
                self.overruled.add(lot)
                if lot != message.get('address'):
                    text = 'Both players have been on a lot where the second player built. It stays as it is on the host\'s computer.'
                    self.mirror.tell(text)
                    self.mirror.link.send({'t': 'tell', 'text': text})
                else:
                    text = 'Both players changed the second player\'s new house while they were apart. It stays as it is on the ' \
                           'host\'s computer.'
                    self.mirror.tell(text)
                    self.mirror.link.send({'t': 'tell', 'text': text})
        return zones

    def cancel(self, stayed=False):
        if self.latest is not None:
            self.mirror.log('the joiner lost their copy, so we use the last one they sent')
            missing = self.missing()
            self.mirror.tell('The other player\'s game closed while you were apart. What they did %s is being added to yours.' % (
                'until then' if missing == '' else 'until %s (in the game) before that' % missing if missing else 'until a few minutes ago'))
            message, files = self.latest
            self.merging = self.token
            self.pending = 'merge', message, files
            return
        self.clearing = None
        if stayed:
            self.mirror.log('the joiner could not leave, so their Sims come back as they left')
            self.mirror.tell('The other player could not get to that lot. ' + (
                'It is tried again.' if self.home else 'Their Sims are coming back.'))
            self.pending = ('cancel',)
            self.forget(called_off=True)
            return
        self.mirror.log('the joiner lost their copy, so their Sims come back as they left')
        missing = self.missing()
        self.mirror.tell('The other player\'s game closed %s. ' % ('right after you split up' if missing == '' else 'while you were apart') + (
            'Their Sims are coming back as they left.' if not self.home else 'Their household is as it was then.' if missing == '' else
            'Their household is as it was when you split up%s.' % (', %s (in the game) before that' % missing if missing else '')))
        self.pending = ('cancel',)
        self.forget(called_off=True)

    def lost_host(self):
        """Joiner: the host's game is asking where we are, so it was restarted and knows nothing of this."""
        if not self.landed:
            return      # it keeps asking
        if self.mirror.building or self.save_locked():
            if not self.mirror.building:
                self.wait_for_quiet()
            elif not self.waited_for:
                self.waited_for = True
                self.mirror.tell('The other game was restarted. Close build mode when you are ready, and the two games are put '
                                 'together again.')
            return
        # it kept a note of what it lent us, so it can still take it back
        self.meet_up('This is another game than the one you were in. One moment while what you did there is put aside for it.'
                     if self.whose not in (None, self.mirror.handover.host) and self.mirror.handover.host else
                     'The other game was restarted. One moment while the two games are put together.', stay=True)

    # --- meeting up ----------------------------------------------------------------------
    def near(self, message):
        """Whether this trip goes to the lot the other player is on."""
        return self.on and self.landed and self.mirror.linked and not self.mirror.handover.going and \
            self.their_zone is not None and message.zone_id == self.their_zone != self.mirror.zone_id

    def not_along(self, message):
        """While apart, our player goes somewhere with Sims who are in the other game. They would just not arrive there, so say so."""
        self.on_arrival = None
        if not self.on or self.mirror.zone_id is None or message.zone_id == self.their_zone:
            return
        import services
        manager, out = services.sim_info_manager(), [sim_id for sim_id in message.sim_ids if self.locked(sim_id)]
        if not out or len(out) == len(message.sim_ids):
            return
        coming = [sim_id for sim_id in message.sim_ids if sim_id not in out]
        del message.sim_ids[:]
        message.sim_ids.extend(coming)
        names = [self.name(info) for info in filter(None, (manager.get(sim_id) for sim_id in out))]
        if names:
            self.mirror.log('not along to lot %d: %s' % (message.zone_id, ', '.join(names)))
            self.on_arrival = message.zone_id, '%s could not come along, because %s in the other player\'s game right now.' % (
                ' and '.join(names), 'they are' if len(names) > 1 else 'this Sim is'), out

    def call_ahead(self, message):
        """Host: our player is off to the joiner's lot. True if the trip waits for the joiner's copy.

        Then the lot is loaded once, with everything in it, and nobody who is there has to load anything.
        """
        mirror = self.mirror
        if self.held is not None:
            return True
        if not self.near(message) or not self.heard or self.pending is not None or self.save_locked() or \
                mirror.our_sim_id() not in message.sim_ids:
            return False
        trip = type(message)()
        trip.CopyFrom(message)
        self.held = time.time() + SECONDS_TO_BE_MET, trip
        mirror._pause()
        mirror.log('asking the joiner for their copy before we go to lot %d' % message.zone_id)
        mirror.link.send({'t': 'meet', 'token': self.token, 'zone': message.zone_id})
        return True

    def set_off(self, trip, sims=()):
        mirror = self.mirror
        self.held, client, ours = None, mirror._client(), mirror.our_sim_id()
        if client is not None:
            mirror.handover.our_sim_id = ours
            mirror.handover.travel(client, trip.zone_id, list(trip.sim_ids) + [s for s in sims if s not in trip.sim_ids],
                                   ours, trip.spawn_object_id)

    def go_over(self, message):
        """Joiner: our player is off to the host's lot. True if our copy goes ahead, and the host brings us over."""
        if self.mirror.role != JOIN:
            return False        # we were, before our player clicked Host Online
        if self.on and self.homeward:
            self.mirror.handover.hold(message)
            return True
        if not self.near(message) or self.save_locked():
            return False
        self.mirror.handover.hold(message)
        self.meet_up('On the way to the other player. One moment while the two games are put together.',
                     message.zone_id, ids(message.sim_ids))
        return True

    def meet_up(self, text='You are both here. One moment while the two games are put together.', zone_id=None, coming=None,
                stay=False):
        """Joiner: both on one lot, or about to be. Everything that is ours goes back into the host's world."""
        mirror = self.mirror
        self.look()
        if self.fetching is not None:       # its loading screen is up
            mirror.handover.hold(self.fetching[1])
        self.landed, self.homeward = False, True
        mirror._pause()
        mirror.tell(text)
        visited = set(self.visited) - self.strange
        message = dict(self.report('back'), zone=zone_id or mirror.zone_id, here=sorted(self.here & self.joiners),
                       coming=None if coming is None else sorted(coming), stay=stay)
        tries = []

        def pack():
            if not self.homeward or self.token != message['token']:
                return      # the game could not save for a while, and our player has gone somewhere else since
            if mirror.building and mirror.handover.stopped is None:     # a held trip can't wait, its loading screen is up
                self.landed, self.homeward, self.waited_for = True, False, True
                mirror.log('our player has just opened build mode, so our copy waits')
                mirror.tell('Close build mode when you are ready, and then the two games are put together.')
                mirror.link.send({'t': 'busy', 'token': self.token})
                return
            try:
                files = mirror.world.pack(visited)
            except OSError as e:        # or this game would stay paused for good
                tries.append(e)
                if len(tries) < TRIES_TO_READ:
                    mirror.log('our copy can\'t be made right now, so it is tried again: %s' % e)
                    mirror.world.save_then(pack)
                    mirror.world.next_try = time.time() + 2
                    return
                bad = mirror.world.unreadable(visited)
                mirror.log('going on without the houses on %s' % sorted(bad))
                try:
                    files = mirror.world.pack(visited - bad)
                except OSError:         # another one this time
                    mirror.world.save_then(pack)
                    mirror.world.next_try = time.time() + 2
                    return
                message['zones'] = [[lot, when] for lot, when in message['zones'] if lot not in bad]
                mirror.tell('What a lot you were on looks like now can\'t be read from this computer\'s disk, so what you changed there '
                            'is left out. Everything else is kept.')
            # they may have built since, while the game could not save
            message.update(money=self.money_out, built=sorted(self.built), last={str(lot): when for lot, when in self.last.items()})
            mirror.handover.owe(message, files, self.whose)
            self.try_backup(files)
            self.reset()
            mirror.handover.pay_back()
            mirror._say_lot()
        mirror.world.save_then(pack)

    def back(self, message, world):
        """Host: the joiner's copy has arrived. 'done' if we have it already, 'later' if we will say so once it is in."""
        fair(message)
        token = message.get('loan')
        if token is not None and token == self.last_token:
            return 'done'
        if type(token) is str and token in self.given_up:
            return 'given up'
        if token is not None and (token == self.merging or self.failed is not None and token == self.failed[0]
                                  and time.time() < self.failed[1]):
            return 'later'
        if token is not None and token == self.stuck and self.other_household():
            return 'later'
        if world is None or self.merging is not None:
            if world is None and token is not None and token == self.stuck:
                self.stuck = self.kept = self.failed = None         # it will not come any more, and nobody could play together until it did
            return 'left out' if world is None else 'later'
        if self.on and self.recorded is None:
            self.remember()     # or we do not know yet what we still wait for
        if self.on and token != self.token and not self.heard and self.waits_for(token):
            self.remember()     # where our player has been since counts as well
            self.mirror.log('this is their time apart from before our game was restarted')
            self.reset()
        if not (self.on and token == self.token) and (self.on or not self.recall(token)):
            token = token if type(token) is str else None
            other_save = self.in_other_save(token)
            if token is None or token not in self.turned_down:       # they offer it again at every new connection
                self.turned_down.add(token)
                self.try_backup(world)
                if other_save:
                    self.mirror.tell('The other player still has some time apart from another save or household of yours. It is added when '
                                     'you open that one while their game is still open.')
            return 'other save' if other_save else 'left out'
        for change in message.get('money') or ():
            self.take_money(*change)
        self.remember()
        self.merging = token
        self.pending = 'merge', message, world
        return 'later'

    def merged(self, token, stays, unnamed, visiting, worked, shared=''):
        """Host: the joiner's copy is in our world, or it could not be put there and the joiner still has it.

        `stays` is for a joiner who is on the lot we are loading, as we are loading it: they need not load it again.
        """
        self.merging, homes = None, self.mirror.homes.note() is not None
        if token != self.tried:
            self.tried, self.tries = token, 0
        over = not worked and self.tries >= len(SECONDS_BETWEEN_TRIES)
        self.stuck = None if worked or over else token
        self.failed = None if worked else (token, float('inf') if over else time.time() + SECONDS_BETWEEN_TRIES[self.tries])
        self.tries = 0 if worked else self.tries + (not over)
        if worked or over:
            self.kept = None
        if over and self.mirror.linked:     # or they would never hear of it, so a new connection is one more chance
            self.given_up.add(token)
        if worked:
            self.last_token = token
            self.forget()
            self.put_in = True
            self.mirror.link.send(dict(stays, t='thanks', loan=token))
            self.news = 'You are playing together again. Save the game to keep what the other player did.' if visiting else \
                        'What the other player did is in your game now. Save the game to keep it.'
            if shared:
                self.news += ' %s spent time with both of you, and they are as the other player left them.' % shared
            return
        self.news = 'The two games still can\'t be put together, so you play on without what the other player did.' + self.where_copy() if over else \
                    'The two games could not be put together yet, so the other player has to wait. Nothing is lost, and it is ' \
                    'tried again by itself. Free up some space if the disk is full.'
        if unnamed and not homes:
            self.pending = 'cancel', {'joiners': unnamed}       # in our own world they may be anywhere
        self.mirror.link.send({'t': 'tell', 'text': 'Your time apart can\'t be added to the other game, so you play on without it.' +
                               self.where_copy(' on the other computer') if over else
                               'Your time apart could not be added to the other game yet, so wait a moment and leave this game '
                               'open. It is tried again by itself.'})

    def reload(self, job, message=None, files=None):
        """Host: load our own lot again, or the one we are on our way to, with the joiner's Sims back in it.

        Only who is arriving is named, because the game puts those at the front of the lot. Whoever is there already
        stays where they stand.
        """
        from housemates.handover import new_token
        mirror, handover = self.mirror, self.mirror.handover
        client, zone_id = mirror._client(), mirror.zone_id
        if client is None:
            return
        trip, message = self.held[1] if self.held is not None else None, message or {}
        in_their_house = bool(self.home) and mirror.world.home_of(self.home) == zone_id
        # they were on this lot when we split up, and were kept from appearing while they were the joiner's
        missing = sorted(sim_id for sim_id in self.joiners if getattr(self.info(sim_id), 'zone_id', None) == zone_id and
                         self.instance_of(sim_id) is None) if self.home and job == 'cancel' and trip is None else []
        if self.home and job == 'cancel' and trip is None and not in_their_house and not missing:
            self.reset()            # they live elsewhere, so there is nobody to bring back here
            mirror._match_lots()
            return
        if trip is not None:
            zone_id = trip.zone_id
        # they were at home all along, so nobody brings them here. The joiner knows better who went out after all
        stayed = ids(message['stayed']) if 'stayed' in message else self.stayed
        sims, next_token = sorted((ids(message.get('joiners')) or self.joiners) - stayed), new_token()
        if job == 'merge':
            message = dict(message, were=sorted(self.joiners), own=sorted(self.own))        # ours, not what they may have sent
            zones = self.new_lots(message, zone_id)
            joiners, there = ids(message.get('joiners')), message.get('zone') == zone_id
            note = self.their_note(joiners)
            visiting = message.get('t') == 'back' and not message.get('stay')
            if message.get('coming') is not None:
                sims, there = sorted(ids(message['coming'])), False
            elif 'here' in message:
                sims = [] if there else sorted(ids(message['here']) - stayed)
            if note is not None and not visiting:
                sims = []           # at home, or wherever they were
            own = mirror.our_sim_id()
            if note is None and own in joiners and own not in sims:
                sims = sorted(set(sims) | {own})        # our player has picked one of theirs on the map, and can't be without them
            stays = {}
            if there and 'here' in message and zone_id in zones:
                stays = {'zone': zone_id, 'keep': next_token}
            for amount, reason in self.money:
                self.pay(amount, reason)
            shared = ', '.join(self.name(self.info(sim_id)) for sim_id in sorted(self.shared & joiners))
            both = ids(message.get('met')) & self.met
            if both:
                mirror.log('SLIP: spent time with both players, keeping ours: %s' % sorted(both))
            mirror.world.merge = functools.partial(
                self.put_together, files, message, ids(message.get('met')) - self.met, zones, visiting, frozenset(self.hosted), zone_id,
                note)
            mirror.world.when_merged = functools.partial(
                self.merged, self.token, stays, sorted(joiners - set(sims) - stayed), visiting, shared=shared)
            mirror.log('putting the two games together')
            self.kept = message, files, self.session or mirror.their_session
        elif self.home and not in_their_house:
            sims = missing
        info, swapped = client.active_sim_info, bool(self.home) and self.home == client.household_id
        self.reset()
        handover.next_token, handover.next_fetch = next_token, 0.0
        if missing and not in_their_house and not swapped:
            mirror.homes.welcome(missing)
        if job == 'merge' and note is not None and visiting and not swapped:       # else they are our player's own now
            mirror.homes.welcome(sims or ids(message.get('here')))       # played from the moment they appear
        if trip is not None:
            self.set_off(trip, sims)
            return
        handover.our_sim_id = info.id if info is not None else None      # or the engine may pick another of ours
        handover.travel(client, zone_id, sims, handover.our_sim_id)

    def new_session(self, session):
        """Host: the joiner restarted their game, so the copy we could not put into our world is only here now."""
        if self.stuck is None or self.kept is None or session == self.kept[2]:
            return
        (message, files, _session), self.stuck, self.kept = self.kept, None, None
        if self.recall(message.get('loan')):
            self.merging = message.get('loan')
            self.pending = 'merge', message, files

    def put_together(self, files, message, met, zones, visiting, hosted, zone_id, note, save):
        """Called with our world as it was just saved. Returns the houses to go with it."""
        self.try_backup(files, save)
        note = self.join(save, files, message, met, zones, hosted, note)
        if visiting and note is not None:
            coming = ids(message['coming'] if message.get('coming') is not None else message.get('here')) & set(note['people'])
            if message.get('sim') in coming:
                self.mirror.their_sim_id = message['sim']       # they may have changed Sims at home
            merge.put_on(save, coming, zone_id)
            if note['home'] != self.mirror.homes.ours:
                merge.welcome(save, self.mirror.homes.ours, note['home'])
        return merge.houses(files, zones)

    def try_backup(self, files, save=None):
        """Every try of the same merge brings the same files, and must not push out the backups of other evenings."""
        what = save is not None, sorted((name, len(data), zlib.crc32(data)) for name, data in files.items())
        if self.backed_up == (what, True):
            return
        self.backed_up = what, False
        try:
            self.keep_backup(files, save)
            self.backed_up = what, True
        except Exception:
            self.mirror.trouble()       # no reason to stop

    def where_copy(self, there=''):
        """For a text. Nobody should look for a copy that could not be made."""
        return ' A copy is in Housemates/apart-backups%s.' % there if self.backed_up is None or self.backed_up[1] else ''

    def keep_backup(self, files, save=None):
        """Both worlds as they were, in case the result is not what the players expected."""
        top = os.path.join(self.mirror.link.folder, BACKUPS)
        folder = os.path.join(top, time.strftime('%Y%m%d-%H%M%S'))
        while os.path.exists(folder):       # two in one second
            folder = os.path.join(top, time.strftime('%Y%m%d-%H%M%S', time.localtime(time.mktime(
                time.strptime(os.path.basename(folder), '%Y%m%d-%H%M%S')) + 1)))
        os.makedirs(folder)
        ours = [('host-save', save.SerializeToString())] if save is not None else []
        for name, data in ours + [('joiner-' + n, d) for n, d in files.items()]:
            try:
                with open(os.path.join(folder, name), 'wb') as f:
                    f.write(data)
            except OSError:
                remove_backup(folder)       # half of it is no use to anybody, and would push out a good one
                raise
        for old in sorted(name for name in os.listdir(top) if BACKUP_NAME.match(name))[:-BACKUPS_KEPT]:
            remove_backup(os.path.join(top, old))
