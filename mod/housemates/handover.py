"""Leaving the lot together, and lending the joiner the world.

Only the host's game runs the Sims, but there are things a game can only do with a world of its own:
load a lot, open Create a Sim, move walls. For those the host sends a copy of its world (world.py).

  Joiner turns up    world + 'go'; the joiner loads our lot from it; then the picture starts
  Host travels       world + 'go' as soon as the host's game says where to and who with; both load the new lot
  Joiner travels     their own screen makes the trip on its own, so it asks the host to come: 'want'
  One without        whoever leaves without the other player's Sim goes alone, see apart.py
  the other
  Host moved walls   world + 'go'; the joiner loads the same lot again
  Joiner builds or   the host waits; world + 'go'; the joiner works on that copy;
  uses Create a Sim  world + 'back'; the host loads what came back

Every copy has a name, its token. The picture only starts once both games were loaded from the same copy,
so the joiner's screen always has the right walls, faces and clothes.
"""
import binascii
import functools
import hashlib
import os
import re
import time
import zlib

from housemates.apart import TRIES_TO_READ, Locked, ids, pause_after
from housemates.world import HOUSE_FILE, SAVE

PIECE = 128 * 1024      # small, so that the other game hears something every few seconds on a slow connection too
LARGEST_WORLD = 200 * 1024 * 1024
MOST_FILES = 5000           # in a world: one for each lot that was ever played, and the save
KEPT_FOR_EACH = 10          # so many copies for each host, because every one is as big as a save
SECONDS_TO_BE_LOCKED = 4.0  # an autosave or a moment's lock is nothing to talk about
SECONDS_BETWEEN_FETCHES = 60.0
SECONDS_TO_LEAVE = 20.0
SECONDS_TO_OPEN_CAS = 30.0      # from the click on it to the loading screen
SECONDS_TO_SETTLE = 3.0
SECONDS_TO_SAY_SO = 4.0     # the house usually comes in one or two, and then this would only be read when it is long over
SECONDS_TO_BE_BROUGHT = 45.0
SECONDS_TO_LOAD = 105.0             # so much longer, if the other game is in a loading screen
SECONDS_WITHOUT_ROOM = 60.0
UNSAFE = ('Your own autosaves could not be put in a safe place, so the other world is not opened. It is tried again in a minute. If that keeps '
          'happening, this computer\'s disk may be full, or another program has the files open.')
SECONDS_TO_BE_PATIENT = 60.0    # with a host who doesn't get ready. After that our player hears what else they can do
SECONDS_TO_INSIST = 10.0
SECONDS_TO_BE_FOLLOWED = 40.0
SECONDS_BETWEEN_PAYBACKS = 20.0
SECONDS_BETWEEN_PIECES = 10.0       # any longer, and the rest is not coming
TIMES_TO_ASK_AGAIN = 2
# The only orders to its own screen that a joiner takes from the host.
LEFT_EARLY = 'You left while the two games were being put together. If you moved house or changed how a Sim looks just now, do it ' \
             'again once you see the other player\'s game, because that was too late to be kept.'
TAKEN_ALONG = 'The other player took you along on this trip.'
CREATE_A_SIM = re.compile(r'sims\.exit2cas\w*( [\w:.-]+)*\Z')     # one of the arguments can be OutfitCategory.EVERYDAY


def new_token():
    return binascii.hexlify(os.urandom(8)).decode()


class Handover(object):
    def __init__(self, mirror, world):
        self.mirror, self.world = mirror, world
        self.token = None           # the copy of the world this lot was loaded from
        self.next_token = None      # ... and the lot we are on our way to
        self.going = 0.0            # when we told our own screen to leave this lot
        self.told_too_big = False
        self.incoming = None        # the world now arriving: its [(name, size)] and what we have of it
        self.last_piece = 0.0       # ... and when the last bit of it came
        self.arrived = None         # the last one to arrive whole: {name: bytes}
        self.damaged = False        # ... or it arrived, but not as it was sent
        # host
        self.split_next = None      # the joiner's Sim is walking off alone: splits the players up
        self.took = None            # host: who started the trip we are on, if both players' Sims go
        self.there = None           # what to tell our player on the next lot, because the loading screen would swallow it
        self.map_of = None, 0       # host: who had the map open last to go somewhere, and on which visit
        self.trip = None            # between two lots, with the joiner to follow: (the old lot, their Sim if he was there)
        self.loan = None            # the copy the joiner is working on. Ours waits for it
        self.lend_later = None      # what the joiner wants to do as soon as our player is done building
        self.early = None           # a copy that came back before our own game was there
        self.asked_again = 0        # how often what they sent back arrived damaged
        self.loan_visit = None      # ... and the lot they were on when we lent it
        self.unsure = False         # the connection dropped since, so it may never have reached them
        self.last_loan = None       # the last one we got back
        self.insisted = 0.0         # when our player last pressed play while waiting
        self.fetch_again = None     # the try that waits for a file in use, if any
        self.fetched_visit = None   # the loading of a lot by the joiner that we have told to end
        self.fetch_since = 0.0      # when we wanted our world to be saved for that
        self.told_locked = False    # ... the one for which both know that the game can't save right now
        self.next_fetch = 0.0
        # joiner
        self.errand = None          # the 'go' we are carrying out on a copy we were lent
        self.next_go = None         # a 'go' that arrived while a lot was loading
        self.as_it_is = False       # ... it only waits because the lot has just loaded
        self.landing = None         # ... or that has to wait until we have made an ordinary trip first: from when it may go on
        self.switching = None       # the household switch we asked the game for: (message, world)
        self.put_off = None         # an order that came while we had time apart to hand back: (message, its world)
        self.owed = None            # what we brought back, until the host says it is part of their world
        self.host = None            # joiner: whose game we are connected to, if we know
        self.owed_to = self.lender = None           # ... whom that is for, and who gave us what we are changing for them
        self.elsewhere = mirror.elsewhere           # ... and what other hosts have not got yet, or this one for another save
        self.offered = set()        # ... of which these were tried since we are connected
        self.paid_at = 0.0          # when we last sent it
        self.untouched = False      # ... and our lot is still as it was then
        self.declined = None        # the last time apart we could not get away for
        self.our_sim_id = None      # the Sim our player had before we were sent here
        self.stopped = None         # our player's trip that we held back, and until when. Its loading screen is up
        self.unheard = False        # the same may be true for one that the host never heard of
        self.no_room = 0.0          # our disk was full, so the host need not send us anything before this
        self.next_unshown = self.unshown = False        # our own trip went on, so we may be on the host's lot without seeing them. Nothing counts
        self.waiting_since = 0.0    # ... and our player first pressed play then
        self.not_loaded = None      # the 'go' whose world could not be loaded, so what we are loading is our old one
        self.asked_to_build = False
        self.dressed = None         # host: who played where when our player opened Create a Sim: (time, household, lot, Sim)
        self.swap_back = None       # host: from when to go back to that household: (time, household, lot, Sim)
        self.ordered = 0.0          # host: when we last sent the joiner into a loading screen
        self.say_ready = 0.0        # joiner: when to say that the house is on its way
        self.putting_in = False     # host: this lot loads anew with what the joiner has built
        self.wandering = 0.0        # when our player left for another lot without the host
        world.when_loading = self.lot_loading

    @property
    def link(self):
        return self.mirror.link

    # --- sending a world and receiving one -------------------------------------
    def send_world(self, files):
        size = sum(map(len, files.values()))
        if (size > LARGEST_WORLD or len(files) > MOST_FILES) and not self.told_too_big:
            self.told_too_big = True
            text = 'This save is too big for Housemates: %d MB, and %d is the most. So the two of you can\'t travel or play apart with it.' % (
                size >> 20, LARGEST_WORLD >> 20)
            self.mirror.tell(text)
            self.link.send({'t': 'tell', 'text': text})
        packed = {name: zlib.compress(data, 1) for name, data in files.items()}     # a quarter of the size, in 15 ms
        self.link.send({'t': 'world', 'files': [[name, len(packed[name]), hashlib.sha256(data).hexdigest()]
                                                 for name, data in files.items()]})
        for data in packed.values():
            for at in range(0, len(data), PIECE):
                self.link.send_piece(data[at:at + PIECE])

    def world_coming(self, message):
        self.incoming, self.arrived, self.damaged = None, None, True
        files = message.get('files')
        if not isinstance(files, list) or len(files) > MOST_FILES or not all(isinstance(one, list) and len(one) == 3 for one in files):
            raise ValueError('strange world: %.200r' % (files,))
        files = [tuple(one) for one in files]
        for name, size, digest in files:
            if type(name) is not str or not (name == SAVE or HOUSE_FILE.match(name)) or \
                    type(size) is not int or size <= 0 or type(digest) is not str:
                raise ValueError('strange world: %.200r' % (files,))
        if len({name for name, _size, _digest in files}) != len(files) or \
                not 0 < sum(size for _name, size, _digest in files) <= LARGEST_WORLD:
            raise ValueError('strange world: %.200r' % (files,))
        self.incoming, self.last_piece = (files, bytearray(), sum(size for _name, size, _digest in files)), time.time()

    def arriving_now(self, now):
        return self.incoming is not None and now - self.last_piece < SECONDS_BETWEEN_PIECES

    def piece(self, data):
        if self.incoming is None:
            return
        self.last_piece = time.time()
        files, have, size_of_all = self.incoming
        have += data
        if len(have) >= size_of_all:
            world, self.incoming, at, room = {}, None, 0, LARGEST_WORLD
            for name, size, digest in files:
                try:
                    world[name] = zlib.decompressobj().decompress(bytes(have[at:at + size]), max(1, room))
                except zlib.error:
                    world[name] = b''
                at, room = at + size, room - len(world[name])
                if hashlib.sha256(world[name]).hexdigest() != digest:
                    self.mirror.log('%s did not arrive as it was sent' % name)
                    return
            self.arrived, self.damaged = world, False

    def take(self, household_id=None):
        """The world that arrived, if it is one we can use."""
        world, self.arrived = self.arrived, None
        client = self.mirror._client()
        if world is not None and client is not None and not self.world.sound(world, household_id or client.household_id):
            world, self.damaged = None, True
        return world

    def take_any(self):
        """Host: the same for a time apart from another save. Our household need not be in there, because it is not for this one."""
        world, self.arrived = self.arrived, None
        if world is not None and not self.world.sound(world, None):
            world, self.damaged = None, True
        return world

    # --- both: leaving and arriving ----------------------------------------------
    def travel(self, client, zone_id, sim_ids=(), active_sim_id=None, spawn_object_id=0):
        """Have our own screen load a lot. Sims not named stay wherever the save has them."""
        from protocolbuffers import InteractionOps_pb2
        message = InteractionOps_pb2.TravelSimsToZone()
        message.zone_id = zone_id
        message.sim_ids.extend(sim_ids)
        if active_sim_id:
            message.active_sim_id = active_sim_id
        if spawn_object_id:
            message.spawn_object_id = spawn_object_id
        self.going = time.time()
        self.mirror._send(client.id, self.mirror.ids['travel'], message.SerializeToString())

    def left(self):
        """Our lot is closing, on our orders or because the player went somewhere."""
        import services
        mirror = self.mirror
        if mirror.linked and mirror.fits and mirror.role == 'host' and self.next_token is None and not mirror.apart.on and \
                mirror.apart.stuck is None:
            info = services.sim_info_manager().get(mirror.their_sim_id) if mirror.their_sim_id else None
            theirs = info.id if info is not None and info.is_instanced() else None
            present = {sim.id for sim in services.sim_info_manager().instanced_sims_gen()}
            house = {member.id for member in services.active_household() or ()}
            self.trip = mirror.zone_id, theirs, present, house
        if mirror.role == 'join' and not self.going:
            if mirror.frozen:
                self.wandering = time.time()
            elif self.errand is not None and self.errand.get('what') == 'build':
                self.give_up()
            elif self.errand is None and not mirror.apart.on and self.untouched:
                mirror.apart.news = LEFT_EARLY      # our copy is with the host already. No script runs on the map or in CAS
        if self.loan:
            self.link.send({'t': 'tell', 'text': 'The other player went to another lot, so what you were changing is left out.'})
            self.last_loan = self.loan      # that was the reason, so they need no other one when it comes back
        self.going, self.loan, self.lend_later, self.untouched = 0.0, None, None, False
        self.switching = self.stopped = self.swap_back = None
        if self.dressed is not None and time.time() - self.dressed[0] > SECONDS_TO_OPEN_CAS:
            self.dressed = None         # it never opened, and now our player goes somewhere on their own
        self.unheard = False
        self.unshown, self.next_unshown, self.waiting_since = self.next_unshown, False, 0.0
        if self.fetch_again is not None:
            self.fetch_again = self.fetched_visit = None    # the next lot sends its own
        mirror.apart.left()

    def arriving(self, sim_ids):
        """The next lot is loading and these Sims are travelling to it. Returns who really is."""
        import services
        mirror, zone_id, sim_ids = self.mirror, services.current_zone_id(), list(sim_ids)
        if self.wandering:
            self.link.send({'t': 'want', 'what': 'travel', 'zone': zone_id, 'sims': sim_ids})
        elif self.trip is not None and mirror.linked:
            (old_zone_id, their_sim_id, present, house), self.trip = self.trip, None
            if their_sim_id and their_sim_id not in sim_ids and zone_id != old_zone_id:
                mirror.apart.stay_behind(old_zone_id, present, house, ids(sim_ids))
                return sim_ids
            self.next_token = new_token()
            self.send_off('travel', [old_zone_id, zone_id], self.next_token, sims=sim_ids, taken=self.took == 'host')
            self.took = None
        return sim_ids

    def main_menu(self):
        """Whatever is loaded from here is not part of the trip."""
        self.mirror.log('at the main menu')
        self.mirror.evenings += 1
        if self.mirror.abroad:
            self.mirror.abroad = False
            self.mirror.autosaves.put_back(sure=False)      # set aside when the lot closed. What comes now is our player's own
        if self.mirror.choice is not None:
            self.mirror.choice.at_menu = True
        if self.mirror.apart.news == LEFT_EARLY:
            self.mirror.apart.news = None
        if self.mirror.linked and self.mirror.role != 'alone':
            self.link.send({'t': 'bye'})        # nothing here says so by itself, because the helper stays connected
            self.mirror.linked = self.mirror.streaming = False
            self.mirror.their_lot = None
        self.trip, self.wandering, self.next_token = None, 0.0, None
        self.split_next, self.our_sim_id = None, None
        self.next_fetch, self.fetched_visit = 0.0, None
        self.as_it_is = False
        self.next_go = self.landing = self.stopped = self.not_loaded = self.early = self.put_off = None
        self.dressed = self.swap_back = None
        self.give_up()          # what we were lent is not in the save our player opens next
        self.mirror.apart.drop()
        self.mirror.apart.debt, self.mirror.apart.noted, self.mirror.apart.unwritten = 0, None, None     # that is of this save
        self.world.forget()
        self.world.unrestored = {}      # those belong to the save we just left
        self.world.current = None
        self.mirror.saving.left()
        self.mirror.homes.visiting = frozenset()

    def on_lot(self):
        """A lot has loaded. True if there is something to do here before the host's picture."""
        if self.trip is not None and self.trip[1] and self.mirror.linked:
            self.arriving(())       # our player took over a Sim who was here already, so nobody travelled
        self.mirror.autosaves.landed()
        self.world.landed()
        if self.there is not None:
            self.mirror.apart.news, self.there = self.mirror.apart.news or self.there, None
        self.token, self.next_token, self.trip, self.putting_in = self.next_token or new_token(), None, None, False
        client, sim_id, self.our_sim_id = self.mirror._client(), self.our_sim_id, None
        if sim_id and client is not None:
            client.set_active_sim_by_id(sim_id)     # the engine puts the player back in the save's last Sim
        if self.back_in_wrong_house(client):
            return True
        if self.mirror.role == 'host' and not self.mirror.apart.on:
            self.mirror.homes.settle()
        if self.not_loaded is not None:
            waiting, self.next_go, self.landing = self.next_go, None, None
            self.stay_with_ours()
            self.answer(waiting)        # it came while this lot was loading, and its world has gone the same way
            return False
        if self.next_go is not None:
            if self.landing is not None:
                self.landing = time.time() + SECONDS_TO_SETTLE
                return True
            if self.mirror.apart.on:
                self.mirror.apart.arrived()     # what we did until now has to be handed back first, see go
            # It came while this lot was loading. In the moment a lot is there the game may not leave it again: seen once, with a
            # loading screen that did not end
            self.landing, self.as_it_is = time.time() + SECONDS_TO_SETTLE, True
            return True
        if self.mirror.apart.on:
            self.mirror.apart.arrived()
            return True
        if self.errand is not None and self.errand.get('what') == 'build':
            self.link.send({'t': 'landed'})
            self.mirror.tell('This is your copy of the house, so open build mode and change what you like. '
                             'It goes back to the other player when you close build mode.')
            return True
        return False

    def dress(self):
        """Host: our player opens Create a Sim. For a Sim of the other player's household, the game comes back as that household."""
        client = self.mirror._client()
        if self.mirror.role == 'host' and client is not None and self.mirror.zone_id is not None:
            self.dressed = time.time(), client.household_id, self.mirror.zone_id, self.mirror.our_sim_id()

    def back_in_wrong_house(self, client):
        """Host: whether that has just happened. It isn't the player's wish to swap households, so go back to theirs."""
        dressed, self.dressed = self.dressed, None
        if dressed is None or client is None or client.household_id == dressed[1] or not self.mirror.homes.both_play(dressed[1], client.household_id):
            return False
        self.mirror.log('back from Create a Sim as household %s, so on to ours: %s' % (client.household_id, dressed[1]))
        self.swap_back = (time.time() + SECONDS_TO_SETTLE,) + dressed[1:]
        return True

    def go_home(self, now):
        client = self.mirror._client()
        if self.swap_back is None or now < self.swap_back[0] or self.mirror.zone_id is None or client is None:
            return
        (_when, household_id, zone_id, sim_id), self.swap_back = self.swap_back, None
        self.mirror.tell('Create a Sim is saved. One more loading screen, back to your own household.')
        self.going, self.our_sim_id = time.time(), sim_id
        self.mirror.homes.switch(client, household_id, zone_id, sim_id)

    def tick(self, now):
        self.tell_locked(now)
        self.go_home(now)
        if self.say_ready and now > self.say_ready:
            self.say_ready = 0.0
            if self.asked_to_build and not self.going and self.mirror.zone_id is not None:
                self.mirror.tell('Getting the house ready for you to build. There is a short loading screen first.')
        if self.split_next is not None and self.mirror.zone_id is not None:
            split, self.split_next = self.split_next, None
            split()
            self.stay_here()
        if self.early is not None and self.mirror.zone_id is not None and not self.too_early():
            (message, self.arrived, self.damaged), self.early = self.early, None
            self.back(message)
        if self.landing and now > self.landing and not self.going and self.mirror.zone_id is not None:
            message, self.next_go, self.landing, as_it_is, self.as_it_is = self.next_go, None, None, self.as_it_is, False
            self.go(message if as_it_is else dict(message, trip=False))
        if self.going and now - self.going > SECONDS_TO_LEAVE:
            self.mirror.log('the game never left the lot')
            self.going, self.next_token = 0.0, None
            waiting, self.next_go, self.landing = self.next_go, None, None
            if self.switching is not None:
                self.answer(waiting)
                (message, world), self.switching = self.switching, None
                self.world.parcel = None
                self.trip_first(message, world)
                return
            self.world.parcel, self.world.when_saved = None, []
            self.world.swap_done(False)
            self.not_loaded = None
            if self.world.merge is not None:
                merged, self.world.merge, self.world.when_merged = self.world.when_merged, None, None
                if merged is not None:
                    merged(False)
            self.give_up()
            if self.mirror.apart.on and not self.mirror.apart.landed and self.mirror.role == 'join':
                self.decline(self.mirror.apart.token)
                self.mirror.apart.reset()
            self.answer(waiting)        # last, because it is the newest
            self.mirror.visits += 1
            self.mirror._say_lot()
            if self.mirror.role == 'host' and self.mirror.zone_id is not None and not self.mirror.apart.on:
                self.mirror.homes.settle()
                self.mirror._match_lots()       # play on as whoever we are now
        if self.stopped is not None and now > self.stopped[0] + (
                SECONDS_TO_LOAD if self.mirror.their_away and self.mirror.linked else 0) and not self.going and not self.arriving_now(now) and \
                self.mirror.zone_id is not None:
            (_until, trip), self.stopped = self.stopped, None
            self.mirror.log('nobody came for us, so our own trip goes on')
            self.next_unshown = not self.mirror.apart.on
            self.go_on(trip)
        if self.wandering and now - self.wandering > SECONDS_TO_BE_FOLLOWED and self.mirror.zone_id is not None:
            self.wandering = 0.0
            self.mirror._say_lot()

    def allowed_speed(self, speed):
        """This game's clock stands still while the joiner has the world."""
        from clock import ClockSpeedMode
        if self.unshown and speed != ClockSpeedMode.PAUSED and self.mirror.linked and self.mirror.role == 'join' and \
                not self.mirror.frozen and not self.mirror.apart.on:
            now = time.time()
            self.waiting_since = self.waiting_since or now
            text = 'One moment: the other player is not ready yet, and nothing you do before that would count.'
            if now - self.waiting_since > SECONDS_TO_BE_PATIENT:
                text += ' If this doesn\'t end, the other player saves first. Then both go to the main menu, and use Host Online and ' \
                        'Join Game again.'
            self.mirror.tell(text)
            return ClockSpeedMode.PAUSED
        if speed == ClockSpeedMode.PAUSED or not (
                self.errand or self.loan or self.mirror.apart.held or self.mirror.apart.homeward and self.mirror.linked):
            return speed
        if self.loan:
            waited = time.time() - self.insisted
            if not self.mirror.linked or 0.5 < waited < SECONDS_TO_INSIST:
                self.mirror.log('playing on without the copy the joiner has')
                self.loan = None
                self.link.send({'t': 'tell', 'text': 'The other player plays on without waiting, so what you change now is left '
                                                     'out. Close build mode or Create a Sim to come back.'})
                return speed
            if waited >= SECONDS_TO_INSIST:
                self.insisted = time.time()
                self.mirror.tell('The other player is not done yet. Press play again to go on without their changes.')
        return ClockSpeedMode.PAUSED

    # --- host ------------------------------------------------------------------
    def send_off(self, what, zone_ids, token, edit=None, **more):
        """Our world, and what the joiner is to do with it, on the last of these lots."""
        mirror = self.mirror
        mirror.homes.note()         # so we know our own household, if there is one to ask about right now
        self.fetched_visit = (mirror.their_lot or {}).get('visit')
        try:
            files = self.world.pack(zone_ids, edit)
        except OSError as e:
            raise Locked(*e.args)       # nothing has gone out yet, so whoever asked can try again
        self.send_world(files)
        more.setdefault('household', mirror.homes.joins_as())
        self.link.send(dict(more, t='go', what=what, zone=zone_ids[-1], token=token,
                            active=mirror.their_sim_id))
        self.ordered = time.time() if what != 'cas' else 0.0        # in Create a Sim they may stay as long as they like
        mirror.log('sent the joiner our world: %s' % what)

    def split_later(self, zone_id, going, trip=False, work=False):
        self.split_next = functools.partial(self.mirror.apart.split, zone_id, sorted(going), trip, work)

    def stay_here(self):
        """The joiner's Sim goes on a trip from the lot we are on. Our game has got ready to leave as well: it stopped the clock,
        and only the next lot would start it again."""
        import services
        from clock import GameSpeedChangeSource
        manager = services.get_zone_situation_manager()
        if manager is None:
            return
        manager._departing_situation_seed = None
        if getattr(manager, '_pause_handle', None) is not None:
            self.mirror._clock().remove_request(manager._pause_handle, source=GameSpeedChangeSource.SITUATION,
                                                reason='Housemates: we stay', immediate=True)
            manager._pause_handle = None

    def leaving(self, client, message):
        """The game itself is sending Sims to another lot. True if our screen goes there too.

        Only who was picked goes. If that is the joiner's Sim and not ours, the players split up.
        """
        import services
        mirror, going = self.mirror, set(message.sim_ids)
        ours, theirs = mirror.our_sim_id(), mirror.their_sim_id
        if theirs in going and ours not in going and message.zone_id != mirror.zone_id and mirror.their_lot is not None:
            # not right now: the game is still busy with the Sim who is leaving
            self.split_later(message.zone_id, going, True)
            return False
        if ours not in going and theirs not in going:       # neither player's Sim, so the players follow
            for sim_id in filter(None, (ours, theirs)):
                info = services.sim_info_manager().get(sim_id)
                if info is not None and info.is_instanced():
                    message.sim_ids.append(sim_id)
        self.took = self.there = None
        if ours in message.sim_ids and theirs in message.sim_ids:
            # mostly nobody's action is running by now, so the last one who had the map open on this lot has picked the place
            chose = self.map_of[0] if self.map_of[1] == mirror.visits else None
            self.took = mirror._target or mirror._player_of(mirror._running_sim_id()) or chose
            mirror.log('a trip together, and %s started it' % self.took)
            if self.took == 'join':
                self.there = TAKEN_ALONG
        if ours and not message.active_sim_id:
            message.active_sim_id = ours
        self.our_sim_id = ours      # the engine puts the player back in the save's last Sim
        return True

    def wanted(self, message):
        """The joiner's player wants something only we can give."""
        import services
        mirror, client = self.mirror, self.mirror._client()
        if message.get('what') == 'build':
            self.lend('build')
            return
        if message.get('what') == 'no build':
            self.lend_later = None
            return
        zone_id, sim_ids = message.get('zone'), message.get('sims')
        if message.get('what') != 'travel' or client is None or mirror.zone_id is None:
            return
        if not isinstance(zone_id, int) or not isinstance(sim_ids, list) or self.loan or self.going or \
                services.get_persistence_service().get_zone_proto_buff(zone_id) is None:
            return
        ours = mirror.our_sim_id()
        if ours not in sim_ids and zone_id != mirror.zone_id:
            mirror.apart.split(zone_id, sim_ids)
            return
        sims = services.sim_info_manager()
        going = [sim_id for sim_id in sim_ids + [ours, mirror.their_sim_id] if sim_id and sims.get(sim_id) is not None]
        mirror.log('following the joiner to lot %d' % zone_id)
        mirror.tell('The other player is travelling, so you are going along.')
        self.our_sim_id = ours
        self.travel(client, zone_id, sorted(set(going)), ours)

    def fetch(self, saved=False):
        """Have the joiner load our lot from a fresh copy of our world. False if that was tried a moment ago."""
        if time.time() < self.next_fetch:
            return False
        self.next_fetch, self.fetch_again = time.time() + SECONDS_BETWEEN_FETCHES, None
        self.mirror.streaming = False
        self.fetched_visit = (self.mirror.their_lot or {}).get('visit')
        if saved:
            self._fetch()
        elif self._fetch not in self.world.waiting:     # or it would be sent twice
            self.fetch_since = time.time()
            self.world.save_then(self._fetch)
        return True

    def _fetch(self, tries=1):
        self.fetch_again = None
        if self.mirror.zone_id is None or self.mirror.apart.on:
            return
        try:
            self.send_off('fetch', [self.mirror.zone_id], self.token)
        except Locked as e:         # or they would wait for good, because we take them for being on their way
            self.mirror.log('our lot can\'t be sent right now, so it is tried again: %s' % e)
            again = self.fetch_again = object()
            self.world.save_then(lambda: self._fetch(tries + 1) if self.fetch_again is again else None)
            self.world.next_try = time.time() + pause_after(tries)

    def tell_locked(self, now):
        """Host: the joiner waits for our world, but the game doesn't save while a burglar or a fire is there. That can take long, and
        when the game is paused it never ends."""
        if self._fetch not in self.world.waiting or now < self.fetch_since + SECONDS_TO_BE_LOCKED or not self.mirror.linked or \
                self.told_locked == (self.fetched_visit,) or not self.mirror.apart.save_locked():
            return
        self.told_locked = (self.fetched_visit,)
        self.mirror.tell('The other player is waiting to join you. That works as soon as the game can save again. Something keeps it from that '
                         'right now, such as a burglar, a fire or somebody who collects unpaid bills. Press play until it is over.')
        self.link.send({'t': 'tell', 'text': 'The host\'s game can\'t send you their lot yet, because something is going on there, such as a '
                                             'burglar or a fire. You join them by yourself as soon as it is over.'})

    def lend(self, what, **more):
        """Let the joiner work on a copy of our world. Ours waits until it comes back."""
        mirror = self.mirror
        if self.loan or self.going or mirror.zone_id is None or mirror.apart.on or mirror.apart.pending:
            return
        if mirror.apart.save_locked():      # and it could not end while we wait
            self.link.send({'t': 'tell', 'text': 'That does not work right now, because something is going on that keeps the game '
                                                 'from saving, such as a fire. Try again when it is over.'})
            return
        if mirror.building:
            self.lend_later = functools.partial(self.lend, what, **more)
            mirror.tell('The other player wants to change the house too. It is their turn when you close build mode.')
            self.link.send({'t': 'tell', 'text': 'The other player is building right now. It is your turn when they are done.'})
            return
        self.loan, self.loan_visit, self.unsure = new_token(), (mirror.their_lot or {}).get('visit'), False
        mirror._pause()
        mirror.tell('The other player is %s. The game waits here until they are done.' % (
            'in Create a Sim' if what == 'cas' else 'building'))
        token, zone_id = self.loan, mirror.zone_id

        def go(tries=1):
            if self.loan == token:
                try:
                    self.send_off(what, [zone_id], token, **more)
                except Locked as e:
                    if tries < TRIES_TO_READ:
                        mirror.log('the house can\'t be lent right now, so it is tried again: %s' % e)
                        self.world.save_then(functools.partial(go, tries + 1))
                        self.world.next_try = time.time() + 2
                        return
                    self.loan = None
                    text = 'This house can\'t be read from the host\'s disk right now, so the second player can\'t change anything. Try ' \
                           'again later.'
                    mirror.tell(text)
                    self.link.send({'t': 'tell', 'text': text})
            elif tries == 1:
                self.link.send({'t': 'tell', 'text': 'The other player played on before you could start, so nothing can be changed '
                                                     'right now. Try again in a moment.'})
        self.world.save_then(go)

    def lot_said(self, visit):
        """The joiner is on a lot and ready for the picture, so whatever we lent them is no longer in use."""
        if self.loan and (self.unsure or visit != self.loan_visit):
            self.mirror.log('the joiner no longer has the copy we lent')
            self.loan = None

    def too_early(self):
        """Host: our first lot is still loading, so nobody can say whose a copy is. Or a split is just being called off."""
        apart = self.mirror.apart
        return apart.household_id() is None or apart.pending is not None and apart.pending[0] == 'cancel'

    def back(self, message):
        """The joiner is done. Load what they made of our world."""
        mirror, loan = self.mirror, message.get('loan')
        if message.get('what') == 'apart' and self.too_early():
            self.early, self.arrived = (message, self.arrived, self.damaged), None
            return
        self.damaged = self.damaged and message.get('world') is True
        if message.get('world') is False:
            self.arrived = None         # whatever is here still belongs to something before this
        world = self.take_any() if message.get('what') == 'apart' and mirror.apart.in_other_save(loan) else self.take()
        if self.damaged and self.asked_again < TIMES_TO_ASK_AGAIN:
            self.damaged, self.asked_again = False, self.asked_again + 1
            mirror.log('asking for the copy again')
            self.link.send({'t': 'again', 'loan': loan})
            return
        self.damaged, self.asked_again = False, 0
        if message.get('what') == 'apart':
            state = mirror.apart.back(message, world)
            if state == 'left out':
                self.link.send({'t': 'tell', 'text': 'Your time apart does not fit the game that is open on the other '
                                                     'computer, so it was left out.' + mirror.apart.where_copy(' there')})
            elif state == 'other save' and not message.get('put by'):
                self.link.send({'t': 'tell', 'text': 'Your time apart belongs to another save than the one that is open on the other '
                                                     'computer, so it is not in this one.'})
            if state != 'later':
                self.link.send({'t': 'thanks', 'loan': loan, 'left_out': state in ('left out', 'given up', 'other save'),
                                'other_save': state == 'other save'})
            return
        if not self.loan or loan != self.loan:
            self.link.send({'t': 'thanks', 'loan': loan})
            if loan != self.last_loan:
                self.link.send({'t': 'tell',
                                'text': 'The other player had already played on, so your changes were left out.'})
            return
        self.last_loan, self.loan = self.loan, None
        client = mirror._client()
        if world is None or client is None or mirror.zone_id is None:
            self.link.send({'t': 'thanks', 'loan': loan})
            mirror.log('nothing came back')
            if message.get('world') is True:
                self.link.send({'t': 'tell', 'text': 'Your changes arrived damaged, so the house stays as it was.'})
            mirror._match_lots()
            return
        self.world.parcel, self.next_token = world, loan
        self.world.when_swapped = functools.partial(self.brought_in, loan, world)
        self.world.before_swap = mirror.apart.try_backup
        info = client.active_sim_info
        mirror.log('loading what the joiner sent back')
        self.putting_in = True
        self.travel(client, mirror.zone_id, (), info.id if info is not None else None)

    def brought_in(self, loan, world, worked):
        """Host: what the joiner built is in our world, or could not be put there."""
        self.link.send({'t': 'thanks', 'loan': loan})
        if worked:
            return
        self.next_token = None      # so the joiner's screen gets the house as it is here
        self.mirror.apart.try_backup(world)
        text = 'What the second player changed could not be loaded, so the house stays as it was. Is the host\'s disk full?' + \
               self.mirror.apart.where_copy(' on that computer')
        self.mirror.apart.news = text
        self.link.send({'t': 'tell', 'text': text})

    def host_built(self):
        """We closed build mode and our lot is written down. If walls or floors moved, the joiner has to load it again."""
        mirror = self.mirror
        walls = self.world.walls(mirror.zone_id) if mirror.zone_id is not None else mirror.walls
        if walls == mirror.walls and walls is not False:    # if nobody can tell, a loading screen too many is better than old walls
            return
        mirror.walls, self.token, self.next_fetch = walls, new_token(), 0.0
        mirror.log('the walls changed')
        if self.loan:
            return      # the joiner's copy is made from this same save, and we load it when they are done
        if mirror.streaming:
            mirror._pause()
            self.fetch(saved=True)

    # --- joiner ----------------------------------------------------------------
    def decline(self, token):
        """We could not get away, so the host takes that time apart back. Said again after a dropout, or it would wait for ever."""
        self.declined = token
        self.link.send({'t': 'stay', 'token': token})

    def answer(self, waiting):
        """An order that waited, and that we can't follow any more."""
        what = waiting.get('what') if waiting is not None else None
        if what == 'apart':
            self.decline(waiting.get('token'))
        elif what in ('cas', 'build'):
            self.link.send({'t': 'back', 'loan': waiting.get('token')})

    def refuse(self, message, why='without a world', text='The other game\'s world did not arrive in one piece. Try that again.'):
        """The host's world did not arrive in one piece, or can't be opened now, so stay where we are and say so."""
        what = message.get('what')
        self.mirror.log('told to go (%s) %s' % (what, why))
        self.damaged, self.asked_to_build, self.wandering = False, False, 0.0
        self.mirror.tell(text)
        if what == 'apart':
            self.decline(message.get('token'))
        elif what in ('cas', 'build'):
            self.link.send({'t': 'back', 'loan': message.get('token')})
        self.mirror.visits += 1     # so the host takes this for a new answer
        self.mirror._say_lot()

    def go(self, message):
        if any(message.get(key) is not None and type(message[key]) is not int for key in ('zone', 'household', 'active')) or \
                not isinstance(message.get('sims') or [], list) or any(type(sim_id) is not int for sim_id in message.get('sims') or ()):
            self.mirror.log('strange order: %.200r' % (message,))      # half of it done would leave us between two lots
            self.arrived = None
            return
        import sims4.commands
        mirror = self.mirror
        client = mirror._client()
        if mirror.zone_id is None or client is None or self.going:
            self.next_go = message
            return
        if self.as_it_is and self.landing and time.time() < self.landing:
            self.next_go = message      # the lot has only just loaded, so this one waits in place of the older one
            return
        self.next_go = self.landing = None      # an older order that still waited
        self.as_it_is = False
        if mirror.apart.on and mirror.apart.landed and message.get('token') != mirror.apart.token:
            self.put_off, self.arrived = (message, self.arrived), None
            mirror.log('told to go (%s) while our time apart is not handed back yet' % message.get('what'))
            mirror.apart.lost_host()
            return
        household_id, what = message.get('household') or client.household_id, message.get('what')
        if message.get('active') is None and household_id == client.household_id and mirror.our_sim_id() is not None and (
                what != 'apart' or mirror.our_sim_id() in ids(message.get('joiners'))):
            message = dict(message, active=mirror.our_sim_id())     # the host has not heard yet whom we play, and would get us their Sim
        world = self.take(household_id)
        if world is None:
            self.refuse(message)
            return
        if what != 'cas' and household_id != client.household_id and message.get('trip') is True:
            self.trip_first(message, world)
            return
        if what != 'cas' and household_id != client.household_id and not mirror.autosaves.set_aside():
            self.no_room = time.time() + SECONDS_WITHOUT_ROOM
            self.refuse(message, 'but the autosaves are not safe', UNSAFE)
            return
        self.world.parcel, self.next_token = world, message.get('token')
        self.world.when_swapped = functools.partial(self.swapped, message)
        self.asked_to_build, self.wandering, self.our_sim_id = False, 0.0, message.get('active')
        self.errand, self.lender = message if what in ('cas', 'build') else None, self.host
        if what == 'apart':
            mirror.apart.ordered(message)
        else:
            mirror.apart.reset()
        self.there = TAKEN_ALONG if what == 'travel' and message.get('taken') is True else None
        mirror._release(client)
        mirror.log('going: %s' % what)
        if what != 'cas' and household_id == client.household_id:
            self.travel(client, message.get('zone'), message.get('sims') or (), message.get('active'))
            return
        self.going = time.time()
        if what != 'cas':
            self.switching = message, world
            mirror.homes.switch(client, household_id, message.get('zone'), message.get('active'))
            return
        text = message.get('text')
        if isinstance(text, str) and CREATE_A_SIM.match(text):
            sims4.commands.client_cheat(text, client.id)

    def go_on(self, trip):
        """A trip of our own player that we had held back."""
        client = self.mirror._client()
        if client is not None:
            self.mirror._release(client)
            self.travel(client, trip.zone_id, list(trip.sim_ids), trip.active_sim_id or self.mirror.our_sim_id(), trip.spawn_object_id)

    def hold(self, trip):
        """Our player's trip waits, with its loading screen up already. Only a trip ends that, so it can't wait forever."""
        copy = type(trip)()
        copy.CopyFrom(trip)
        self.stopped = time.time() + SECONDS_TO_BE_BROUGHT, copy

    def swapped(self, message, worked):
        if worked:
            self.mirror.abroad = True
        else:
            self.not_loaded = message
            if not self.mirror.abroad:
                self.mirror.autosaves.never_came()

    def stay_with_ours(self):
        """Joiner: the lot that has just loaded is from our old world, so nothing we do here may count as time apart."""
        message, self.not_loaded = self.not_loaded, None
        self.errand, self.token, self.no_room = None, new_token(), time.time() + SECONDS_WITHOUT_ROOM
        self.mirror.apart.reset()
        self.mirror.tell('The other game\'s world could not be loaded. It is tried again in a minute. If that keeps happening, the disk '
                         'of this computer may be full, or another program has the file open.')
        if message.get('what') == 'apart':
            self.decline(message.get('token'))
        elif message.get('what') in ('cas', 'build'):
            self.link.send({'t': 'back', 'loan': message.get('token')})

    def trip_first(self, message, world):
        """Our player picked a lot in the Travel window. That has put up its loading screen, and under it the game does nothing
        but the trip it is waiting for, so it can't change households. Make that trip in the world we have, and go on from there.
        """
        mirror = self.mirror
        client, sim_id = mirror._client(), message.get('active')
        mirror.log('an ordinary trip first, then: %s' % message.get('what'))
        self.arrived, self.damaged, self.next_go, self.landing = world, False, message, 0.0
        self.asked_to_build, self.wandering, self.our_sim_id = False, 0.0, sim_id
        mirror.apart.reset()
        mirror._release(client)
        self.travel(client, message.get('zone'), message.get('sims') or [sim_id], sim_id)

    def want_to_build(self):
        if not self.asked_to_build:
            self.asked_to_build, self.say_ready = True, time.time() + SECONDS_TO_SAY_SO
            self.link.send({'t': 'want', 'what': 'build'})

    def built(self):
        """Build mode closed. If this is the copy we were lent, it goes back."""
        if self.going:
            return      # it only closed because we are leaving to fetch the copy
        if self.asked_to_build and self.errand is None:
            self.link.send({'t': 'want', 'what': 'no build'})
        self.asked_to_build = False
        if self.errand is not None and self.errand.get('what') == 'build':
            self.world.save_then(lambda: self.bring_back([self.mirror.zone_id]))

    def lot_loading(self):
        if self.mirror.apart.purge is not None:
            zone_id, self.mirror.apart.purge = self.mirror.apart.purge, None
            self.mirror.apart.take_out(zone_id)
        self.back_from_cas()

    def back_from_cas(self):
        """Create a Sim has closed: its changes are in the save, and the lot has not touched it yet."""
        if self.errand is not None and self.errand.get('what') == 'cas' and self.mirror.zone_id is None and self.not_loaded is None:
            self.bring_back([])

    def bring_back(self, zone_ids, tries=1):
        if zone_ids and self.mirror.building:
            return      # opened again before it was sent, so it goes when they close it
        errand, self.errand = self.errand, None
        if errand is None:
            return
        try:
            files = self.world.pack(zone_ids)
        except OSError as e:        # or the host would wait for it in vain
            self.errand = errand
            if tries >= TRIES_TO_READ:
                self.give_up()
                self.mirror.tell('What you built can\'t be read from this computer\'s disk, so the house stays as it was.')
                self.mirror._say_lot()
                return
            self.mirror.log('the house can\'t be handed back right now, so it is tried again: %s' % e)
            self.world.save_then(lambda: self.bring_back(zone_ids, tries + 1) if self.errand is errand else None)
            self.world.next_try = time.time() + 2
            return
        self.owe({'t': 'back', 'loan': errand.get('token'), 'world': True}, files, self.lender)
        self.pay_back()
        self.mirror._say_lot()

    def meet_host(self, host):
        """Joiner: whose game this is. What another host still has to get waits until we are back with them."""
        host = host if isinstance(host, str) and host else None
        if self.owed is not None and self.owed_to is None:
            self.owed_to = self.host
        self.host = host
        if host is None:
            return
        if self.owed is not None and self.owed_to not in (None, host):
            self.put_by()
        self.owed_to = None

    def offer(self):
        """Joiner: we are connected, so the host gets what is theirs, one after the other. They have to say what belongs to the save
        that is open."""
        kept = self.elsewhere.get(self.host, []) if self.mirror.role == 'join' and self.host is not None else []
        if self.owed is None:
            self.owed = next((one for one in kept if one[0].get('loan') not in self.offered), None)
            if self.owed is not None:
                kept.remove(self.owed)
                self.owed_to = None
                if not kept:
                    del self.elsewhere[self.host]
        self.pay_back()

    def owe(self, message, files, owner):
        """Joiner: this has to go into the world of `owner`, who may not be the host we are with by now."""
        self.owed, self.untouched, self.owed_to = (message, files), True, owner or self.host
        if self.owed_to != self.host and self.host is not None:
            self.put_by()

    def put_by(self, save=False):
        """Joiner: keep what another host still has to get, also while our player plays alone or hosts. `save`: it is for this host,
        but for another save of theirs."""
        owner = self.owed_to or self.host
        if self.owed is None or owner is None:
            return
        again = self.owed[0].get('put by')      # our player knows
        if not again:
            self.mirror.saving.reminded = False         # that was about less
        kept = self.elsewhere.setdefault(owner, [])
        kept.append((dict(self.owed[0], **{'put by': True}), self.owed[1]))
        if len(kept) > KEPT_FOR_EACH:
            del kept[:-KEPT_FOR_EACH]
            self.mirror.tell('Your game keeps so much from other saves now that the oldest of it had to go. To lose no '
                             'more, the other player has to open those saves while you are in their game.')
        self.owed = self.owed_to = None
        if not again:
            self.mirror.tell('What you did there is kept, and sent when the other player opens that save, as long as you leave your '
                             'game open.' if save else
                             'What you did in the other game has not arrived there yet. It is sent when you join that game again, as '
                             'long as you leave yours open.')

    def pay_back(self):
        """Sent again after a dropout or a crash, until the host confirms it."""
        if self.owed is not None and self.mirror.linked:
            self.paid_at = time.time()
            message, files = self.owed
            self.offered.add(message.get('loan'))
            self.send_world(files)
            self.link.send(message)
            self.mirror.log('sent our copy back')

    def host_asks(self):
        """The host's game doesn't know where we are, so perhaps it was restarted."""
        if time.time() - self.paid_at > SECONDS_BETWEEN_PAYBACKS:
            self.pay_back()

    def thanked(self, message):
        if self.owed is not None and message.get('loan') == self.owed[0].get('loan'):
            left_out, other_save = message.get('left_out') is True, message.get('other_save') is True
            if left_out and (other_save or self.owed_to not in (None, self.host)):
                self.put_by(other_save)     # a host who doesn't say who it is may well be another one than we thought
            self.owed = self.owed_to = None
            order, self.put_off = self.put_off, None
            if order is not None and message.get('left_out') is True:       # so that is still what the host is waiting for
                self.arrived, self.damaged = order[1], False
                self.go(order[0])
                return
            if self.untouched and self.stopped is None and isinstance(message.get('keep'), str) and \
                    message.get('zone') == self.mirror.zone_id:
                self.token = message['keep']        # the host is loading this very lot from our copy, so we need not
            elif left_out:
                self.offer()        # there may be more
                self.mirror._say_lot()      # or not, which the host waits to hear

    def give_up(self):
        errand, self.errand = self.errand, None
        if errand is not None:
            self.link.send({'t': 'back', 'loan': errand.get('token')})
