"""One player's Sim can finish a shower while the other player's Sim has something going on next to it.

When a Sim takes a shower, uses the toilet or does anything else that needs privacy, the game sends everybody in view away. If one of
them can't go, for example in the middle of a fight, it ends the shower at once. For one player that is a nuisance. For two it means
that one of them can't wash as long as the other one is busy.

While two play together, whoever can go is still sent away. Whoever can't may stay this once, which is what the game itself calls exempt.
"""
HOST, JOIN = 'host', 'join'


class Showers(object):
    def __init__(self, mirror):
        self.mirror = mirror

    def counts(self, privacy):
        """Not for places that are always private: nobody's action would be cut short there."""
        return self.mirror.role in (HOST, JOIN) and self.mirror.linked and privacy.is_active and privacy.interaction is not None

    def not_gone(self, original, liability, *args, **kwargs):
        """The game sent a Sim away, and that is over now, one way or the other. If they are still in view, it would end the shower."""
        privacy, sim = liability._privacy, liability._sim
        if self.counts(privacy) and sim in privacy.find_violating_sims():
            self.may_stay(privacy, sim)
        return original(liability, *args, **kwargs)

    def send_away(self, original, privacy, sim, *args, **kwargs):
        """The game sends a Sim away. If they won't even take the order, it would end the shower right here."""
        if not self.counts(privacy):
            return original(privacy, sim, *args, **kwargs)
        from interactions.interaction_finisher import FinishingType
        shower, refused = privacy.interaction, []
        cancel = shower.cancel

        def only_others(finishing_type, *args, **kwargs):
            if finishing_type == FinishingType.TRANSITION_FAILURE:
                refused.append(sim)
                return False
            return cancel(finishing_type, *args, **kwargs)
        shower.cancel = only_others         # for the length of this one call
        try:
            return original(privacy, sim, *args, **kwargs)
        finally:
            del shower.cancel
            if refused:
                self.may_stay(privacy, sim)

    def may_stay(self, privacy, sim):
        privacy.add_exempt_sim(sim)
        self.mirror.log('%s can\'t leave, so %s goes on with them in view' % (sim.id, type(privacy.interaction).__name__))
