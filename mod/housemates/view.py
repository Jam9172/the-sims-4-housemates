"""The picture: everything the game tells its screen.

The game sends messages through Client.send_message. The host copies that
stream to the joiner; the joiner gives it to its own screen in place of what
its own game would have sent.
"""


class _Catcher(object):
    """Stands in for the client while a view is being written, so nothing reaches the screen."""
    active = True

    def __init__(self, client):
        self._client, self.caught = client, []

    def __getattr__(self, name):
        return getattr(self._client, name)

    def send_message(self, msg_id, msg):
        self.caught.append((int(msg_id), msg))


def _caught(write):
    """Run write(distributor, catcher) and return the [(message id, message)] it would have sent."""
    from distributor.system import Distributor
    distributor = Distributor.instance()
    client = distributor.client
    if client is None:
        return []
    distributor.process()       # what is already waiting belongs to the real screen
    catcher = _Catcher(client)
    distributor.client = catcher
    try:
        write(distributor, catcher)
        distributor.process()
    finally:
        distributor.client = client
    return catcher.caught


def snapshot():
    """The whole lot as the game would send it to a screen that has just connected."""
    return _caught(lambda distributor, catcher: distributor._add_ops_for_client_connect(catcher))


def _household():
    import services
    household = services.active_household()
    return list(household.instanced_sims_gen()) if household is not None else []


def queues(guests=()):
    """What the household's Sims and the joiner's own are doing and going to do, as the row of icons shows it."""
    return _caught(lambda distributor, catcher: [sim.ui_manager.refresh_ui_data() for sim in _household() + list(guests)])


def _inventories(sims):
    """What is in these Sims' pockets, and in the fridges and chests of the lot."""
    import services
    from objects.components.inventory_enums import InventoryType
    lot = services.active_lot()
    found = [sim.inventory_component for sim in sims]
    if lot is not None:
        found += [inventory for kind, inventory in lot.get_all_object_inventories_gen()     # the pockets of every Sim, too
                  if kind not in (InventoryType.HIDDEN, InventoryType.SIM)]
    return [inventory for inventory in found if inventory is not None]


def inventories(sims):
    """A panel knows a stack by a number that each game makes up while it runs. So the joiner needs the lists with ours."""
    def write(distributor, catcher):
        for inventory in _inventories(sims):
            for _item, op in inventory.get_item_update_ops_gen():
                distributor.add_op_with_no_owner(op)
    return _caught(write)


def empty_inventories():
    """... and has to forget its own first."""
    def write(distributor, catcher):
        from distributor.ops import GenericProtocolBufferOp
        from protocolbuffers import UI_pb2
        from protocolbuffers.DistributorOps_pb2 import Operation
        for inventory in _inventories(_household()):
            storage = inventory.visible_storage
            for item in list(storage._objects.values()):
                gone = storage._get_inventory_update_message(
                    UI_pb2.InventoryItemUpdate.TYPE_REMOVE, item, allow_while_zone_not_running=True)
                if gone is not None:
                    distributor.add_op_with_no_owner(GenericProtocolBufferOp(Operation.INVENTORY_ITEM_UPDATE, gone))
    return _caught(write)


def empty_queues():
    """Take those icons off our own screen. They belong to our own game, which is about to stand still."""
    from interactions.interaction_messages import send_interactions_removeall_msg
    for sim in _household():
        send_interactions_removeall_msg(sim, immediate=True)


def clearing():
    """Messages that take every object and Sim off the screen. The household and Sim records stay.

    A screen carries out messages about a Sim in turn, each waiting for the last to finish. A Sim in the
    middle of something would be removed late, after its replacement had arrived, so reset each one first.

    In our own game a visitor from another household is still waiting to be let in. Until then the screen hides the inside of
    the house, so that has to be taken back too. If the host is waiting to be let in as well, their picture says so.
    """
    def write(distributor, catcher):
        from distributor.ops import ResetObject, SetWallsUpOrDown
        from protocolbuffers.Consts_pb2 import MGR_OBJECT, MGR_SOCIAL_GROUP
        there = [obj for obj in catcher.get_objects_in_view_gen()
                 if getattr(getattr(obj, 'manager', None), 'id', None) in (MGR_OBJECT, MGR_SOCIAL_GROUP)]
        for obj in there:
            if obj.manager.id == MGR_OBJECT:
                distributor.journal.add(obj, ResetObject(obj.id))
        distributor.process()
        for obj in reversed(there):
            op = obj.get_delete_op()
            if op is not None:
                distributor.journal.add(obj, op)
        distributor.add_op_with_no_owner(SetWallsUpOrDown(False))
    return _caught(write)
