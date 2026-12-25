"""A Sim whom a player is on doesn't phone anybody to go out, unless their player does it.

The game lets neighbours call: come to the bar with me, may I stay over, join my club. With two households the other player's
Sim is a neighbour to our game, so it has them call as well. Only the one Sim that player is on is kept from it. The others in
their household, and all real neighbours, call as always. What a player plans on the calendar is their own doing and stays.

Which Sim that was is remembered in Housemates/players.json, because it also counts while one of the two plays alone.
"""
import io
import json
import os

RECORD = 'players.json'
SECONDS_BETWEEN_LOOKS = 5.0


class Callers(object):
    def __init__(self, mirror):
        self.mirror = mirror
        self.players = None         # {household: the Sims its players were on last}
        self.unwritten = False      # the disk refused, so once more the next time
        self.joiners = {}           # host: {our household: the joiner's Sim, when it lived there}
        self.theirs = None          # the other player's Sim, as their game says while we are apart
        self.next_look = 0.0

    def path(self):
        return os.path.join(self.mirror.link.folder, RECORD)

    def read(self):
        if self.players is None:
            try:
                with io.open(self.path(), encoding='utf-8') as f:
                    record = json.load(f)
                lists = record.get('players', record)       # early versions had only these, with one Sim each
                self.players = {int(home): sorted(map(int, sims if isinstance(sims, list) else [sims])) for home, sims in lists.items()}
                self.joiners = {int(home): int(sim_id) for home, sim_id in (record.get('joiners') or {}).items()}
            except FileNotFoundError:
                self.players = {}
            except OSError:         # in use, for a moment
                return {}
            except (ValueError, TypeError, AttributeError):
                self.players, self.joiners = {}, {}
        return self.players

    def household(self, sim_id):
        import services
        manager = services.sim_info_manager()
        info = manager.get(sim_id) if manager is not None and type(sim_id) is int else None
        return getattr(info, 'household_id', None)

    def note(self, ours, theirs):
        """The players are on these Sims now. Written down only if that has changed."""
        homes = {}
        for sim_id in (ours, theirs):
            home = self.household(sim_id)
            if home and sim_id not in homes.setdefault(home, []):
                homes[home].append(sim_id)
        self.read()
        if self.players is None or not homes:
            return
        on = {sim_id for sims in homes.values() for sim_id in sims}
        players = {home: [sim_id for sim_id in sims if sim_id not in on] for home, sims in self.players.items() if home not in homes}
        players = {home: sims for home, sims in players.items() if sims}
        players.update((home, sorted(sims)) for home, sims in homes.items())
        joiners, home = dict(self.joiners), self.household(ours)
        if self.mirror.role == 'host' and home and self.household(theirs) == home and ours != theirs:
            joiners[home] = theirs
        if (players, joiners) == (self.players, self.joiners) and not self.unwritten:
            return
        self.players, self.joiners, self.unwritten = players, joiners, True
        try:
            with io.open(self.path() + '.new', 'w', encoding='utf-8') as f:
                f.write(json.dumps({'players': {str(home): sims for home, sims in players.items()},
                                    'joiners': {str(home): sim_id for home, sim_id in joiners.items()}}))
            os.replace(self.path() + '.new', self.path())
            self.unwritten = False
        except OSError as e:
            self.mirror.log('could not note who is played: %s' % e)

    def joiner_of(self, household_id):
        """Host: the Sim the other player was on when they last lived in this household of ours."""
        self.read()
        return self.joiners.get(household_id)

    def hear(self, sim_id):
        self.theirs = sim_id if type(sim_id) is int else None

    def tick(self, now):
        if now < self.next_look or self.mirror.zone_id is None or not self.mirror.linked:
            return
        self.next_look = now + SECONDS_BETWEEN_LOOKS
        self.note(self.mirror.our_sim_id(), self.their_sim())

    def their_sim(self):
        return self.theirs if self.mirror.apart.on and self.theirs else self.mirror.their_sim_id

    def played(self, info):
        """Whether the other player is on this Sim, or was when they last played. Who shares our household never phones us, and what
        the game plans for them is its own business."""
        mirror, home = self.mirror, info.household_id
        client = mirror._client()
        if client is not None and home == client.household_id:
            return False
        if mirror.linked and info.id == self.their_sim():
            return True
        if home in self.read():
            return info.id in self.players[home]
        # nobody was noted yet. If they live alone there is only one it can be
        return any(note['home'] == home and note['people'] == [info.id] for note in mirror.homes.read().values())

    def ring(self, original, service, uid):
        """The time has come for something the game had planned."""
        node = service._scheduled_nodes.get(uid)
        info = node.get_sender_sim_info() if node is not None else None
        if info is None or any('PlayerPlanned' in kind.__name__ for kind in type(node).__mro__) or not self.played(info):
            return original(service, uid)
        del service._scheduled_nodes[uid]   # as the game does with one it can't use
        node.cleanup()
        self.mirror.log('%s %s did not call by themselves: %s' % (info.first_name, info.last_name, type(node).__name__))
