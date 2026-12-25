"""Putting what the joiner did on another lot into the host's world. Works on two saves only, not on a running game."""
import base64
import struct

from housemates.world import HOUSE_NAME, SAVE

NEWBORN = (1, 128)      # Age.BABY, Age.INFANT


def read(kind, files):
    save = kind()
    save.ParseFromString(files[SAVE])
    return save


def houses(files, zones):
    return {HOUSE_NAME % zone_id: files[HOUSE_NAME % zone_id] for zone_id in zones if HOUSE_NAME % zone_id in files}


def learn(sim, other):
    """A guest has been played in both games. Of every skill the higher one counts, so neither time was for nothing."""
    skills = sim.attributes.skill_tracker.skills
    known = {skill.name_hash: skill for skill in skills}
    for skill in other.attributes.skill_tracker.skills:
        if skill.name_hash not in known:
            skills.add().CopyFrom(skill)
        elif skill.value > known[skill.name_hash].value:
            known[skill.name_hash].CopyFrom(skill)


def merge(ours, theirs, joiners, met, zones, hosted=(), away=(), household=None):
    """Take the joiner's version of their own Sims, of the Sims they spent time with, and of the lots they were on.

    Everything else, the household's money included, stays as it is in `ours`. `hosted` are Sims of the joiner who visited
    us in the meantime: what they and our Sims think of each other was decided here. `away` are ours who visited the joiner.
    Whoever visited stays as they are at home, with the skills they gained on the visit. `household` is the one both players
    share, if they do: who left it in the joiner's game has left. Yields what it did, for the log.
    """
    our_sims, their_sims = ({sim.sim_id: sim for sim in save.sims} for save in (ours, theirs))
    our_homes, their_homes = ({home.household_id: home for home in save.households} for save in (ours, theirs))
    taken = set()
    for sim_id in sorted(set(joiners) | set(met)):
        theirs_now, ours_now = their_sims.get(sim_id), our_sims.get(sim_id)
        if theirs_now is None:
            yield 'Sim %d is not in the joiner\'s world, left as it is' % sim_id
        elif ours_now is None:
            home = their_homes.get(theirs_now.household_id)
            if home is None:
                yield 'new Sim %d has no household, left out' % sim_id
                continue
            taken |= add_household(ours, home, our_homes, our_sims, their_sims, sim_id)
            yield 'new Sim: %s %s' % (theirs_now.first_name, theirs_now.last_name)
        elif sim_id not in joiners and ours_now.household_id != theirs_now.household_id:
            yield '%s %s changed households in one game, left as in ours' % (ours_now.first_name, ours_now.last_name)
        else:
            home, before = ours_now.household_id, type(ours_now)()
            before.CopyFrom(ours_now)
            ours_now.CopyFrom(theirs_now)
            ours_now.household_id = home
            if sim_id in hosted:
                learn(ours_now, before)
            taken.add(sim_id)
            if home != theirs_now.household_id and home == household:
                if home in our_homes:
                    drop_member(our_homes[home], sim_id)
                leave_home(ours, theirs, our_homes, ours_now, their_homes.get(theirs_now.household_id))
                yield '%s %s has left the household' % (ours_now.first_name, ours_now.last_name)
            elif home != theirs_now.household_id:
                yield '%s %s moved in the joiner\'s game, but stays in the household they had here' % (
                    ours_now.first_name, ours_now.last_name)
            yield 'took %s %s' % (ours_now.first_name, ours_now.last_name)
    for sim_id in set(away) - taken:
        if sim_id in our_sims and sim_id in their_sims:
            learn(our_sims[sim_id], their_sims[sim_id])
    relationships(ours, theirs, taken, set(our_sims), set(their_sims), set(hosted))
    for line in left_behind(ours, theirs, zones):
        yield line
    our_zones, their_zones = ({zone.zone_id: zone for zone in save.zones} for save in (ours, theirs))
    for zone_id in zones:
        if zone_id in our_zones and zone_id in their_zones:
            our_zones[zone_id].gameplay_zone_data.CopyFrom(their_zones[zone_id].gameplay_zone_data)
            yield 'took lot %d' % zone_id


def add_household(ours, home, our_homes, our_sims, their_sims, sim_id):
    """A Sim made in the joiner's game: with the whole household if that is new too, or into the one we have."""
    if home.household_id not in our_homes:
        copy = ours.households.add()
        copy.CopyFrom(home)
        our_homes[home.household_id] = copy
        if copy.home_zone and any(zone.zone_id == copy.home_zone and zone.household_id not in (0, copy.household_id)
                                  for zone in ours.zones):
            copy.home_zone = 0      # somebody else moved in there in our game
        members = [sim for sim in their_sims.values() if sim.household_id == home.household_id]
    else:
        members = [their_sims[sim_id]]
        household = our_homes[home.household_id]
        if sim_id not in household.sims.ids:
            household.sims.ids.append(sim_id)
    added = set()
    for sim in members:
        if sim.sim_id not in our_sims:
            copy = ours.sims.add()
            copy.CopyFrom(sim)
            our_sims[sim.sim_id] = copy
            added.add(sim.sim_id)
    return added


def relationships(ours, theirs, taken, known, their_known, hosted=frozenset()):
    """What two Sims think of each other is kept per pair. A pair goes with whichever of the two was taken."""
    ours = ours.save_slot.gameplay_data.relationship_service
    theirs = theirs.save_slot.gameplay_data.relationship_service
    here = lambda item: item.sim_id_a in hosted and item.sim_id_b not in taken or \
        item.sim_id_b in hosted and item.sim_id_a not in taken
    people = lambda item: (item.sim_id_a in taken or item.sim_id_b in taken) and not here(item)
    things = lambda item: item.sim_id_a in taken
    for name, belongs, both in (('relationships', people, True), ('object_relationships', things, False)):
        mine, new = getattr(ours, name), getattr(theirs, name)
        # Someone only our game knows was made after the split, so the joiner's game has nothing to say about them.
        keep = [item for item in mine if not belongs(item)
                or both and not {item.sim_id_a, item.sim_id_b} <= their_known]
        take = [item for item in new if belongs(item) and (not both or {item.sim_id_a, item.sim_id_b} <= known)]
        fresh = type(ours)()
        for item in keep + take:
            getattr(fresh, name).add().CopyFrom(item)
        ours.ClearField(name)
        mine = getattr(ours, name)
        for item in getattr(fresh, name):
            mine.add().CopyFrom(item)


def left_behind(ours, theirs, zones):
    """The game gives a Sim who leaves a new copy of what they forgot on a lot, and notes that the old one has to go when that lot is
    loaded next. If that happened in the joiner's game, ours has to know, or both stay. `zones` are the lots the joiner was on."""
    ours, theirs = (save.save_slot.gameplay_data for save in (ours, theirs))
    if not theirs.HasField('object_lost_and_found'):
        return
    mine, new = ours.object_lost_and_found, theirs.object_lost_and_found
    known, given_back = {(old.zone_id, old.object_id) for old in mine.clones_to_delete}, set()
    for old in new.clones_to_delete:
        if (old.zone_id, old.object_id) not in known:
            mine.clones_to_delete.add().CopyFrom(old)
            given_back.add(struct.pack('<Q', old.object_id))
            yield 'thing %d on lot %d was given back in the joiner\'s game, so it goes there' % (old.object_id, old.zone_id)
    # A forgotten thing is noted with all its data, in which its number is a fixed one of eight bytes.
    keep = []
    for thing in mine.locators:
        if not any(number in thing.object for number in given_back):
            keep.append(type(thing)())
            keep[-1].CopyFrom(thing)
    have = {(thing.zone_id, thing.object) for thing in keep}
    keep += [thing for thing in new.locators if thing.zone_id in zones and (thing.zone_id, thing.object) not in have]
    del mine.locators[:]
    for thing in keep:
        mine.locators.add().CopyFrom(thing)


def born_twice(ours, theirs, household_id):
    """To our game the joiner's family are neighbours, and it lets neighbours have their babies by itself. If one was born in
    their game too, that is the one the joiner knows."""
    homes = [{home.household_id: set(home.sims.ids) for home in save.households}.get(household_id, set()) for save in (ours, theirs)]
    known = [{sim.sim_id for sim in save.sims} for save in (ours, theirs)]
    new = [sim for sim in theirs.sims if sim.sim_id in homes[1] - known[0] and sim.age in NEWBORN]
    doubles = [sim for sim in ours.sims if sim.sim_id in homes[0] - known[1] and sim.age in NEWBORN][:len(new)]
    for sim_id, name in [(sim.sim_id, sim.first_name) for sim in doubles]:
        for home in ours.households:
            if sim_id in home.sims.ids:
                drop_member(home, sim_id)
        at = next(at for at, sim in enumerate(ours.sims) if sim.sim_id == sim_id)
        del ours.sims[at]
        yield '%s was born in both games, keeping the joiner\'s' % name


def drop_member(home, sim_id):
    keep = [other for other in home.sims.ids if other != sim_id]
    del home.sims.ids[:]
    home.sims.ids.extend(keep)


def take_home(ours, theirs, household_id, were=None):
    """The joiner alone plays this household, so their version of it counts: money, belongings, members, where it lives.
    `were` are its members when the players split up. Anyone else our player has moved in since."""
    our_homes, their_homes = ({home.household_id: home for home in save.households} for save in (ours, theirs))
    new, mine = their_homes.get(household_id), our_homes.get(household_id)
    if new is None:
        return
    if mine is None:
        mine = ours.households.add()
        mine.CopyFrom(new)
        our_homes[household_id], before, members = mine, 0, []
    else:
        before, members = mine.home_zone, list(mine.sims.ids)
        mine.CopyFrom(new)
    our_sims, their_sims = ({sim.sim_id: sim for sim in save.sims} for save in (ours, theirs))
    for sim_id in [sim_id for sim_id in members if sim_id not in mine.sims.ids]:
        if sim_id not in their_sims or were is not None and sim_id not in were:
            mine.sims.ids.append(sim_id)        # their game can't know that this one is here now
        elif sim_id in our_sims:
            leave_home(ours, theirs, our_homes, our_sims[sim_id], their_homes.get(their_sims[sim_id].household_id))
            yield '%s %s has left the joiner\'s household' % (our_sims[sim_id].first_name, our_sims[sim_id].last_name)
    for sim in ours.sims:
        if sim.sim_id in mine.sims.ids and sim.household_id != household_id:        # moved in with them
            left = our_homes.get(sim.household_id)
            if left is not None:
                drop_member(left, sim.sim_id)
                if not len(left.sims.ids) and left.household_id not in their_homes:
                    move_out(ours, left)
                    our_homes.pop(left.household_id, None)
            sim.household_id, sim.household_name = household_id, mine.name
    if mine.home_zone == before:
        return
    our_zones, their_zones = ({zone.zone_id: zone for zone in save.zones} for save in (ours, theirs))
    place = our_zones.get(mine.home_zone)
    if mine.home_zone and (place is None or place.household_id not in (0, household_id)):
        mine.home_zone = before
        yield 'somebody lives on their new lot already, so they stay where they were'
        return
    if before in our_zones and our_zones[before].household_id == household_id:
        our_zones[before].household_id = 0
        for area in ours.neighborhoods:
            for lot in area.lots:
                if lot.zone_instance_id == before:
                    lot.ClearField('lot_owner')
    if place is not None:
        if mine.home_zone in their_zones:
            place.CopyFrom(their_zones[mine.home_zone])
        place.household_id = household_id
        take_owner(ours, theirs, mine.home_zone)
        yield 'the joiner lives on lot %d now' % mine.home_zone


def move_out(ours, home):
    """Nobody is left of this household, so its house is free."""
    for zone in ours.zones:
        if zone.household_id == home.household_id:
            zone.household_id = 0
            for area in ours.neighborhoods:
                for lot in area.lots:
                    if lot.zone_instance_id == zone.zone_id:
                        lot.ClearField('lot_owner')
    at = next(at for at, other in enumerate(ours.households) if other.household_id == home.household_id)
    del ours.households[at]


def leave_home(ours, theirs, our_homes, sim, to):
    """This Sim moved out of the joiner's household in the joiner's game, into `to`, or died (None)."""
    if to is None:
        sim.household_id, sim.household_name = 0, ''
        return
    if to.household_id not in our_homes:
        copy = ours.households.add()
        copy.CopyFrom(to)
        del copy.sims.ids[:]
        our_homes[to.household_id] = copy
        place = [zone for zone in ours.zones if zone.zone_id == copy.home_zone]
        if copy.home_zone and place and place[0].household_id == 0:
            place[0].household_id = copy.household_id
            take_owner(ours, theirs, copy.home_zone)
        else:
            copy.home_zone = 0          # somebody else has moved in there in our game
    home = our_homes[to.household_id]
    if sim.sim_id not in home.sims.ids:
        home.sims.ids.append(sim.sim_id)
    sim.household_id, sim.household_name = home.household_id, home.name


def take_owner(ours, theirs, zone_id):
    """Who a lot belongs to is noted with the neighborhood as well."""
    owners = [lot.lot_owner for area in theirs.neighborhoods for lot in area.lots if lot.zone_instance_id == zone_id]
    for area in ours.neighborhoods if owners else ():
        for lot in area.lots:
            if lot.zone_instance_id == zone_id:
                lot.ClearField('lot_owner')
                for owner in owners[0]:
                    lot.lot_owner.add().CopyFrom(owner)


def bring_back(save, rescued):
    """A household that the engine dropped while loading, as it was in the file, and its lot."""
    if any(home.household_id == rescued['household'] for home in save.households):
        return
    save.households.add().ParseFromString(base64.b64decode(rescued['data']))
    for zone in save.zones:
        if zone.zone_id == rescued['zone'] and not zone.household_id:
            zone.household_id = rescued['household']
    for area in save.neighborhoods:
        for lot in area.lots:
            if lot.zone_instance_id == rescued['zone'] and not len(lot.lot_owner):
                for owner in rescued['owners']:
                    lot.lot_owner.add().ParseFromString(base64.b64decode(owner))


def move_back(save, source_id, target_id, people):
    """Put these Sims from one household into another that has nobody left. Returns who was moved."""
    homes = {home.household_id: home for home in save.households}
    source, target = homes.get(source_id), homes.get(target_id)
    if source is None or target is None or len(target.sims.ids):
        return []
    moving = [sim_id for sim_id in source.sims.ids if sim_id in people]
    if len(moving) == len(source.sims.ids):
        return []           # nobody would be left in ours
    stay = [sim_id for sim_id in source.sims.ids if sim_id not in moving]
    del source.sims.ids[:]
    source.sims.ids.extend(stay)
    target.sims.ids.extend(moving)
    for sim in save.sims:
        if sim.sim_id in moving:
            sim.household_id, sim.household_name = target_id, target.name
    return moving


def put_on(save, sims, zone_id):
    """These Sims are on this lot. Where they stood on another one means nothing here: the game would put them down at that very
    place, far outside, and they would not be there at all."""
    for sim in save.sims:
        if sim.sim_id in sims and sim.zone_id != zone_id:
            sim.zone_id = zone_id
            for name in ('location', 'interaction_state', 'serialization_option'):
                sim.gameplay_data.ClearField(name)


def welcome(save, ours, theirs):
    """Nobody has to ring at the other's door."""
    homes = {home.household_id: home for home in save.households}
    for host, guests in ((theirs, ours), (ours, theirs)):
        if host in homes and guests in homes:
            known = homes[host].gameplay_data.always_welcomed_sim_ids
            known.extend([sim_id for sim_id in sorted(set(homes[guests].sims.ids)) if sim_id not in known])
