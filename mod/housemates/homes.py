"""Two households: the joiner's Sims have moved out.

A game can only play one household, so each player's game plays its own. The joiner is lent the world and lives in it with
their household, the same way as when the players are on different lots (apart.py), only that this is how they start out.

  Moving out   The host's game makes the new household. The joiner gets a copy of the world to pick a home in.
  A visit      On the host's lot the joiner's Sims stay in their own household, with their own money. To the host's game they
               would be NPCs, whom it neither lets anybody play nor tells any screen about. So for as long as they are here
               (`visiting`), it is told that they are not (Mirror.install), and the joiner plays them like at home.
  Going home   An ordinary trip. The joiner's game plays that household all the time, so it never has to change it.

Who belongs to which household is noted in Housemates/homes.json on the host's computer: {ours: {home: theirs, people}}.
It also counts the other way round: if the host picks the joiner's household on the map, the joiner plays the host's (`swapped`).
A save from before they moved out simply has no such household, and then nothing here applies.
"""
import io
import json
import os
import time

ALONE_FOR = 4 * 60 * 60 * 25        # four Sim hours in the game's ticks, so minutes for the player to come back
RECORD, RESCUE = 'homes.json', 'homes-rescue.json'
SECONDS_TO_OPEN_THE_MAP = 5.0
SECONDS_TO_STORE_AGAIN = 20.0
SECONDS_ALONE = 60.0                # four Sim hours are over in no time at the highest speed
OTHER_SAVES = 5
HOST, JOIN = 'host', 'join'


class NoGoals(object):
    """In place of a Sim's goals while nobody follows them."""
    @staticmethod
    def objective_completed(_objective):
        return False


class Homes(object):
    def __init__(self, mirror):
        self.mirror = mirror
        self.notes = None           # what the file says
        self.picking = 0.0          # until when the map is about to open
        self.ours = None            # the household this game plays, also while a lot is loading
        self.visiting = frozenset() # host: their Sims who are on our lot, and played here
        self.next_store, self.alone_since = None, 0.0
        self.left_alone = None      # ... and since when nobody plays them, in Sim time
        self.next_away = 0.0
        self.lived_here = None      # host: the last of the joiner's Sims we have seen in our own household
        self.row, self.showing_row = None, False        # host: the portraits on their screen, as we last sent them
        mirror.world.mend = self.mend

    # --- the note ------------------------------------------------------------
    def path(self):
        return os.path.join(self.mirror.link.folder, RECORD)

    def read(self):
        if self.notes is None:
            try:
                with io.open(self.path(), encoding='utf-8') as f:
                    self.notes = {int(ours): self.parse(note) for ours, note in json.load(f).items()}
            except FileNotFoundError:
                self.notes = {}
            except OSError as e:            # in use, for a moment. That does not mean that nobody has moved out
                self.mirror.log('could not read who moved out yet: %s' % e)
                return {}
            except (ValueError, KeyError, TypeError, AttributeError):
                self.mirror.log('homes.json is damaged, so who moved out is not known. It is kept as homes.json.old')
                try:
                    os.replace(self.path(), self.path() + '.old')
                except OSError:
                    pass
                self.notes = {}
        return self.notes

    @staticmethod
    def parse(note):
        parsed = {'home': int(note['home']), 'people': [int(sim_id) for sim_id in note['people']]}
        if note.get('others'):
            parsed['others'] = [Homes.parse(dict(other, others=None)) for other in note['others']]
        return parsed

    def write(self, home_id, people):
        """Two saves of the same family may each have their own moved-out household, so the one before is kept as well."""
        note, before = {'home': home_id, 'people': sorted(people)}, self.read().get(self.ours)
        if self.notes is None:
            return
        others = [dict(other) for other in ([before] + before.get('others', []) if before else []) if other['home'] != home_id]
        for other in others:
            other.pop('others', None)
        if others:
            note['others'] = others[:OTHER_SAVES]
        if before == note:
            return
        self.notes[self.ours] = note
        self.store()

    def store(self):
        self.next_store = None
        try:
            with io.open(self.path() + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps({str(ours): note for ours, note in self.notes.items()}))
            os.replace(self.path() + '.new', self.path())
        except OSError as e:
            self.next_store = time.time() + SECONDS_TO_STORE_AGAIN
            self.mirror.log('could not note down who moved out: %s' % e)

    def note(self):
        """Host: {home: their household, people: who belongs to it}, or None if nobody moved out in the save that is open."""
        if self.mirror.role != HOST:
            return None
        client = self.mirror._client()
        if client is not None and self.mirror._lent is None:        # else it is the joiner's for a moment
            self.ours = client.household_id
        note = self.read().get(self.ours)
        for one in [note] + note.get('others', []) if note is not None else ():
            if self.exists(one['home']):
                return {'home': one['home'], 'people': one['people']}
        return self.swapped()

    def swapped(self):
        """The host has picked the household that used to be the joiner's, so the joiner gets the other one."""
        for other, note in self.read().items():
            if other != self.ours and any(one['home'] == self.ours for one in [note] + note.get('others', [])):
                people = self.members(other)
                if people:
                    return {'home': other, 'people': people}
        return None

    def both_play(self, household_id, active_id):
        """Whether these are the two players' households, whoever plays which."""
        return household_id != active_id and any(
            {household_id, active_id} == {ours, one['home']} for ours, note in self.read().items() for one in [note] + note.get('others', []))

    @staticmethod
    def members(household_id):
        """In the running game, or in the save it was loaded from while a lot is loading."""
        import services
        manager = services.household_manager()
        home = manager.get(household_id) if manager is not None else None
        if home is not None and len(home):
            return sorted(info.id for info in home)
        for home in services.get_persistence_service().get_save_game_data_proto().households:
            if home.household_id == household_id:
                return sorted(home.sims.ids)
        return []

    def exists(self, household_id):
        """In the running game or in the save it was loaded from: only one of them knows while a lot is loading."""
        import services
        manager = services.household_manager()
        return manager is not None and manager.get(household_id) is not None or \
            self.mirror.world.home_of(household_id) is not None

    # --- host ----------------------------------------------------------------
    def theirs(self):
        """The joiner's own household, if they have one in this world."""
        import services
        note = self.note()
        manager = services.household_manager() if note is not None else None
        home = manager.get(note['home']) if manager is not None else None
        if home is not None and len(home):
            self.write(home.id, {info.id for info in home})     # as they are now: some are born or move in, others leave
        return home

    def joins_as(self):
        """The household the joiner's game plays: theirs if they have one, or ours."""
        note = self.note()
        return note['home'] if note is not None else self.ours

    def here(self):
        """Those of them who are on our lot."""
        home = self.theirs()
        return {info.id for info in home if info.zone_id == self.mirror.zone_id} if home is not None else set()

    def living_apart(self):
        """Whether they have a household of their own that is not on a visit. Without a home they have to find one first."""
        home = self.theirs()
        return home is not None and len(home) > 0 and (not home.home_zone_id or not self.here())

    def welcome(self, sims):
        """From now on these are played here, and nobody else of theirs is."""
        import services
        before, self.visiting = self.visiting, frozenset(sims)
        manager = services.sim_info_manager() if before != self.visiting else None
        for sim_id in before ^ self.visiting if manager is not None else ():
            info = manager.get(sim_id)
            if info is not None:
                info.resend_is_npc()
                if sim_id in self.visiting:
                    self.let_stay(info)
                else:
                    self.count_as_active(info, False)
        if before != self.visiting:
            self.look_at_things()
        if self.visiting:           # after a loading screen they are the same ones, and yet new
            manager = manager or services.sim_info_manager()
            for info in filter(None, (manager.get(sim_id) for sim_id in self.visiting)):
                self.count_as_active(info, True)

    def job_goals(self, original, career):
        """How well a day at work went also depends on the goals of the job. Nobody has followed them for a Sim who is no visitor any
        more, or was one when the game was closed, but whose day at work we had begun. The game would stumble over that."""
        info = career._sim_info
        if info.aspiration_tracker is not None:
            return original(career)
        info._aspiration_tracker = NoGoals
        try:
            return original(career)
        finally:
            info._aspiration_tracker = None

    def count_as_active(self, info, active):
        """The game follows aspirations and the goals of a job for Sims of the active household only. Without them, a visitor who goes
        to work can't end their day, and the next lot does not load."""
        try:
            from sims.sim_info_lod import SimInfoLODLevel
            wanted = SimInfoLODLevel.ACTIVE if active else SimInfoLODLevel.FULL
            if info.lod == wanted or not active and info.lod != SimInfoLODLevel.ACTIVE or info.household is not None and info.household.id == self.ours:
                return
            with self.mirror._for(JOIN):        # it tells their screen where they are with them
                if info.request_lod(wanted) and active and self.mirror.apart.instance(info) is not None:
                    info.start_aspiration_tracker_on_instantiation(force_ui_update=True)
                    info.aspiration_tracker.send_event_data_to_client()
        except Exception as e:          # after a game update. The visit itself works without
            self.mirror.log('could not follow the goals of Sim %s: %s: %s' % (info.id, type(e).__name__, e))

    @staticmethod
    def look_at_things():
        """Who may drag an item was decided when it appeared, so decide again."""
        import services
        zone = services.current_zone()
        for manager in filter(None, (services.object_manager(), getattr(zone, 'inventory_manager', None))) if zone is not None else ():
            for item in list(manager.values()):
                if getattr(item, 'live_drag_component', None) is not None:
                    item.live_drag_component.resolve_live_drag_household_permission()

    def show_row(self):
        """The game sends the row of portraits for the household it plays. The joiner has another one, so put theirs together the same way:
        who is at work or in another place is also in there."""
        mirror, client = self.mirror, self.mirror._client()
        home = self.theirs() if self.visiting and mirror.streaming and client is not None else None
        if home is None:
            return
        self.showing_row = True
        try:
            from server.client import Client

            class Row(object):
                _selectable_sims, _get_selector_visual_type = list(home), client._get_selector_visual_type
            Client.send_selectable_sims_update(Row)
        except Exception as e:          # after a game update. They keep the row their own game made
            if self.row is None:
                mirror.log('could not show the other player their portraits: %s: %s' % (type(e).__name__, e))
                self.row = b''
        finally:
            self.showing_row = False

    def new_row(self, data):
        """Whether their screen doesn't show this one yet."""
        before, self.row = self.row, data
        return before != data

    def open_pockets(self):
        """The inventories of neighbours are kept from the screen, so the joiner would see theirs as it was when they arrived."""
        import services
        for sim_id in self.visiting:
            info = services.sim_info_manager().get(sim_id)
            sim = self.mirror.apart.instance(info) if info is not None else None
            pockets = getattr(sim, 'inventory_component', None)
            if pockets is not None and not pockets.visible_storage.allow_ui:
                pockets.visible_storage.allow_ui = True
                if self.mirror.streaming:       # they came later. Otherwise the joiner's own game has shown what is in there
                    pockets.publish_inventory_items()

    def let_stay(self, info):
        """A save is loaded before we know who plays whom, so the game may have asked them to leave, like any NPC it finds."""
        import services
        sim, manager = self.mirror.apart.instance(info), services.get_zone_situation_manager()
        if sim is None or manager is None:
            return
        for situation in list(manager.get_situations_sim_is_in(sim)):
            if type(situation) in (manager.DEFAULT_LEAVE_SITUATION, manager.DEFAULT_LEAVE_NOW_MUST_RUN_SITUATION):
                manager.remove_sim_from_situation(sim, situation.id)

    def watch(self):
        """Host, every second: they also come over and leave while we play. If their player is gone, they go home after a while,
        because nobody plays them, and the game doesn't send home who is no NPC.
        """
        mirror = self.mirror
        if self.next_store is not None and time.time() > self.next_store:
            self.store()
        if mirror.zone_id is None:
            self.left_alone = None
        if mirror.zone_id is None or mirror.apart.on or mirror.apart.pending or mirror.handover.going or self.note() is None:
            return
        if mirror.linked:
            self.left_alone = None
        elif not self.visiting:
            return
        elif self.left_alone is None:
            self.left_alone, self.alone_since = mirror.apart.sim_time(), time.time()
        elif mirror.apart.sim_time() - self.left_alone > ALONE_FOR and time.time() - self.alone_since > SECONDS_ALONE:
            going, self.left_alone = self.visiting, None
            self.welcome(())
            mirror.log('nobody plays our visitors any more, so they go home: %s' % sorted(going))
            self.send_home(going)
            return
        here = self.here()
        if here != self.visiting:
            self.welcome(here)
            mirror.log('visiting us now: %s' % sorted(here))
        self.open_pockets()
        self.show_row()

    def send_home(self, sims):
        import services
        manager = services.get_zone_situation_manager()
        for sim_id in sims:
            info = services.sim_info_manager().get(sim_id)
            sim = self.mirror.apart.instance(info)
            if sim is not None and manager is not None and not info.lives_here:
                manager.make_sim_leave(sim)

    def settle(self):
        """Host: a lot has loaded. See who of them is on it."""
        if self.note() is None:
            self.visiting = frozenset()
            return
        self.welcome(self.here())
        if self.visiting:
            self.mirror.log('visiting us: %s' % sorted(self.visiting))

    def moved_meanwhile(self):
        """The same, while the joiner wasn't there: our player has moved out the Sim the joiner played last."""
        client = self.mirror._client()
        sim_id = self.mirror.callers.joiner_of(client.household_id) if client is not None and self.note() is None else None
        return sim_id is not None and self.moved_out(sim_id)

    def moved_out(self, sim_id=None):
        """True if the joiner's Sim just left our household. Whoever left with them is theirs too."""
        import services
        client, manager = self.mirror._client(), services.sim_info_manager()
        seen, sim_id = sim_id is not None, sim_id or self.mirror.their_sim_id
        info = manager.get(sim_id) if manager is not None and type(sim_id) is int else None
        if info is not None and client is not None and info.household_id == client.household_id:
            self.lived_here = sim_id
        elif not seen and sim_id != self.lived_here:
            return False        # they only say that they play this one, which nobody has seen living with us
        if self.mirror.role != HOST or client is None or info is None or info.household_id in (None, client.household_id):
            return False
        note, home = self.note(), info.household
        if note is not None and info.household_id == note['home']:
            return False        # they did so long ago
        if home is None or not (home.is_player_household or home.is_played_household):
            return False
        self.ours = client.household_id
        self.write(home.id, {member.id for member in home})
        self.mirror.log('%s %s moved out, into household %d' % (info.first_name, info.last_name, home.id))
        return True

    def mend(self, save):
        """A save is about to be loaded. In early versions a visit put the joiner's Sims into our household. If that is how it was
        saved, put them back.

        The game's engine has dropped their empty household by now, and their home with it. For one save that was taken out of
        the file beforehand, and is only used for that very save: anybody else may have moved in with us for good.
        """
        from housemates import merge
        if self.mirror.role == JOIN:
            return
        rescued = self.rescued(save)
        for ours, note in self.read().items():
            if rescued.get('household') == note['home']:
                merge.bring_back(save, rescued)
            moved = merge.move_back(save, ours, note['home'], note['people'])
            if moved:
                self.mirror.log('back in their own household: %s' % moved)

    def rescued(self, save):
        try:
            with io.open(os.path.join(self.mirror.link.folder, RESCUE), encoding='utf-8') as f:
                rescued = json.load(f)
            return rescued if rescued['time'] == save.save_slot.gameplay_data.world_game_time else {}
        except (IOError, OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    # --- joiner --------------------------------------------------------------
    def switch(self, client, household_id, zone_id, sim_id):
        """Leave this lot and load another as another household: what the game does when you pick a Sim who moved out."""
        import distributor.ops
        import services
        carrier = services.sim_info_manager().get(sim_id) or client.active_sim_info
        distributor.ops.record(carrier, distributor.ops.TravelLiveToNhdToLive(sim_id, household_id, zone_id))

    @staticmethod
    def address():
        """The lot the household we play lives on, 0 if none."""
        import services
        household = services.active_household()
        return household.home_zone_id if household is not None else 0

    def tick(self, now):
        """No script runs while the map is open, so the last thing the other game hears from us has to be that we are away."""
        if now < self.picking and self.mirror.zone_id is not None and now >= self.next_away:
            self.next_away = now + 0.1
            self.mirror.link.send({'t': 'away'})

    def pick_home(self, client, household_id):
        """Open the map with this household looking for a place to live. It has to be in the world we have loaded."""
        from housemates.handover import UNSAFE
        if not self.mirror.autosaves.set_aside():
            self.mirror.tell(UNSAFE)
            return False
        from protocolbuffers import Consts_pb2, InteractionOps_pb2
        self.picking = time.time() + SECONDS_TO_OPEN_THE_MAP
        message = InteractionOps_pb2.MoveInMoveOutInfo()
        message.moving_family_id, message.is_in_game_evict = household_id, True
        self.mirror._send(client.id, Consts_pb2.MSG_MOVE_IN_MOVE_OUT, message.SerializeToString())
