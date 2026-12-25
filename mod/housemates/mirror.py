"""Two screens, one game.

The host's game runs the Sims. The joiner's own game is held still: its screen
shows the host's messages, and its commands (clicks, menus, buttons) are sent
to the host, which runs them for the joiner's Sim and answers only the joiner.

Both sides say which lot they are on. When it is the same lot, the host sends
the whole view and then every change. handover.py covers what the joiner's game
has to do for itself: loading a lot, building and Create a Sim.
"""
import contextlib
import copy
import functools
import gc
import inspect
import io
import operator
import os
import re
import sys
import time
import traceback

from housemates.apart import KINDS as APART_KINDS, SECONDS_BETWEEN_EXCUSES, SECONDS_OF_WAITING, SECONDS_TO_WONDER, THEIR_QUESTION, THEIR_WINDOW, Apart
from housemates.autosaves import Autosaves, Beside
from housemates.callers import Callers
from housemates.chat import Chat, clean
from housemates.homes import Homes
from housemates.mods import Mods
from housemates.saving import Saving
from housemates.showers import Showers
from housemates.handover import CREATE_A_SIM, Handover, new_token
from housemates.spool import PROTOCOL

HOST, JOIN, ALONE = 'host', 'join', 'alone'     # alone: with the menu buttons, until the player picks another
SECONDS_BETWEEN_HERES = 1.0
SECONDS_BETWEEN_MATCHES = 5.0
LOST_AFTER_SECONDS = 8.0
SECONDS_TO_REMIND = 45.0        # and then twice as long each time. A note is gone after 15 seconds, and then nothing says why time stands still
SECONDS_TO_BE_FETCHED = 20.0    # after Create a Sim: a lot of our own, and then often a second loading screen into the host's
SECONDS_OF_LOADING = 120.0      # ours take 8 to 20. Seen once in a hundred: one that never ended, without an error
SECONDS_AFTER_LETTING_GO = 3.0  # see _note_lift
SECONDS_TO_SET_OFF = 30.0       # from our order until their lot closes. Later than that it is a trip of their own
LONGEST_LOADING_SECONDS = 1800.0    # the same while they are in a loading screen, on the map or in Create a Sim, which all are silent
GONE = 'The connection to the other player is gone. It comes back by itself if it can. '
LEFT = 'The other player has gone to their main menu. '
CLOSED = 'The other player has left the game. '
BACK = 'The other player is connected again.'
# These don't need our player's attention, and are still true if they show late.
CALM = BACK, 'The other player took you along', 'You play your own household here', 'You are on your own lot now', 'You are playing together again. Save'
SLOW_MS = 150       # both games answer once in each of their turns, which alone makes 30 to 70
SECONDS_FOR_THE_MENU = 6.0      # it repeats the choice every two
SECONDS_UNHEARD = 20.0     # what we said just before that may never have arrived

# Run on the joiner's own game: which Sim that screen follows, and saving, which there writes nothing
# (see world.py) but lets the screen finish what it asked for.
LOCAL_COMMANDS = ('sims.set_active', 'sims.set_next', 'housemates.play', 'housemates.help')
LOCAL_PREFIXES = ('persistence.',)
# How a screen holds the game still while one of its menus is open. These beat every play button.
MENU_PAUSES = {'clock.request_pause': True, 'clock.pause': True, 'clock.unrequest_pause': False, 'clock.unpause': False}
BUILD_PAUSE = 'clock.build_buy_pause_unpause'
MOST_WINDOWS = 50
NUMBERS = 'zone', 'sim', 'household', 'address', 'active'      # in whatever message: a number, or not there
SECONDS_TO_BE_FOUND = 25.0       # by then a host who is there has been
MOST_ARGUMENTS = 5000            # of a command. Selling many things at once names each of them
LONGEST_TOLD = 600               # letters of a notice from the other computer
WISHES = 'AutoInitRomance_RelChanges'      # "A wants to ask B to be together. Do you want this to happen?", which the game asks B
MENUS = ('Layout Manager Set Modal Visible', 'Dialog Manager Set Dialog Visible')
# Turning cheats on is up to the host. While they are off, the game itself refuses every cheat, the joiner's too.
HOST_COMMANDS = ('testingcheats', 'automationtestingcheats')
# What costs or brings in money right away. The game takes it from the household it plays, and a visitor has a purse of their own.
PURSE_COMMANDS = ('inventory.purchase_picker_response', 'inventory.purchase_picker_response_by_ids', 'inventory.sell_picker_response_by_ids',
                  'inventory.sim_inventory_sell_multiple', 'ui.dialog.pick_result_definiton_and_count', 'horse_competition.start_competition',
                  'sim_competition.start_competition')
PURSE_PREFIXES = ('live_drag.',)
HOST_PREFIXES = ('cheat.',)
# The first orders that put the host's world on a joiner's computer.
ORDERS = ('world', 'go', 'view')
# What the other game only says once its loading screen is over.
SIGNS_OF_PLAY = (None, 'here', 'lot', 'view', 'where', 'status', 'time', 'sim', 'command', 'drop', 'move', 'windows')
# Reports from the joiner's screen about itself. The host's own screen sends the ones that count.
UNSENT_COMMANDS = ('update.camera.information', 'lighting.auto_room_light_status')
UNSENT_PREFIXES = ('animation.',)
# Windows that open for the player whose Sim asked, wherever in the game's code they come from.
PERSONAL_WINDOWS = (
    'TRAVEL_MENU_SHOW', 'TRAVEL_MENU_INFO', 'PHONE_MENU_CREATE', 'SHOW_OBJECT_INVENTORY', 'OPEN_INVENTORY',
    'SHOW_FAMILY_TREE', 'DISPLAY_FAMILY_TREE', 'NOTEBOOK_VIEW', 'BOOK_VIEW', 'DYNAMIC_SIGN_VIEW', 'SHOW_BILLS_DIALOG',
    'SPLIT_HOUSEHOLD_DIALOG', 'RETAIL_SUMMARY_DIALOG', 'BUSINESS_SUMMARY_DIALOG', 'RETAIL_BALANCE_TRANSFER_DIALOG',
    'RESTAURANT_SHOW_MENU', 'SELECT_CAREER_UI', 'SHOW_CLUB_INFO_UI', 'ASK_ABOUT_CLUBS_DIALOG', 'TAKE_PHOTO',
    'MAKE_MEMORY_FROM_PHOTO', 'UNIVERSITY_ENROLLMENT_WIZARD', 'COMMUNITY_POLICY_BOARD', 'COMMUNITY_POLICY_ADD_POLICY',
    'UI_LIGHT_COLOR_SHOW', 'SHOW_SOCIAL_MEDIA_DIALOG', 'TOGGLE_SIM_INFO_PANEL', 'TOGGLE_CUSTOM_CAMERA',
    'FOCUS_CAMERA', 'FOCUS_CAMERA_ON_LOT', 'CANCEL_FOCUS_CAMERA', 'INIT_CAMERA_SHAKE')
# News about the household that the game plays. With two households it is none of the other player's business, and their screen would take
# it for news about theirs: after one of these, the joiner saw the host's Sim in their family, and their own housemate gone.
PORTRAITS = 'SELECTABLE_SIMS_UPDATE'
HOUSEHOLD_NEWS = (PORTRAITS, 'SET_PHONE_SILENCE', 'TOGGLE_PHONE_BADGE', 'MSG_CALENDAR_UPDATE')
# An item on a player's cursor. The other player's screen would pick it up too, and then cancel it for both.
DRAGS = ('LIVE_DRAG_START', 'LIVE_DRAG_END', 'LIVE_DRAG_CANCEL')
# Game code whose messages are an answer to one player rather than news about the lot.
ANSWERING_MODULES = ('server_commands.', 'ui.')


def numbers(value, count):
    return isinstance(value, list) and len(value) == count and all(type(n) in (int, float) and abs(n) < 1e19 for n in value)


def find_commands():
    """{name: (function the game calls, argument spec, cell holding the real function)}

    The game keeps no list of its commands, so look for the functions themselves. It also
    "freezes" its start-up objects, which hides them from the search until they are thawed.
    """
    found = {}
    frozen = gc.get_freeze_count() > 0
    if frozen:
        gc.unfreeze()
    everything = gc.get_objects()
    if frozen:
        gc.freeze()
    for thing in everything:
        if type(thing).__name__ != 'function' or not thing.__name__.startswith('invoke_command ('):
            continue
        cells = dict(zip(thing.__code__.co_freevars, thing.__closure__ or ()))
        if 'name' in cells and 'full_arg_spec' in cells and 'func' in cells:
            found[cells['name'].cell_contents] = (thing, cells['full_arg_spec'].cell_contents, cells['func'])
    return found


def plain(value):
    return value if value is None or isinstance(value, (bool, int, float, str)) else str(value)


def calling_module():
    """The game module that called into us."""
    frame = sys._getframe(1)
    while frame is not None and frame.f_globals.get('__name__', '').startswith('housemates'):
        frame = frame.f_back
    return frame.f_globals.get('__name__', '') if frame is not None else ''


class Mirror(object):
    def __init__(self, role, link, log, world):
        self.role, self.link, self.log, self.world = role, link, log, world
        self.linked = False
        self.breathe = lambda said: None        # lets the connection work, see courier.Life
        self.wired = False          # the helpers of both computers are connected, whatever the games do
        self.warned_alone = False   # joiner: heard that building counts for nothing without the host, since the line dropped
        self.abroad = False         # the world we have loaded is the host's, until the main menu
        self.joined = False         # this game has shown a host's world, so it can't save until it is restarted
        self.zone_id = None         # the lot this game has finished loading
        self.visits = 0             # how many lots it has loaded
        self.streaming = False      # host: the joiner is getting our messages
        self.frozen = False         # joiner: our own game is held still
        self.their_lot = None       # host: the joiner's last 'lot' message
        self.delay, self.slow_for, self.told_slow = None, 0, False      # of the line, in milliseconds there and back
        self.paused_since, self.lot_since, self.told_family = None, 0.0, None
        self.they_load = 0.0        # host: since when they are in the loading screen that we have sent them into
        self.their_save = None      # joiner: which save and household the host has open
        self.last_save = None       # ... and the last time we were connected
        self.evenings = 0           # host: how often a save was opened since the game started
        self.windows = 0            # joiner: windows on our screen that hold the clock
        self.times_lost = 0         # and how often we have lost the host
        self.their_sim_id = None    # the Sim the joiner is playing, as the host knows it
        self.their_session = None   # host: the joiner's game, the last time it said where it is
        self.fits = None            # whether the other game has our version, once we know
        self.menu_is_old = False    # ... which already tells about an update of the game
        self._events = []           # the events the game is starting right now, one inside the other
        self.early = []             # what came up while the game started, all of it for the first lot
        self.remind = None          # joiner: when to say again that there is no connection, and how long to wait after that
        self.missed = None          # the last thing the other game had to say while we were in Create a Sim or a loading screen
        self.news = None            # what to tell our player as soon as there is a lot to tell it on
        self.told_gone = False      # our player has read that the other one is gone
        self.met_at = 0.0           # joiner: when we said that we are connected
        self.warned = None          # what we last said about versions that don't match
        self.building = False       # our own player is in build mode
        self.their_away = False     # the other game is loading, so silence is expected
        self.walls = None           # a fingerprint of this lot's walls and floors
        self.homes, self.autosaves = Homes(self), Autosaves(link.folder if link is not None else '', self.log)
        self.beside = Beside(link.folder if link is not None else '', self.log)
        self.callers, self.saving, self.mods, self.chat = Callers(self), Saving(self), Mods(self), Chat(self)
        self.showers = Showers(self)
        self.elsewhere = {}         # joiner: {host: what they still have to get from us}, until we are back with them
        self.partner = None         # host: which computer played with us last
        self.handover = Handover(self, world)
        self.apart = Apart(self)
        self._each_told = False     # host: what the game says right now it also says to the other player's Sim
        self._stands = None         # host: (who can't see the window that holds the clock, when to tell them, whether we did)
        self._excused = {}          # host: {who pressed play: when they may hear again why time stands still}
        self._their_pauses = []     # host: the joiner's open menus, [(their lot, the pause)]
        self._walking_off = False   # the joiner's Sim is being taken off the lot
        self._lent = None           # while the joiner has the game's one client: the Sim our own player has
        self._their_client = {'_choice_menu': None, '_interaction_parameters': {}, '_live_drag_objects': [],
                              '_live_drag_is_stack': False, '_live_drag_sell_dialog_active': False}
        self._no_drag = copy.deepcopy(self._their_client)
        self._target = None         # who the messages being made right now are for; None is both
        self._strictly = False      # ... even the ones that normally go to both
        self._commands = None
        self._command_names = {}
        self._skip_command = False
        self._on_screen = {}        # joiner: what the host has put there {(manager, object): delete type}
        self._drop = None           # joiner: what our player is just putting down, until the engine has said where exactly
        self._twin = None           # joiner: our own game's stand-in for an item on the cursor that it doesn't know
        self._stood = set()         # joiner: what we have put in its place in our own game, see _stand
        self._held_own = None       # joiner: the live_drag_component we marked, see _hold_own
        self._lifted = None         # joiner: what our player took from its spot in the room, and what the engine did with it [number, names]
        self._stand_ins = {}        # joiner: the same for furniture that came after the picture began {number: object}
        self._copied = None         # host: (which copy of the lot the joiner has, the numbers of everything that was on it)
        self._told_things = set()   # host: the numbers of everything on the lot that the joiner's own game knows
        self._they_hold = None      # host: what the joiner has picked up last, until it is put down
        self._last_clock = None     # joiner: the host's last clock message
        self._next_here = self._next_match = self._last_heard = self._last_answer = 0.0
        self._ids = None
        self._send = None           # the game's own omega.send
        self._done = set()          # hooks already in place
        self.told_own = False       # joiner: that what they play before the host is there has to be saved first
        self.choice = None          # what was clicked on the main menu, if it has our buttons
        self._troubles = 0
        world.tell = lambda text: self.tell(text)

    # --- set-up --------------------------------------------------------------
    def install(self):
        """Put our hooks in the game. Safe to call again: only missing ones are added."""
        import build_buy
        import objects.system
        import omega
        import server_commands.live_drag_commands
        import sims4.commands
        from careers.career_base import CareerBase
        from clock import GameClock
        from distributor.system import Distributor
        from drama_scheduler.drama_scheduler import DramaScheduleService
        from horse_competitions.hc_service import HorseCompetitionService
        from interactions.privacy import LateShooLiability, Privacy, ShooLiability
        import services
        from objects.components.live_drag_component import LiveDragComponent
        from objects.components.sim_inventory_component import SimInventoryComponent
        from relationships.data.bidirectional_relationship_data import BidirectionalRelationshipData
        from server.live_drag_tuning import LiveDragLocation
        from server.client import Client
        from sim_competitions.sim_competition_service import SimCompetitionService
        from sims.household import Household
        from sims.sim import Sim
        from sims.sim_info import SimInfo
        from sims.sim_info_manager import SimInfoManager
        from ui.ui_dialog_notification import UiDialogNotification
        from ui.ui_dialog_picker import UiMapViewPicker
        from ui.ui_dialog_service import UiDialogService
        from world.travel_tuning import TravelSimLiability
        from zone import Zone
        self._send = self._send or omega.send
        if self._once('client_cheat'):      # a joiner who is apart opens Create a Sim too
            self._catch_client_commands(sims4.commands)
        if self.role == HOST:
            self._wrap(Client, 'send_message', '_host_send_message')
            self._wrap(Distributor, 'add_event', '_host_add_event')
            self._wrap(Distributor, 'add_op_with_no_owner', '_host_add_op_alone')
            self._wrap(UiDialogService, 'dialog_show', '_host_dialog_show')
            self._wrap(DramaScheduleService, '_run_node', '_host_event')
            self._wrap(DramaScheduleService, 'run_node', '_host_event')
            self._wrap(UiDialogNotification, 'distribute_dialog', '_host_notify')
            self._wrap(UiMapViewPicker, 'distribute_dialog', '_host_show_map')
            self._wrap(HorseCompetitionService, '_end_competition', '_host_gives_prize')
            self._wrap(SimCompetitionService, 'end_competition', '_host_gives_prize')
            self._wrap(BidirectionalRelationshipData, 'show_bit_added_dialog', '_host_tells_each')
            self._wrap(BidirectionalRelationshipData, 'show_bit_removed_dialog', '_host_tells_each')
            self._their_client.setdefault('_live_drag_start_system', LiveDragLocation.INVALID)
            if self._once('SimInfo.is_npc'):
                self._let_visitors_play(SimInfo, Household)
            self._wrap(LiveDragComponent, 'resolve_live_drag_household_permission', '_may_drag')
            if self._once('Sim.is_selected'):
                selected = Sim.is_selected.fget
                # The game holds back a selected Sim's own ideas and sends it extra news. Both players' Sims count.
                Sim.is_selected = property(
                    lambda sim: selected(sim) or (self.streaming and sim.id == self.their_sim_id and not self._walking_off))
        elif self.role == JOIN:
            self._wrap(Client, 'send_message', '_join_send_message')
            self._wrap(server_commands.live_drag_commands, 'c_api_live_drag_end', '_join_drops')
            self._wrap(build_buy, 'c_api_set_object_location_ex', '_join_places')
            self._wrap(build_buy, 'c_api_set_object_location', '_join_moves')
            self._wrap(objects.system, 'c_api_set_parent_object', '_join_slots')
            self._wrap(objects.system, 'c_api_reset_object', '_join_resets')
            self._wrap(objects.system, 'c_api_clear_parent_object', '_join_unslots')
            self._wrap(objects.system, 'c_api_get_all_children_gen', '_join_sees_on')
            self._wrap(Client, 'end_live_drag', '_join_ends_drag')
        if self._once('commands'):
            self._catch_commands(sims4.commands)
        if self._once('chat'):
            self.chat.install()
        self.apart.install()
        self._wrap(DramaScheduleService, '_run_node', 'callers.ring')
        self._wrap(CareerBase, '_get_common_performance_change', 'homes.job_goals')
        self._wrap(ShooLiability, 'release', 'showers.not_gone')
        self._wrap(LateShooLiability, 'release', 'showers.not_gone')
        self._wrap(Privacy, '_route_sim_away', 'showers.send_away')
        self._wrap(Zone, 'on_loading_screen_animation_finished', '_lot_ready')
        self._wrap(Zone, 'on_teardown', '_lot_closing')
        self._wrap(Zone, 'on_build_buy_enter', '_build_opened')
        self._wrap(Zone, 'on_build_buy_exit', '_build_closed')
        self._wrap(GameClock, 'set_clock_speed', '_set_speed')
        self._wrap(SimInfoManager, 'add_sims_to_zone', '_add_travellers')
        self._wrap(SimInventoryComponent, '_should_create_object', '_keeps_thing')
        self._wrap(TravelSimLiability, '_travel_sim', '_sim_walks_off')
        self._wrap(SimInfo, 'send_travel_switch_to_zone_op', '_switch_lots')
        if self._once('main menu'):
            entered = services.on_enter_main_menu

            @functools.wraps(entered)
            def on_enter_main_menu(*args, **kwargs):
                self.handover.main_menu()
                return entered(*args, **kwargs)
            services.on_enter_main_menu = on_enter_main_menu

    def _let_visitors_play(self, SimInfo, Household):
        """The game asks in some 260 places whether a Sim is an NPC: before it lets needs and skills change as they do for a
        played Sim, runs a job for real, sends anybody home after a while, or tells the screen. The joiner's Sims who visit us
        are none, although their household isn't the one our game plays. While the joiner sells something it is the other way
        round (see _as_joiner), and ours are none.
        """
        field, selectable, client_of = SimInfo.is_npc, SimInfo.is_selectable.fget, Household.client.fget
        npc = field._get
        ours = lambda info: self._lent is not None and info.household_id == self.homes.ours
        field._get = lambda info: npc(info) and info.id not in self.homes.visiting and not ours(info)
        SimInfo.is_selectable = property(lambda info: selectable(info) or info.id in self.homes.visiting or (
            ours(info) and info in self._client().selectable_sims))

        def client(household):
            found = client_of(household)
            if found is None and self.homes.visiting and household.id in (self.homes.ours, self.homes.joins_as()):
                return self._client()
            return found
        Household.client = property(client)

    def _may_drag(self, original, component):
        """Nobody may move what belongs to an NPC. A visitor's things are theirs to put down."""
        original(component)
        if self.homes.visiting and component._get_effective_live_drag_household_id() == self.homes.joins_as():
            from objects.components.live_drag_component import LiveDragPermission
            component.update_permission(LiveDragPermission.HOUSEHOLD, True)

    def _keeps_thing(self, original, component, definition_id):
        """Medals and the like are left out of a neighbour's pockets while a lot loads. Not out of the other player's."""
        import services
        household = getattr(component.owner, 'household', None)
        if household is None or not self.homes.both_play(household.id, services.active_household_id()):
            return original(component, definition_id)
        return services.inventory_manager().is_inventory_item_available(services.definition_manager().get(definition_id))

    def _plays(self, info, client):
        """Host: whether the joiner may give this Sim orders."""
        return info is not None and (info.household_id == client.household_id or info.id in self.homes.visiting)

    def switch(self, role):
        """Take another side without restarting. Hooks for the old one do nothing once the role is gone."""
        if self.frozen:
            self._release(self._client())
        self.link.receive()         # said to who we were
        self.linked = self.streaming = self.frozen = self.their_away = False
        self.their_lot = self.their_session = self.warned = self.fits = None
        self.role, self._commands = role, None
        self.world.forget()
        self.handover.put_by()
        self.saving.switched()
        self.homes, self.handover, self.apart = Homes(self), Handover(self, self.world), Apart(self)
        self.handover.token = new_token()
        if role != ALONE:
            self.install()
            self.commands()
        if role == HOST and self.zone_id is not None:
            self.homes.settle()     # with the menu buttons the lot is there before the role is

    def _once(self, hook):
        if hook in self._done:
            return False
        self._done.add(hook)
        return True

    def _catch_commands(self, commands):
        """Every command reads its arguments, then asks whether it may run. Step in at both points."""
        parse_args, available = commands.parse_args, commands.is_command_available

        @functools.wraps(parse_args)
        def parse(spec, args, account):
            name = self._command_names.get(id(spec))
            if self.chat.caught(name, args):
                self._skip_command = True
                return list(args)
            if self.role == HOST:
                pass
            elif not self.frozen:
                self._count_windows(name, args)
            elif self._forward(spec, args):
                self._skip_command = True
                return list(args)
            return parse_args(spec, args, account)

        @functools.wraps(available)
        def is_available(*args, **kwargs):
            if self._skip_command:
                self._skip_command = False
                return False
            return available(*args, **kwargs)
        commands.parse_args, commands.is_command_available = parse, is_available

    def _wrap(self, cls, name, replacement):
        """Put our method `replacement` in front of the game's. It is handed the original to call.

        What was a class method stays one. Other mods hook the same functions, and look at that to know what they get.
        """
        if not self._once('%s.%s: %s' % (cls.__name__, name, replacement)):
            return
        original, raw = getattr(cls, name), inspect.getattr_static(cls, name)
        mirror = self

        def run(original, *args, **kwargs):
            called = []

            def game(*args, **kwargs):
                called.append(True)
                return original(*args, **kwargs)
            try:
                return operator.attrgetter(replacement)(mirror)(game, *args, **kwargs)
            except Exception:
                if called:
                    raise           # the game's own error, or too late to start over
                mirror.trouble()
                return original(*args, **kwargs)

        if inspect.ismethod(original):
            @functools.wraps(original)
            def wrapper(cls, *args, **kwargs):
                ours = raw.__get__(None, cls) if isinstance(raw, classmethod) else original
                return run(ours, *args, **kwargs)
            wrapper = classmethod(wrapper)
        else:
            @functools.wraps(original)
            def wrapper(*args, **kwargs):
                return run(original, *args, **kwargs)
            if isinstance(raw, staticmethod):
                wrapper = staticmethod(wrapper)
        setattr(cls, name, wrapper)

    def trouble(self):
        """Our mistake: note it, and let the game carry on without us."""
        self._troubles += 1
        if self._troubles <= 20:
            self.log(traceback.format_exc())

    @property
    def ids(self):
        if self._ids is None:
            from protocolbuffers import Consts_pb2, DistributorOps_pb2
            types = DistributorOps_pb2.Operation
            self._ids = {'view': Consts_pb2.MSG_OBJECTS_VIEW_UPDATE, 'travel': Consts_pb2.MSG_TRAVEL_SIMS_TO_ZONE,
                         'client': Consts_pb2.MGR_CLIENT, 'time': types.SET_GAME_TIME,
                         'moving out': Consts_pb2.MSG_MOVE_IN_MOVE_OUT,
                         'object': Consts_pb2.MGR_OBJECT, 'sim info': Consts_pb2.MGR_SIM_INFO,
                         'saving': (Consts_pb2.MSG_GAME_SAVE_COMPLETE, Consts_pb2.MSG_GAME_SAVE_LOCK_UNLOCK),
                         'personal': {getattr(types, name) for name in PERSONAL_WINDOWS if hasattr(types, name)},
                         'drags': {getattr(types, name) for name in DRAGS}, 'drag start': getattr(types, DRAGS[0]),
                         'household': {getattr(types, name) for name in HOUSEHOLD_NEWS if hasattr(types, name)},
                         'portraits': getattr(types, PORTRAITS, None),
                         'moves': (types.TRAVEL_BRING_TO_ZONE, types.TRAVEL_SWITCH_TO_ZONE,
                                   types.TRAVEL_LIVE_TO_NHD_TO_LIVE),
                         'object delete': types.OBJECT_DELETE, 'object reset': types.OBJECT_RESET,
                         'creates': {types.OBJECT_CREATE: types.OBJECT_DELETE,
                                     types.SOCIAL_GROUP_CREATE: types.SOCIAL_GROUP_DELETE}}
        return self._ids

    def commands(self):
        if self._commands is None:
            self._commands = find_commands()
            self._command_names = {id(spec): name for name, (_run, spec, _cell) in self._commands.items()}
            if self.role == HOST:
                for _run, _spec, cell in self._commands.values():
                    cell.cell_contents = self._as_host(cell.cell_contents)
            self.log('%d commands found' % len(self._commands))
        return self._commands

    def _as_host(self, func):
        """Commands not sent by the joiner: from the host's own screen, or from an action a Sim is doing."""
        if getattr(func, 'housemates', False):
            return func

        @functools.wraps(func)
        def run(*args, **kwargs):
            if not self.streaming or self._target is not None:
                return func(*args, **kwargs)
            sim_id = self._running_sim_id()
            who = HOST if sim_id is None else self._player_of(sim_id)
            if who == JOIN:
                with self._as_joiner(self._client()):
                    return func(*args, **kwargs)
            with self._for(who):
                return func(*args, **kwargs)
        run.housemates = True
        return run

    def _catch_client_commands(self, commands):
        """The game can order its own screen about, for example into Create a Sim. Send that to the right screen."""
        original = commands.client_cheat

        @functools.wraps(original)
        def client_cheat(text, connection, *args, **kwargs):
            if self.role == HOST and self.streaming and (self._target or self._player_of(self._running_sim_id())) == JOIN:
                self.handover.lend('cas', text=plain(text))
                return None
            if isinstance(text, str) and CREATE_A_SIM.match(text):
                self.apart.dress()
                self.handover.dress()
            return original(text, connection, *args, **kwargs)
        commands.client_cheat = client_cheat

    @staticmethod
    def _client():
        import services
        manager = services.client_manager()
        return manager.get_first_client() if manager else None

    @staticmethod
    def _clock():
        import services
        return services.game_clock_service()

    # --- which lot -----------------------------------------------------------
    def _lot_ready(self, original, zone, *args, **kwargs):
        result = original(zone, *args, **kwargs)
        self.zone_id, self.visits, self.building = zone.id, self.visits + 1, False
        self.walls = self.world.walls(zone.id)
        self.log('on lot %d' % zone.id)
        self.lot_since, self.paused_since = time.time(), None       # Create a Sim ends like this too, and the clock need not have run since
        self.apart.put_in = False
        self._lifted = self._held_own = None        # what they moved went with the old lot
        self._stood.clear()
        opened, self.world.opened = self.world.opened, None
        if opened:
            self.saving.opened(opened)
        if self.role != ALONE:
            self.commands()
        if self.linked:
            self._pause()           # nobody starts without the other, and a joiner's own Sims never play
        if not self.handover.on_lot():
            self._say_lot()
            self._match_lots()
        return result

    def _lot_closing(self, original, zone, *args, **kwargs):
        try:
            self._say_goodbye()
        except Exception:
            self.trouble()          # the lot closes all the same, and a game that stayed frozen would never load the next one
        self.world.travelling = False
        self.zone_id, self.their_lot, self.streaming, self.frozen = None, None, False, False
        self._on_screen.clear()
        self._stand_ins, self._twin, self._they_hold = {}, None, None       # gone with the lot
        self.windows = 0            # they close with the lot, without a word
        return original(zone, *args, **kwargs)

    def _say_goodbye(self):
        if self.linked and self.zone_id is not None:
            self.link.send({'t': 'away', **({'merging': True} if self.apart.merging is not None or self.apart.put_in else
                                            {'together': True} if self.handover.took is not None else
                                            {'built': True} if self.handover.putting_in else
                                            {'cas': True} if self.apart.opening_cas() else {})})
        self.handover.left()
        if self.abroad:
            self.autosaves.stay = True
            self.autosaves.set_aside()      # our player may load another household by hand, and the game writes its autosave then
        if not self.world.travelling:
            self.link.send({'t': 'closing'})        # for our own helper: if the game ends now, our player wanted that
        self.breathe(True)      # if it does, there is no other turn to send this in

    def _add_travellers(self, original, manager, sim_ids, *args, **kwargs):
        return original(manager, self.handover.arriving(sim_ids), *args, **kwargs)

    def _sim_walks_off(self, original, trip):
        """A Sim leaves while others of the household stay. The game lets them go alone, but a player goes with their Sim."""
        info = trip.sim_info
        if not self.linked or self.frozen or self.zone_id is None or trip.to_zone_id == self.zone_id:
            return original(trip)
        if info.id == self.our_sim_id() and self.apart.instance(info) is not None:
            return trip.travel_player()
        if not self.streaming or info.id != self.their_sim_id:
            return original(trip)
        going = {info.id} | {sim.sim_id for sim in trip.additional_sims}
        work = self.apart.work_is_near(info)
        self._walking_off = True        # or the game picks another Sim for our own player
        try:
            original(trip)
        finally:
            self._walking_off = False
        self.handover.split_later(trip.to_zone_id, going, work=work)

    def _switch_lots(self, original, info, *args, **kwargs):
        """A player takes over a Sim who is somewhere else, so their screen goes there. The other player's does not."""
        if self.apart.on and self.apart.theirs(info.id):       # or what we do with them would be lost
            self.tell(self.apart.why_not(info))
            return None
        if self.apart.on and info.id in self.apart.guests:      # our game has them at home, and yet they could not be there
            self.tell('%s is visiting the other player right now. Travel there to meet them, or wait until they are home again.'
                      % self.apart.name(info))
            return None
        who = self._target or self._player_of(self._running_sim_id())
        if not self.streaming or who != JOIN:
            return original(info, *args, **kwargs)
        zone_id = kwargs.get('zone_id', args[0] if args else info.zone_id)
        if zone_id and zone_id != self.zone_id and info.id != self.our_sim_id():
            self.their_sim_id = info.id
            self.handover.split_later(zone_id, {info.id})

    def _say_lot(self):
        """Joiner: tell the host where we are, unless we are about to leave or busy on our own."""
        if self.zone_id is None:
            return      # between lots the game has no players to ask about
        client, handover = self._client(), self.handover
        ready = client is not None and handover.errand is None and not self.apart.on and \
            not handover.going and not handover.wandering and handover.next_go is None and time.time() > handover.no_room
        if self.role == JOIN and self.linked and ready:
            info = client.active_sim_info
            self.their_sim_id = info.id if info is not None else None
            visit = '%s %d' % (self.link.session, self.visits)
            self.link.send({'t': 'lot', 'zone': self.zone_id, 'visit': visit, 'token': handover.token,
                            'household': client.household_id, 'sim': self.their_sim_id,
                            'protocol': PROTOCOL, 'game': self.game_version(), 'mods': self.mods.fingerprint(),
                            'owes': handover.owed is not None, 'lost': self.times_lost})

    def game_version(self):
        """The game's version without its last number, which is different on Mac and Windows."""
        try:
            with io.open(os.path.join(os.path.dirname(self.link.folder), 'GameVersion.txt'), 'rb') as f:
                return '.'.join(re.search(r'\d+(\.\d+)+', f.read().decode('ascii', 'ignore')).group(0).split('.')[:3])
        except (IOError, OSError, AttributeError):
            return None

    def _fits(self, message):
        """Whether the two games can play together. The players are told once if not."""
        ours, theirs = self.game_version(), message.get('game')
        problem = None
        if message.get('protocol') != PROTOCOL:
            problem = 'The two computers have different versions of Housemates. Close both games and put the same one on both.'
        elif ours and theirs and ours != theirs:
            problem = 'The Sims 4 is version %s here and %s on the other computer. Update both, or things may go wrong.' % (
                ours, theirs)
        if problem != self.warned:
            self.warned = problem
            if problem:
                self.tell(problem)
                self.link.send({'t': 'tell', 'text': problem if message.get('protocol') != PROTOCOL else
                                'The Sims 4 is version %s here and %s on the other computer. Update both, or things may go wrong.' % (theirs, ours)})
        if message.get('protocol') == PROTOCOL:
            self.mods.heard(message.get('mods'))
        self.fits = message.get('protocol') == PROTOCOL
        return self.fits

    def _match_lots(self):
        """Host: start the view if the joiner has loaded this lot from our world, or have them do that."""
        import services
        client, handover, theirs = self._client(), self.handover, self.their_lot
        if self.role != HOST or not self.linked or self.zone_id is None or client is None:
            return
        if self.choice is not None and self.choice.at_menu and time.time() - self.lot_since < SECONDS_FOR_THE_MENU:
            return      # the menu has not said yet what our player clicked this time. It may have been Load Game, to play alone
        if handover.loan or handover.going or handover.swap_back or self.apart.on or self.apart.pending:
            return
        if theirs is None:
            if not self.their_away:
                self.link.send({'t': 'where', 'protocol': PROTOCOL, 'game': self.game_version(),
                                'mods': self.mods.fingerprint(), 'save': '%s/%s' % (self.world.current, client.household_id),
                                'evening': '%s %d' % (getattr(self.link, 'session', ''), self.evenings)})
        elif self.apart.stuck:
            pass        # whatever they do together now would be undone once that copy is in
        elif theirs.get('visit') == handover.fetched_visit:
            pass        # said before it was told to load another lot
        elif self._their_sim_is_out(theirs):
            self.their_sim_id = theirs.get('sim')
            self.apart.split(services.sim_info_manager().get(self.their_sim_id).zone_id, [self.their_sim_id])
        elif self.homes.moved_meanwhile() or self.homes.living_apart():     # as they are this second, see Homes.watch
            self.their_sim_id = theirs.get('sim')
            self.apart.live_apart()
        else:
            same = theirs.get('household') == self.homes.joins_as()
            # who joins during a visit comes from their own save, where they may last have played one of ours
            people = sorted(self.homes.visiting) or [theirs.get('sim') if same else self._sim_for_joiner(theirs.get('sim'))]
            self.their_sim_id = theirs.get('sim') if theirs.get('sim') in people else people[0]
            self.explain_family(theirs, same, people)
            if not same:
                handover.fetch()
                return
            here = theirs.get('zone') == self.zone_id
            if here and theirs.get('token') == handover.token:
                self._start_view()
            elif not handover.fetch() and here:
                self.log('the joiner has some other copy of this lot, showing it anyway')
                self._start_view()

    def explain_family(self, theirs, same, people):
        """Once for each meeting: why the joiner doesn't get the family they come from, or why both have the same Sim."""
        if self.told_family == (self.their_session, self.visits) or self.homes.note() is not None:
            return
        self.told_family = self.their_session, self.visits
        if not same and theirs.get('household') and self.homes.exists(theirs['household']):
            self.link.send({'t': 'tell', 'text': 'You are in the host\'s household now, because the two of you don\'t have separate ones in their save '
                                                 'yet. For one of your own, your Sim has to move out while you play together.'})
        if people == [self.our_sim_id()]:
            import services
            text = 'There is only one Sim in this household, so you both have the same one. Add another in Create a Sim, or have somebody move in.' \
                if len(services.active_household() or ()) < 2 else \
                'You both play the same Sim right now. If one of you clicks the portrait of another Sim, each has their own.'
            self.tell(text)
            self.link.send({'t': 'tell', 'text': text})

    def _their_sim_is_out(self, theirs):
        """In one household: the Sim they play is on another lot, for instance because the game was saved while we were apart."""
        import services
        info = services.sim_info_manager().get(theirs.get('sim')) if theirs.get('sim') else None
        if info is None or self.homes.note() is not None or info.id == self.our_sim_id() or self.apart.instance(info) or \
                time.time() < self.apart.next_split or info.household_id != self._client().household_id:
            return False
        return bool(info.zone_id) and info.zone_id != self.zone_id and \
            services.get_persistence_service().get_zone_proto_buff(info.zone_id) is not None

    def _sim_for_joiner(self, sim_id):
        """They come from another household, for instance because our save is older than their move. Their Sim if it lives here,
        else anyone but ours."""
        import services
        ours, house = self.our_sim_id(), [info.id for info in services.active_household() or ()]
        return sim_id if sim_id in house and sim_id != ours else next((other for other in house if other != ours), ours)

    def _start_view(self):
        from housemates import view
        self.streaming = False
        import services
        manager = services.sim_info_manager()
        guests = [sim for sim in (self.apart.instance(manager.get(sim_id)) for sim_id in self.homes.visiting) if sim is not None]
        self.homes.open_pockets()
        messages = view.snapshot() + view.queues(guests) + view.inventories(guests or view._household())
        self.link.send({'t': 'view', 'zone': self.zone_id})
        size = 0
        for msg_id, message in messages:
            size += self._copy(msg_id, message)
        if self._copied is None or self._copied[0] != self.handover.token:      # else it is still the copy they got before a short break
            self._copied = self.handover.token, frozenset(thing.id for thing in self._things())
        self._told_things, self._they_hold = set(self._copied[1]), None
        self.streaming, self.homes.row = True, None
        self._clock()._sync_clock_and_broadcast_gameclock(immediate=True)
        self.log('view started: %d bytes' % size)

    def _pause(self):
        from clock import ClockSpeedMode
        self._clock().set_clock_speed(ClockSpeedMode.PAUSED, reason='Housemates', immediate=True)

    # --- host: what goes to which screen ------------------------------------
    @contextlib.contextmanager
    def _for(self, who, strictly=False):
        before = self._target, self._strictly
        self._target, self._strictly = who, strictly
        try:
            yield
        finally:
            self._target, self._strictly = before

    def _copy(self, msg_id, msg):
        """Send a message to the joiner, minus the host's own client and orders to go elsewhere. Returns its size."""
        if msg_id == self.ids.get('moving out'):
            return 0        # they get a fresh copy of the world to do that in, see homes.py
        if msg_id == self.ids['view']:
            client, moves = self.ids['client'], self.ids['moves']
            mine = [i for i, entry in enumerate(msg.entries)
                    if entry.primary_channel.id.manager_id == client
                    or any(op.type in moves for op in entry.operation_list.operations)]
            if mine:
                copy = type(msg)()
                copy.CopyFrom(msg)
                for i in reversed(mine):
                    del copy.entries[i]
                msg = copy
                if not msg.entries:
                    return 0
        data = msg.SerializeToString()
        self.link.send_screen(msg_id, data)
        return len(data)

    def _host_send_message(self, original, client, msg_id, msg):
        if msg_id == self.ids['travel'] and self.apart.call_ahead(msg):
            return None
        if msg_id == self.ids['travel']:
            self.apart.not_along(msg)
        if not self.streaming:
            return original(client, msg_id, msg)
        if msg_id == self.ids['travel']:
            return original(client, msg_id, msg) if self.handover.leaving(client, msg) else None
        shared = self._target is None or (not self._strictly and msg_id == self.ids['view'])
        if shared or self._target == JOIN:
            self._copy(msg_id, msg)
        if shared or self._target == HOST:
            return original(client, msg_id, msg)
        return None

    def _host_add_event(self, original, distributor, msg_id, msg, *args, **kwargs):
        """Events normally wait for the end of the tick. One player's are sent now, while we know whose they are."""
        who = HOST if msg_id in self.ids['saving'] else self._target
        if not self.streaming or who is None or msg_id == self.ids['travel'] or distributor.client is None:
            return original(distributor, msg_id, msg, *args, **kwargs)
        with self._for(who):
            distributor.client.send_message(msg_id, msg)
        return None

    def _host_add_op_alone(self, original, distributor, op, *args, **kwargs):
        """Messages about nothing in particular: the camera, answers to a button, and news about the lot."""
        if self.streaming and distributor.client is not None:
            module, who, kind = calling_module(), self._target, self._type_of(op)
            if kind in self.ids['drags']:
                who = who or HOST       # the joiner's come from their orders, so we know those
                if who == JOIN and kind == self.ids['drag start']:
                    self._say_cursor(op)
            elif kind in self.ids['household'] and self.homes.visiting:
                if kind != self.ids['portraits']:
                    who = who or HOST
                elif not self.homes.showing_row:
                    who = HOST          # even if an order of the joiner's has set it off
                elif self.homes.new_row(self._data_of(op)):
                    who = JOIN
                else:
                    return None
            elif module == 'camera':
                who = who or self._player_of(self._running_sim_id()) or HOST
            elif module.startswith('interactions.'):
                who = who or self._player_of(self._running_sim_id())
            elif kind in self.ids['personal']:
                who = who or self._player_of(self._running_sim_id())
            elif not module.startswith(ANSWERING_MODULES):
                who = None
            if who is not None:
                with self._for(who, strictly=True):
                    distributor.send_op_with_no_owner_immediate(op)
                return None
        return original(distributor, op, *args, **kwargs)

    def _say_cursor(self, op):
        """Host: tell the joiner's game what is about to go on their cursor. See _on_cursor."""
        import services
        thing = services.current_zone().find_object(op.live_drag_object_id)
        if thing is not None:
            self._say_furniture()
            stands = None
            if not thing.is_in_inventory():
                where, parent = thing.location, thing.parent
                parent = getattr(parent, 'part_owner', None) or parent      # a seat of a sofa, say
                stands = self._drop_of(thing.id, where.routing_surface, where.transform, getattr(parent, 'id', 0), None, where.slot_hash or 0)
            self.link.send({'t': 'cursor', 'item': thing.id, 'what': thing.definition.id, 'state': thing.state_index or 0, 'stands': stands})

    @staticmethod
    def _things():
        import services
        return [thing for thing in list(services.object_manager().valid_objects())
                if not getattr(thing, 'is_sim', False) and not thing.is_in_inventory() and getattr(thing, 'is_on_active_lot', bool)()]

    def _say_furniture(self):
        """Host: tell the joiner's game about furniture that wasn't here yet when it got its copy of this lot. See _on_furniture."""
        new = [thing for thing in self._things() if thing.id not in self._told_things]
        self._told_things.update(thing.id for thing in new)
        items = []
        for thing in new:
            if next(iter(thing.get_runtime_slots_gen()), None) is not None:       # something can stand on it
                items.append(dict(self._drop_of(thing.id, thing.routing_surface, thing.transform, 0, None, 0),
                                  what=thing.definition.id, state=thing.state_index or 0))
        for start in range(0, len(items), 100):
            self.link.send({'t': 'furniture', 'items': items[start:start + 100]})

    @staticmethod
    def _type_of(op):
        from protocolbuffers import DistributorOps_pb2
        message = DistributorOps_pb2.Operation()
        op.write(message)
        return message.type

    @staticmethod
    def _data_of(op):
        from protocolbuffers import DistributorOps_pb2
        message = DistributorOps_pb2.Operation()
        op.write(message)
        return message.data

    def _host_dialog_show(self, original, service, dialog, *args, **kwargs):
        if not self.streaming:
            return original(service, dialog, *args, **kwargs)
        if self._target is not None:
            self._untick(dialog, self._target)
            return original(service, dialog, *args, **kwargs)
        who = self._whose(dialog)
        self._untick(dialog, who)
        with self._for(who):
            return original(service, dialog, *args, **kwargs)

    def _untick(self, dialog, who):
        """Who goes along on a trip, or plays or cooks along: the game ticks everybody who came here together, and one quick OK would
        take the other player along against their will. So they are only ticked if our player clicked on them to begin with."""
        if type(dialog).__name__ == 'UiMapViewPicker':
            self.handover.map_of = who, self.visits     # who is choosing where to go
        interaction = getattr(getattr(dialog, '_resolver', None), 'interaction', None)
        if who is None or getattr(interaction, 'default_selection_tests', None) is None:
            return      # in other windows a tick can mean that somebody belongs to something already
        if type(interaction).__name__.startswith('social_'):
            return      # they clicked on somebody and picked that they go somewhere together, also in the list of people they know
        target = getattr(interaction, 'target', None)
        for row in getattr(dialog, 'picker_rows', None) or ():
            sim_id = getattr(row, 'sim_id', None)
            if getattr(row, 'select_default', False) and self._player_of(sim_id) not in (None, who) and getattr(target, 'id', None) != sim_id:
                row.select_default = False
                self.log('%s is not ticked by itself: the other player has them' % sim_id)

    def _event_for(self):
        """The Sim an event is about to ask or tell something, if one is starting right now: a call, an invitation, a sleepover, gossip.

        With one player it doesn't matter whom the game asks about a wish. With two it is up to the one whose Sim has it. Everything
        else is for whoever is asked, also if nobody plays them right now and the one who asks is somebody's Sim."""
        if not self._events:
            return None         # one that broke off may still be noted there
        node = self._processed() or self._events[-1]
        if node is None:
            return None
        try:
            info = node.get_sender_sim_info() if WISHES in type(node).__name__ else node.get_receiver_sim_info()
        except Exception:
            return None
        return getattr(info, 'id', None)

    @staticmethod
    def _processed():
        import services
        return getattr(services.drama_scheduler_service(), '_processing_node', None)

    def _host_event(self, original, *args, **kwargs):
        """The game starts an event. It forgets the one before if that starts another, so we remember it."""
        if self._events:
            self._events[-1] = self._processed() or self._events[-1]
        self._events.append(None)
        try:
            return original(*args, **kwargs)
        finally:
            self._events.pop()

    def _host_notify(self, original, dialog, dialog_type, dialog_msg, *args, **kwargs):
        """A notice about a Sim is normally filed under that Sim and sent to every screen at the end of the tick."""
        from distributor.ops import GenericProtocolBufferOp
        from distributor.system import Distributor
        from protocolbuffers import Distributor_pb2, DistributorOps_pb2
        distributor, owner = Distributor.instance(), dialog.owner
        if not self.streaming or self._target is None or distributor.client is None:
            return original(dialog, dialog_type, dialog_msg, *args, **kwargs)
        message = Distributor_pb2.ViewUpdate()
        entry = message.entries.add()
        place = entry.primary_channel.id
        place.manager_id = place.object_id = 0
        if owner is not None and owner.manager is not None:
            place.object_id = owner.id
            place.manager_id = self.ids['object'] if owner.manager.id == self.ids['sim info'] else owner.manager.id
        GenericProtocolBufferOp(DistributorOps_pb2.Operation.UI_NOTIFICATION_SHOW, dialog_msg).write(
            entry.operation_list.operations.add())
        with self._for(self._target, strictly=True):
            distributor.client.send_message(self.ids['view'], message)
        return None

    def _host_show_map(self, original, dialog, dialog_type, dialog_msg, *args, **kwargs):
        """The map to pick a lot on is filed under a Sim as well. On the wrong screen it stops the clock until someone closes it."""
        from distributor import shared_messages
        from distributor.system import Distributor
        from protocolbuffers import Consts_pb2
        distributor = Distributor.instance()
        if not self.streaming or self._target is None or distributor.client is None:
            return original(dialog, dialog_type, dialog_msg, *args, **kwargs)
        with self._for(self._target, strictly=True):
            distributor.send_op_with_no_owner_immediate(
                shared_messages.create_message_op(dialog_msg, Consts_pb2.MSG_SHOW_MAP_VIEW))
        return None

    def _host_tells_each(self, original, data, bit, sim, other, *args, **kwargs):
        """The game tells every played Sim about a change between two of them, "A broke up with B" and "B broke up with A". So each player
        gets their own, and not both of them twice."""
        them, before = other.get_sim_instance() if other is not None else None, self._each_told
        self._each_told = them is not None and them.is_selectable
        try:
            return original(data, bit, sim, other, *args, **kwargs)
        finally:
            self._each_told = before

    def _they_play(self, sim_id):
        import services
        if type(sim_id) is not int:
            return
        if self.streaming and self.homes.visiting and sim_id not in self.homes.visiting:
            info = services.sim_info_manager().get(sim_id) if type(sim_id) is int else None
            self.link.send({'t': 'tell', 'text': '%s is not here, so nothing you click counts for them. Pick the Sim who is with you '
                                                 'again, or travel to them.' % ('That Sim' if info is None else info.first_name)})
            return
        self.their_sim_id = sim_id

    def _player_of(self, sim_id):
        """Whose Sim this is, or None if they are nobody's or both players picked the same one."""
        if sim_id is None:
            return None
        ours = sim_id == self.our_sim_id()      # not the active one, which is the joiner's while an order of theirs is running
        if sim_id == self.their_sim_id:
            return None if ours else JOIN
        return HOST if ours else None

    def _whose(self, dialog):
        """The player whose Sim a pop-up is about. A question goes to one player, a notice about nobody to both.

        What a Sim of one player says to the Sim of the other is for both. "Invite to Stay the Night" is such a notice: the invited Sim
        says yes by themselves, and their own player would never hear of it."""
        asked, owner = self._event_for(), getattr(getattr(dialog, 'owner', None), 'id', None)
        if asked is not None:
            who = self._player_of(asked) or self._family_of(asked)
            if WISHES not in type(self._processed() or self._events[-1]).__name__ and owner != asked:
                who = self._player_of(owner) or who         # something else came up meanwhile
            if who is not None:
                return who
        sims = list(self._sim_ids(dialog))
        if len({self._player_of(sim_id) for sim_id in sims + list(self._told_ids(dialog))} - {None}) == 2 and not self._asks(dialog) and \
                not self._each_told and not getattr(dialog, 'ui_responses', None):      # a button such as "Open Notebook" is for one
            return None
        for owner in self._player_of, self._family_of:      # a Sim somebody is playing comes before their family
            for sim_id in sims:
                who = owner(sim_id)
                if who is not None:
                    return who
        return HOST if self._asks(dialog) else None

    @staticmethod
    def _asks(dialog):
        try:
            return bool(dialog.has_responses())
        except Exception:
            return True         # better on one screen than a question on both

    @staticmethod
    def _told_ids(dialog):
        """The Sims somebody did something to, if this pop-up comes from an action."""
        resolver = getattr(dialog, '_resolver', None)
        if resolver is not None:
            from interactions import ParticipantType
            try:
                for participant in resolver.get_participants(ParticipantType.TargetSim) or ():
                    yield getattr(participant, 'id', None)
            except Exception:
                pass

    def _family_of(self, sim_id):
        """With two households here, whose family this Sim belongs to. With one, both players decide for it."""
        import services
        if not self.homes.visiting or sim_id is None:
            return None
        info = services.sim_info_manager().get(sim_id)
        if info is None or sim_id == self.their_sim_id or info.household_id not in (self.homes.ours, self.homes.joins_as()):
            return None
        return HOST if info.household_id == self.homes.ours else JOIN

    def _sim_ids(self, dialog):
        yield getattr(getattr(dialog, 'owner', None), 'id', None)
        resolver = getattr(dialog, '_resolver', None)
        if resolver is not None:
            from interactions import ParticipantType
            try:
                for participant in resolver.get_participants(ParticipantType.Actor) or ():
                    yield getattr(participant, 'id', None)
            except Exception:
                pass
        yield getattr(dialog, '_target_sim_id', None)
        yield self._running_sim_id()

    @staticmethod
    def _running_sim_id():
        """The Sim whose action is running right now, if any. The game tags its own messages the same way."""
        import elements
        import reset
        import services
        time_service = services.time_service()
        timeline = time_service.sim_timeline if time_service is not None else None
        element = timeline.get_current_element() if timeline is not None else None
        while element is not None and not isinstance(element, elements.AllElement):
            if isinstance(element, reset.ResettableElement):
                return getattr(element.obj, 'id', None)
            parent = element._parent_handle
            element = parent.element if parent is not None else None
        return None

    # --- host: the joiner's commands ----------------------------------------
    def _run_for_joiner(self, name, args):
        import services
        known = self.commands().get(name) if type(name) is str else None
        client = self._client()
        if known is None or client is None or not isinstance(args, list) or len(args) > MOST_ARGUMENTS or \
                not all(arg is None or type(arg) in (str, int, float, bool) for arg in args):
            return
        if name.lower() in LOCAL_COMMANDS or name.lower().startswith(LOCAL_PREFIXES):
            return      # their screen keeps these to itself, so this was not their screen
        if name.lower() in HOST_COMMANDS or name.lower().startswith(HOST_PREFIXES):
            self.link.send({'t': 'tell', 'text': 'Only the host can turn cheats on.'})
            return
        info = services.sim_info_manager().get(self.their_sim_id) if self.their_sim_id else None
        if not self._plays(info, client):
            return
        if self._menu_pause(name.lower(), args):
            return
        purse = name.lower() in PURSE_COMMANDS or name.lower().startswith(PURSE_PREFIXES) or self._their_client['_live_drag_sell_dialog_active']
        with self._as_joiner(client, purse):
            known[0](*args, _session_id=client.id)
        if name.lower().startswith('live_drag.'):
            self._note_drag(name.lower(), args)
        self._see_moves()

    def _note_drag(self, name, args):
        """Host: remember what the joiner picked up. Something from the room is let go of first and gets its new place after that, or
        the other way round, so letting go in the room forgets nothing yet."""
        item, held = str(args[0]) if args else None, self._their_client['_live_drag_objects']
        if name == 'live_drag.start':
            self._they_hold = next((thing.id for thing in held if str(thing.id) == item), None)
        elif name != 'live_drag.end' or len(args) > 1 and str(args[1]) != '0':
            self._they_hold = None

    def _move_for_joiner(self, message):
        """The joiner moved something from one spot in the room to another. See _join_places."""
        import build_buy
        import services
        client, item, parent = self._client(), message.get('item'), message.get('parent') or 0
        info = services.sim_info_manager().get(self.their_sim_id) if self.their_sim_id else None
        if client is None or not self._plays(info, client):
            return
        (surface, transform), kind = self._place_of(message), message.get('kind')
        if not type(item) is type(parent) is int or not numbers(kind, 2):
            raise ValueError('strange move: %s' % message)
        held, self._they_hold = self._they_hold, None
        zone = services.current_zone()
        thing, under = zone.find_object(item), zone.find_object(parent) if parent else None
        if thing is None or held != item or thing.is_in_inventory():
            return
        if parent and (under is None or self._taken(under, message.get('slot'), thing)):
            return          # it stays where it was, and their screen still shows it there
        with self._as_joiner(client, True):
            build_buy.c_api_set_object_location_ex(services.current_zone_id(), item, surface, transform, parent,
                                                   tuple(int(part) for part in kind), message.get('slot') or 0)

    def _host_gives_prize(self, original, service, which, *more):
        """The prize of a competition goes to the played household as well, whoever won it."""
        entry = which if hasattr(which, 'sim_id') else next((one for one in service._active_competitions if one.situation_id == which), None)
        client = self._client()
        if client is None or not self.streaming or self.their_sim_id not in self.homes.visiting or \
                getattr(entry, 'sim_id', None) not in self.homes.visiting:
            return original(service, which, *more)
        with self._as_joiner(client, True):
            return original(service, which, *more)

    def _drop_for_joiner(self, message):
        """The joiner put an item from an inventory down in the room, in the two steps their engine took (see _join_drops)."""
        import build_buy
        import server_commands.live_drag_commands
        import services
        from server.live_drag_tuning import LiveDragLocation
        self._they_hold = None
        client, item, parent = self._client(), message.get('item'), message.get('parent') or 0
        info = services.sim_info_manager().get(self.their_sim_id) if self.their_sim_id else None
        if client is None or not self._plays(info, client):
            return
        where, then = self._place_of(message), message.get('then')
        if not type(item) is type(parent) is int:
            raise ValueError('strange drop: %s' % message)
        if then is not None:
            kind, after = then.get('kind'), self._place_of(then)
            if not numbers(kind, 2) or (then.get('parent') or 0) != parent:
                raise ValueError('strange drop: %s' % message)
        zone, zone_id = services.current_zone(), services.current_zone_id()
        thing, under = zone.find_object(item), zone.find_object(parent) if parent else None
        with self._as_joiner(client, True):
            if parent and thing is not None and (then is None or under is None or self._taken(under, message.get('slot'), thing)):
                client.cancel_live_drag(thing, LiveDragLocation.BUILD_BUY)      # back into the pocket, rather than who knows where
                return
            held = thing is not None and thing in client._live_drag_objects
            surface, transform = where
            server_commands.live_drag_commands.c_api_live_drag_end(
                zone_id, item, surface, transform, parent, message.get('joint'), message.get('slot') or 0)
            if then is not None and held and not (thing.inventoryitem_component is not None and thing.inventoryitem_component.is_in_inventory()):
                surface, transform = after
                build_buy.c_api_set_object_location_ex(
                    zone_id, item, surface, transform, parent, tuple(int(part) for part in kind), then.get('slot') or 0)

    @staticmethod
    def _taken(under, slot, thing):
        """Whether something else stands in that spot, which the joiner's own game may not know."""
        return bool(slot) and any(child is not thing and child.bone_name_hash == slot for child in under.get_all_children_gen())

    @staticmethod
    def _place_of(message):
        """The surface and place in a message, as the game wants them."""
        from routing import SurfaceIdentifier, SurfaceType
        from sims4.math import Quaternion, Transform, Vector3
        place, turn, surface = (message.get(key) for key in ('place', 'turn', 'surface'))
        if not numbers(place, 3) or not numbers(turn, 4) or surface is not None and not numbers(surface, 3):
            raise ValueError('strange drop: %s' % message)
        if surface is not None:
            surface = SurfaceIdentifier(int(surface[0]), int(surface[1]), SurfaceType(int(surface[2])))
        return surface, Transform(Vector3(*place), Quaternion(*turn))

    def _drop_their_drag(self):
        """The joiner is gone, so nobody can put down what they had on their cursor."""
        if self._their_client['_live_drag_objects'] and not self.streaming:
            items, self._their_client['_live_drag_objects'] = self._their_client['_live_drag_objects'], []
            for item in items if self.zone_id is not None else ():      # or they went with the lot
                if item.live_drag_component is not None:
                    item.live_drag_component.cancel_live_dragging()

    def _see_moves(self):
        """Host: if the joiner's Sim has just moved out, they go on as a household of their own."""
        if self.streaming and self.homes.moved_out():
            self.streaming = False
            self.apart.live_apart()

    def _their_visit(self):
        return (self.their_lot or {}).get('visit') if self.streaming else None

    def _menu_pause(self, name, args):
        """True if this was the joiner's screen opening or closing a menu. We remember whose pause it is,
        because a screen that goes away with a menu open never says that it closed."""
        opened = self._menu_moves(name, args)
        if opened is not None:
            self._hold_clock(opened)
        return opened is not None

    def _their_windows(self, number):
        """Host: so many windows are open on the joiner's screen, whichever Sim they play."""
        if type(number) is not int or not 0 <= number <= MOST_WINDOWS:
            return
        self._drop_menu_pauses()
        while len(self._their_pauses) != number:
            self._hold_clock(len(self._their_pauses) < number)

    def _hold_clock(self, opened):
        from clock import ClockSpeedMode, GameSpeedChangeSource
        if opened:
            clock = self._clock()
            pause = clock.push_speed(ClockSpeedMode.PAUSED, source=GameSpeedChangeSource.UI_MODAL, reason='Housemates: their menu',
                                     immediate=True)
            # our own screen takes off the newest pause when it closes something, whoever that is from. So theirs goes to the bottom,
            # else ours is left over and holds the game for good. At midnight both screens make an autosave at the same moment
            self._their_pauses.append((self._their_visit(), pause))
            pauses = clock.speed_controllers[GameSpeedChangeSource.UI_MODAL]
            pauses.remove(pause)
            pauses.insert(0, pause)
        elif self._their_pauses:
            self._end_pause(self._their_pauses.pop()[1])

    def _end_pause(self, pause):
        from clock import GameSpeedChangeSource
        self._clock().remove_request(pause, source=GameSpeedChangeSource.UI_MODAL, reason='Housemates', immediate=True)

    def _drop_menu_pauses(self):
        """The joiner's menus went with the lot they were opened on."""
        visit = self._their_visit()
        gone = [pause for where, pause in self._their_pauses if where != visit or visit is None]
        if gone:
            self._their_pauses = [entry for entry in self._their_pauses if entry[0] == visit and visit is not None]
            self._pause()       # so nothing starts to run just because a menu is gone
            for pause in gone:
                self._end_pause(pause)

    def our_sim_id(self):
        """The Sim our own player has, also while one of the joiner's commands is running."""
        client = self._client()
        info = self._lent or (client.active_sim_info if client is not None else None)
        return info.id if info is not None else None

    @contextlib.contextmanager
    def _as_joiner(self, client, purse=False):
        """The game has one client with one active Sim, one open menu and one item on the cursor. Lend it to the joiner for a
        moment. With `purse` also its household, but only to pay and be paid: holidays and the like exist for the played one alone.
        """
        import services
        kept = {key: getattr(client, key) for key in ['_active_sim_info'] + list(self._their_client)}
        lent, self._lent = self._lent, self._lent or kept['_active_sim_info']
        client._active_sim_info = services.sim_info_manager().get(self.their_sim_id)
        household_id, no_holidays, given = client.household_id, False, False
        try:            # from here on, because whatever goes wrong our player must get their client back
            if purse and self.their_sim_id in self.homes.visiting:
                client._household_id = client._active_sim_info.household_id
                theirs, ours = client._active_sim_info.household, services.household_manager().get(household_id)
                # what they buy may be followed by an action, and the game looks at the played household's holidays for some of those
                no_holidays = theirs is not None and ours is not None and theirs._holiday_tracker is None
                if no_holidays:
                    theirs._holiday_tracker = ours._holiday_tracker
            for key, value in self._their_client.items():
                setattr(client, key, value)
            given = True
            with self._for(JOIN):
                yield
        finally:
            for key in self._their_client if given else ():
                self._their_client[key] = getattr(client, key)
            if no_holidays:
                theirs._holiday_tracker = None
            if client.household_id != household_id:
                client._household_id = household_id
            for key, value in kept.items():
                setattr(client, key, value)
            self._lent = lent

    # --- joiner --------------------------------------------------------------
    def _join_send_message(self, original, client, msg_id, msg):
        """While held still, only news of our own client (which Sim we follow) and of saving may reach the screen."""
        if msg_id == self.ids['travel'] and not self.frozen:
            if self.apart.go_over(msg):
                return None
            self.apart.not_along(msg)
            if self.apart.fetch_house(msg):
                return None
        if not self.frozen or msg_id in self.ids['saving']:
            return original(client, msg_id, msg)
        if msg_id != self.ids['view']:
            return None
        mine = [entry for entry in msg.entries if entry.primary_channel.id.manager_id == self.ids['client']]
        if not mine:
            return None
        own = type(msg)()
        for entry in mine:
            own.entries.add().CopyFrom(entry)
        return original(client, msg_id, own)

    def _join_drops(self, original, zone_id, item, surface, transform, parent, joint, slot):
        """Our player put an item down on the lot. The engine tells the scripts of its own game only, so pass it on.

        It does so in two steps: this one, with the place in the world even if that is on a piece of furniture, and right after it
        _join_places, with the place as seen from that furniture. The host needs both.
        """
        if not self.frozen:
            return original(zone_id, item, surface, transform, parent, joint, slot)
        import services
        self._send_held_drop()
        self._drop = self._drop_of(item, surface, transform, parent, joint, slot)
        found = services.current_zone().find_object(item)
        if found is None:
            self._send_held_drop()      # the engine gives up here
        return found

    def _join_places(self, original, zone_id, item, surface, transform, parent, kind, slot):
        """The second step of putting an item down, and the only one for something that stood in the room already. Build mode, too,
        moves things this way, but nobody has that open on a lot that is held still."""
        if not self.frozen:
            return original(zone_id, item, surface, transform, parent, kind, slot)
        if self._drop is None or self._drop['item'] != item:
            self._send_move(item, surface, transform, parent, slot, kind or (0, 0))
            return None
        self._drop['then'] = dict(self._drop_of(item, surface, transform, parent, None, slot), kind=[int(part) for part in kind or (0, 0)])
        self._send_held_drop()
        return None

    def _join_moves(self, original, zone_id, item, surface, transform):
        if not self._is_lifted(item):
            return original(zone_id, item, surface, transform)
        self._send_move(item, surface, transform)

    def _join_slots(self, original, item, parent, transform, joint, slot, zone_id):
        if not self._is_lifted(item):
            return original(item, parent, transform, joint, slot, zone_id)
        self._send_move(item, None, transform, parent, slot)

    def _join_unslots(self, original, item, transform, zone_id, surface):
        if not self._is_lifted(item):
            return original(item, transform, zone_id, surface)
        self._send_move(item, surface, transform)

    def _join_resets(self, original, zone_id, item):
        return True if self._is_lifted(getattr(item, 'id', item)) else original(zone_id, item)      # the host does that

    def _is_lifted(self, item):
        return self.frozen and self._lifted is not None and self._lifted[0] == item

    def _send_move(self, item, surface, transform, parent=0, slot=0, kind=(0, 0)):
        self._send_held_drop()
        self.link.send(dict(self._drop_of(item, surface, transform, parent, None, slot), t='move', kind=[int(part) for part in kind]))

    def _note_lift(self, name, args):
        """Joiner: our player takes something from its spot in the room (2: not out of an inventory), or lets go of it."""
        if name == 'live_drag.start':
            number = str(args[0]) if args else ''
            self._lifted = [int(number), None] if number.isdigit() and len(args) > 1 and str(args[1]) == '2' else None
            self._hold_own(None)        # marked in _on_cursor, once it stands in the right place
        elif self._lifted is not None:
            self._lifted[1] = time.time() + SECONDS_AFTER_LETTING_GO        # the engine may have more to do

    def _hold_own(self, item):
        """Joiner: our own game is held still and never hears of the pick-up, so mark its copy as being moved, the way it would.
        None: nothing is being moved any more."""
        import services
        held, self._held_own = self._held_own, None
        if held is not None:
            held.cancel_live_dragging(should_reset=False)
        client, zone = self._client(), services.current_zone()
        thing = zone.find_object(item) if item is not None and client is not None and zone is not None else None
        part = getattr(thing, 'live_drag_component', None)
        if part is not None and part.start_live_dragging(client, 2):
            self._held_own = part
        elif item is not None:
            self.log('our own copy of what is being moved could not be marked: %s' % ('missing' if thing is None else 'in use'))

    def _end_lift(self, now):
        if self._lifted is not None and self._lifted[1] is not None and now > self._lifted[1]:
            self._hold_own(None)
            self._lifted = None

    def _send_held_drop(self):
        drop, self._drop = self._drop, None
        if drop is not None:
            self.link.send(drop)

    def _join_sees_on(self, original, item):
        """What stands on a piece of furniture, which the engine asks to find a free spot. Our own game is held still as it was when
        the picture began, so leave out what the host has taken off this screen since."""
        import services
        things = list(original(item) or ())
        here = lambda thing: (getattr(getattr(thing, 'manager', None), 'id', None), thing.id) in self._on_screen
        if self.frozen and things and here(services.current_zone().find_object(item)):
            things = [thing for thing in things if here(thing)]
        return iter(things)

    def _on_cursor(self, message):
        """Joiner: an item goes on our player's cursor. The engine asks our own game about it before it can be put down anywhere, and
        that game doesn't know what was bought, made or split off since the picture began. So give it one with the same number."""
        import services
        from objects.object_enums import ItemLocation
        from objects.system import create_object
        item, what, state = (message.get(key) for key in ('item', 'what', 'state'))
        if not self.frozen or not type(item) is type(what) is type(state) is int:
            return
        if self._twin is not None and self._twin.id != item:
            self._drop_twin()
        stands, zone = message.get('stands'), services.current_zone()
        if stands is None and item in self._stood:      # it has been picked up since: a fresh one, that stands nowhere
            self._stood.discard(item)
            self._twin = None
            old = zone.find_object(item)
            if old is not None:
                old.destroy(cause='Housemates: this went into an inventory')
        thing = zone.find_object(item)
        if thing is None:
            thing = self._twin = create_object(what, obj_id=item, obj_state=state,
                                               loc_type=ItemLocation.SIM_INVENTORY if stands is None else ItemLocation.ON_LOT)
            if thing is None:
                self.log('no stand-in for an item on the cursor: %s' % what)
        if thing is not None and stands is not None:
            self._stand(thing, stands)
        if self._is_lifted(item):
            self._hold_own(item)

    def _stand(self, thing, stands):
        """Joiner: put our own copy of something where it stands on the host's lot. The engine moves a thing from one spot in the room to
        another only if our own game has it at the first one, and what was put down during the visit is still in a pocket there."""
        import services
        surface, transform = self._place_of(stands)
        parent, slot = stands.get('parent') or 0, stands.get('slot') or 0
        if not type(parent) is type(slot) is int:
            raise ValueError('strange place: %s' % stands)
        under = services.current_zone().find_object(parent) if parent else None
        if parent and under is None:
            self.log('what this stands on is not in our own game: %s' % parent)
            return
        pocket = thing.get_inventory() if thing.is_in_inventory() else None
        if pocket is not None:
            pocket.try_remove_object_by_id(thing.id, count=thing.stack_count())
        self._stood.add(thing.id)
        thing.set_parent(under, transform=transform, slot_hash=slot, routing_surface=surface)

    def _on_furniture(self, message):
        """Joiner: the engine calls a put-down off if our own game doesn't know the furniture below it. So stand-ins for that, too."""
        import services
        from objects.object_enums import ItemLocation
        from objects.system import create_object
        from sims4.math import Location
        items = message.get('items')
        if not self.frozen or not isinstance(items, list) or len(items) > 100:
            return
        for one in items:
            item, what, state = (one.get(key) for key in ('item', 'what', 'state'))
            if not type(item) is type(what) is type(state) is int:
                raise ValueError('strange furniture: %s' % one)
            surface, transform = self._place_of(one)
            if item in self._stand_ins or services.current_zone().find_object(item) is not None:
                continue
            thing = create_object(what, obj_id=item, obj_state=state, loc_type=ItemLocation.ON_LOT)
            if thing is None:
                self.log('no stand-in for furniture: %s' % what)
                continue
            self._stand_ins[item] = thing
            thing.location = Location(transform, surface)

    def _drop_stand_ins(self):
        things, self._stand_ins = self._stand_ins, {}
        for thing in things.values():
            if thing.manager is not None:
                thing.destroy(cause='Housemates: the stand-in for furniture has done its work')

    def _drop_twin(self):
        twin, self._twin = self._twin, None
        if twin is not None:
            self._stood.discard(twin.id)
        if twin is not None and twin.manager is not None:
            twin.destroy(cause='Housemates: the stand-in for an item on the cursor has done its work')

    def _join_ends_drag(self, original, client, item, target_object=None, end_system=None, location=None):
        """The same one step later, should the engine have kept the function as it was before we came."""
        if not self.frozen:
            return original(client, item, target_object=target_object, end_system=end_system, location=location)
        if location is not None:
            self.link.send(self._drop_of(item.id, location.routing_surface, location.transform, getattr(target_object, 'id', 0),
                                         location.joint_name_or_hash, location.slot_hash))
        return None

    @staticmethod
    def _drop_of(item, surface, transform, parent, joint, slot):
        place, turn = transform.translation, transform.orientation
        return {
            't': 'drop', 'item': item, 'parent': parent or 0, 'joint': joint, 'slot': slot,
            'place': [place.x, place.y, place.z], 'turn': [turn.x, turn.y, turn.z, turn.w],
            'surface': None if surface is None else [surface.primary_id, surface.secondary_id, int(surface.type)]}

    def _forward(self, spec, args):
        """Send a command to the host. False if this game should run it itself."""
        name = self._command_names.get(id(spec))
        if name is None or name in LOCAL_COMMANDS or name.startswith(LOCAL_PREFIXES):
            return False
        if name == 'ui.dialog.respond':         # perhaps the Travel window
            self._last_answer = time.time()
            self.handover.unheard = self.handover.unheard or not self.linked or self.their_away
        if self._count_windows(name, args):
            self._say_windows()
            return True
        if name.startswith('live_drag.'):
            self._note_lift(name, args)
        if self.linked and name not in UNSENT_COMMANDS and not name.startswith(UNSENT_PREFIXES):
            self.link.send({'t': 'command', 'name': name, 'args': [plain(arg) for arg in args]})
        return True

    @staticmethod
    def _menu_moves(name, args):
        """True if this is a screen opening a window that holds the clock, False if it closes one, else None."""
        if name == BUILD_PAUSE:
            return bool(args) and str(args[0]).lower() in ('true', '1', 'yes', 't', 'y', 'on')
        return MENU_PAUSES[name] if name in MENU_PAUSES and args and args[0] in MENUS else None

    def _count_windows(self, name, args):
        """Joiner: True if this opens or closes a window that holds the clock."""
        opened = self._menu_moves(name, args)
        if opened is not None:
            self.windows = max(self.windows + (1 if opened else -1), 0)
        return opened is not None

    def _say_windows(self):
        """Joiner: how many are open, not what has changed. A window can stay open while the connection comes and goes, or open just
        as the picture starts, and a host that had missed one step would count wrong from then on."""
        if self.linked:
            self.link.send({'t': 'windows', 'open': self.windows})

    def _show(self, msg_id, data):
        client = self._client()
        if client is None or not self.frozen:
            return
        if msg_id == self.ids['view']:
            data = self._look_through(data)
        self._send(client.id, msg_id, data)

    def _look_through(self, data):
        """Note what is put on or taken off the screen, and restate the host's clock in our own count."""
        from protocolbuffers import Area_pb2, Distributor_pb2
        creates, time_type = self.ids['creates'], self.ids['time']
        deletes = set(creates.values())
        message = Distributor_pb2.ViewUpdate()
        message.ParseFromString(data)
        changed = False
        for entry in message.entries:
            for op in entry.operation_list.operations:
                kind = op.type
                if kind in creates or kind in deletes:
                    place = entry.primary_channel.id.manager_id, entry.primary_channel.id.object_id
                    self._on_screen.pop(place, None)
                    if kind in creates:
                        self._on_screen[place] = creates[kind]
                elif kind == time_type:
                    self._last_clock = Area_pb2.GameTimeCommand()
                    self._last_clock.ParseFromString(op.data)
                    op.data = self._our_clock(self._last_clock)
                    changed = True
        return message.SerializeToString() if changed else data

    @staticmethod
    def _our_clock(command):
        """The host counts from when its own game started, and numbers its messages. Use our count and our numbers."""
        import clock
        import services
        command.server_time = services.server_clock_service().ticks()
        clock.g_set_game_time_serial_number += 1
        command.serial_number = clock.g_set_game_time_serial_number
        return command.SerializeToString()

    def _wipe(self, client):
        """Take everything the host put on this screen off again, newest first. See view.clearing for the reset."""
        from protocolbuffers import Distributor_pb2, DistributorOps_pb2
        resets, deletes = Distributor_pb2.ViewUpdate(), Distributor_pb2.ViewUpdate()

        def add(message, place, kind, details=None):
            entry = message.entries.add()
            entry.primary_channel.id.manager_id, entry.primary_channel.id.object_id = place
            op = entry.operation_list.operations.add()
            op.type = kind
            if details is not None:
                op.data = details.SerializeToString()
        for place, kind in reversed(list(self._on_screen.items())):
            if kind == self.ids['object delete']:
                reset, delete = DistributorOps_pb2.ObjectReset(), DistributorOps_pb2.ObjectDelete()
                reset.object_id, delete.fade_duration = place[1], 0
                add(resets, place, self.ids['object reset'], reset)
                add(deletes, place, kind, delete)
            else:
                add(deletes, place, kind)
        self._on_screen.clear()
        for message in (resets, deletes):
            if message.entries:
                self._send(client.id, self.ids['view'], message.SerializeToString())

    def _begin_view(self, zone_id):
        from housemates import view
        client = self._client()
        if zone_id != self.zone_id or client is None:
            return
        if self.frozen:
            self._wipe(client)
        else:
            self._pause()
            view.empty_queues()
            messages = view.empty_inventories() + view.clearing()
            self.frozen, self.apart.homeward = True, False
            for msg_id, message in messages:
                self._send(client.id, msg_id, message.SerializeToString())
        self._say_windows()
        self.log('showing the host')

    def _release(self, client):
        """Give the screen back to our own game, as it left it, so it can load the next lot."""
        from housemates import view
        self._drop = None
        self._drop_twin()
        self._drop_stand_ins()
        self._wipe(client)
        self.frozen = False
        for msg_id, message in view.snapshot():
            self._send(client.id, msg_id, message.SerializeToString())

    def _pause_screen(self):
        """The host is gone, so stop the picture where it is."""
        from protocolbuffers import Distributor_pb2
        client = self._client()
        if not self.frozen or client is None or self._last_clock is None:
            return
        command = self._last_clock
        command.clock_speed, command.game_speed, command.super_speed = 0, 0, False
        message = Distributor_pb2.ViewUpdate()
        entry = message.entries.add()
        entry.primary_channel.id.manager_id = entry.primary_channel.id.object_id = 0
        op = entry.operation_list.operations.add()
        op.type, op.data = self.ids['time'], self._our_clock(command)
        self._send(client.id, self.ids['view'], message.SerializeToString())

    # --- both ----------------------------------------------------------------
    def _build_opened(self, original, zone, *args, **kwargs):
        result = original(zone, *args, **kwargs)
        self.building, self.apart.built_on, self.apart.next_note = True, self.zone_id, 0.0
        if self.apart.on and self.zone_id is not None:
            self.apart.built.add(self.zone_id)
            self.apart.just_built.add(self.zone_id)
        self.apart.watch_alone(time.time())     # now, because we may be gone again in a moment
        handover = self.handover
        late = self.role == JOIN and not self.frozen and (self.apart.homeward or not self.apart.on and handover.errand is None and (
            handover.owed is not None or handover.untouched))
        if late:        # our lot will no longer be what we sent the host
            handover.untouched, handover.token = False, None
        if self.role == HOST:
            if self.handover.loan:
                self.tell('The other player is changing the house right now. What you change will be replaced by theirs.')
        elif self.frozen and self.linked:
            self.handover.want_to_build()
        elif late and self.linked:
            self.apart.built_late()
        elif self.role == JOIN and self.joined and not self.apart.on and handover.errand is None and not self.warned_alone:
            self.warned_alone = not self.linked
            self.tell('The two games are not together yet, so what you build here is not kept. Wait until you see the other '
                      'player\'s game.' if self.linked else
                      'The other player is not connected right now, so what you build here is not kept.')
        return result

    def _build_closed(self, original, zone, *args, **kwargs):
        result = original(zone, *args, **kwargs)
        self.building = False
        self.paused_since = None        # a lot has happened, even if the clock has stood still all the while
        if self.role == JOIN:
            self.handover.built()
            self.apart.built_here()
        elif self.role == HOST:
            self.world.save_then(self.handover.host_built)
            later, self.handover.lend_later = self.handover.lend_later, None
            if later is not None and self.linked:
                later()
        return result

    def _set_speed(self, original, clock, speed, *args, **kwargs):
        allowed, before = self.handover.allowed_speed(speed), int(clock.clock_speed)
        result = original(clock, allowed, *args, **kwargs)
        if self.apart.on and self.apart.landed and int(clock.clock_speed) != before and kwargs.get('reason') != 'Housemates':
            # The game changes it by itself too: when a sleeper wakes up ("Exited SS3 interaction"), or the phone rings (no reason given).
            self.log('speed %d to %d: %s' % (before, clock.clock_speed, kwargs.get('reason') or 'the game, such as a phone call'))
        if allowed and kwargs.get('reason') == 'From Command' and self.role == HOST and self.streaming:
            self._explain_standstill(clock)
        return result

    def _explain_standstill(self, clock):
        """Host: one of the players has pressed play, but a window on the other screen holds the clock, and they can't see it."""
        presser, now = JOIN if self._target == JOIN else HOST, time.time()
        if (HOST if presser == JOIN else JOIN) in self._windows(clock) and now >= self._excused.get(presser, 0.0):
            self._excuse(presser, now)

    def _windows(self, clock):
        """Host: the players on whose screen a window holds the clock."""
        from clock import GameSpeedChangeSource
        if int(clock.clock_speed) != 0:
            return set()
        if self.apart.on:       # each game has its own windows then, and theirs says what is open
            return {player for player, window in ((HOST, self.own_window()), (JOIN, self.apart.their_window)) if window}
        known = {id(pause) for _visit, pause in self._their_pauses}
        return {JOIN if id(pause) in known else HOST for pause in clock.speed_controllers.get(GameSpeedChangeSource.UI_MODAL) or ()}

    def _watch_standstill(self, now):
        """Host: a player sees only a red pause button when a window on the other screen stops the clock. Tell them after a moment, and
        again while it is a question, which may wait for somebody who is away from their computer."""
        import services
        clock = services.game_clock_service() if self.streaming or self.linked and self.apart.on and self.apart.landed else None
        windows = self._windows(clock) if clock is not None else ()
        if len(windows) != 1:       # with a window of their own they know why
            self._stands = None
            return
        waits = JOIN if HOST in windows else HOST
        if self._stands is None or self._stands[0] != waits:
            self._stands = waits, now + SECONDS_TO_WONDER, False
        _waits, when, said = self._stands
        if now < when:
            return
        if (not said or self._has_question(HOST if waits == JOIN else JOIN)) and now >= self._excused.get(waits, 0.0):
            self._excuse(waits, now)
        self._stands = waits, now + SECONDS_OF_WAITING, True

    def _excuse(self, player, now):
        self._excused[player] = now + SECONDS_BETWEEN_EXCUSES
        text = THEIR_QUESTION if self._has_question(HOST if player == JOIN else JOIN) else THEIR_WINDOW
        if player == JOIN:
            self.link.send({'t': 'tell', 'text': text})
        else:
            self.tell(text)

    def _has_question(self, player):
        """Host: whether something that is still to be answered is on this player's screen."""
        if self.apart.on:
            return (self.own_window() if player == HOST else self.apart.their_window) == 'question'
        return any(self._whose(dialog) == player for dialog in self._questions())

    def _questions(self):
        """What this game still waits for an answer to. A notice with a button waits for nobody."""
        import services
        try:
            return [dialog for dialog in list(services.ui_dialog_service()._active_dialogs.values())
                    if self._asks(dialog) and 'Notification' not in type(dialog).__name__]
        except Exception:
            return []

    def own_window(self):
        """What is open on this screen and holds our own clock: 'question', 'window' or None."""
        from clock import GameSpeedChangeSource
        clock = self._clock()
        if clock is None or int(clock.clock_speed) != 0:
            return None
        known = {id(pause) for _visit, pause in self._their_pauses}
        if all(id(pause) in known for pause in clock.speed_controllers.get(GameSpeedChangeSource.UI_MODAL) or ()):
            return None
        return 'question' if self._questions() else 'window'

    def tell(self, text):
        """A notice on this screen, straight from us.

        It is about what happens right now, and the game shows ordinary ones only after every other mod's, which took more than two
        minutes after joining. An urgent one is next, before the urgent ones that are waiting. But it is orange, like a warning.
        """
        from protocolbuffers import Distributor_pb2, DistributorOps_pb2
        from sims4.localization import LocalizationHelperTuning
        from ui.ui_dialog_notification import UiDialogNotification
        client = self._client()
        self.log('told the player: %s' % text)
        if client is None or client.active_sim_info is None or self.zone_id is None:
            return
        words = lambda *_args, **_kwargs: LocalizationHelperTuning.get_raw_text(str(text))
        title = lambda *_args, **_kwargs: LocalizationHelperTuning.get_raw_text('Housemates')
        urgency = UiDialogNotification.UiDialogNotificationUrgency
        dialog = UiDialogNotification.TunableFactory().default(client.active_sim_info, text=words, title=title,
                                                               urgency=urgency.DEFAULT if str(text).startswith(CALM) else urgency.URGENT)
        message = Distributor_pb2.ViewUpdate()
        entry = message.entries.add()
        entry.primary_channel.id.manager_id = entry.primary_channel.id.object_id = 0
        op = entry.operation_list.operations.add()
        op.type = DistributorOps_pb2.Operation.UI_NOTIFICATION_SHOW
        op.data = dialog.build_msg().SerializeToString()
        self._send(client.id, self.ids['view'], message.SerializeToString())

    def tick(self, now):
        self.autosaves.tick(now)
        if self.joined:
            self.beside.tick(now)
        self.saving.tick(now)
        self._send_held_drop()      # the engine never took its second step
        self._end_lift(now)
        self.mods.tick()
        self.chat.tick(now)
        if self.they_load and self.linked and now - self.they_load > SECONDS_OF_LOADING:
            self.they_load = 0.0
            self.tell('The other player has been in a loading screen for two minutes. If it doesn\'t end, they can close their game and '
                      'open it again. Nothing is lost by that.')
        if self.role != ALONE:
            self.world.tick()
        if self.world.skipped:
            self.world.skipped = False
            self.tell('That was not saved. ' + (
                'Only the other player\'s computer saves this game.' if self.role == JOIN else
                'You joined someone else\'s game before, so nothing can be saved until you restart the game.' if self.joined else
                'Housemates is in test mode.'))
        if self.missed and self.zone_id is not None and not self.handover.going and (
                self.role == HOST or self.frozen or self.apart.on and self.apart.landed or
                now - self.lot_since > SECONDS_TO_BE_FETCHED):
            text, self.missed = self.missed, None
            self.tell(text)
        if self.early and self.zone_id is not None and getattr(self._client(), 'active_sim_info', None) is not None:
            for text in self.early:
                self.tell(text)
            self.early = []
        if self.news and self.zone_id is not None and self._client() is not None:
            news, self.news = self.news, None
            self.told_gone = self.told_gone or news.startswith((GONE, LEFT, CLOSED))
            self.tell(news)
        self.apart.watch_alone(now)
        if self.role == ALONE:
            return
        if self.role == JOIN and self.world.may_save and not self.told_own and not self.linked and not self.told_gone and self.zone_id is not None and \
                now - self.lot_since > SECONDS_TO_BE_FOUND:
            self.told_own = True
            self.tell('This is still your own game. Once the other player is there it can\'t be saved any more, so if you play here and want '
                      'to keep it, save now.')
        if self.remind is not None and now > self.remind[0]:
            again, self.remind = self.remind[1] * 2, None
            if self.role == JOIN and self.frozen and not self.linked and not self.apart.on:
                self.remind = now + again, again
                self.tell('There is still no connection to the other player, so this game waits. It goes on by itself when they are back.')
        if self._their_pauses:
            self._drop_menu_pauses()
        self._drop_their_drag()
        self.handover.tick(now)
        self.apart.tick(now)
        if self.role == HOST:
            self._watch_standstill(now)
        if self.handover.no_room and now > self.handover.no_room:
            self.handover.no_room = 0.0
            self._say_lot()     # we kept quiet about where we are until now, and the host may be waiting for just that
        if self.role == HOST and now >= self._next_here:
            try:
                self.homes.watch()
            except Exception:
                self.trouble()          # the rest of this turn still has to happen
        if not self.linked:
            if now >= self._next_here:
                self._next_here = now + SECONDS_BETWEEN_HERES
                if self.wired and self.zone_id is not None:     # somebody has to speak first, or both wait for ever
                    self.link.send({'t': 'here'})
            return
        if self.frozen:
            client = self._client()
            info = client.active_sim_info if client is not None else None
            if info is not None and info.id != self.their_sim_id:
                self.their_sim_id = info.id
                self.link.send({'t': 'sim', 'sim': info.id})
        if now >= self._next_here:
            self._next_here = now + SECONDS_BETWEEN_HERES       # first, or an error would come back in every frame
            try:
                self._see_moves()
            except Exception:
                self.trouble()
            if self.zone_id is not None:        # else it would take back that we are away
                self.link.send({'t': 'here'})
        if now - self._last_heard > (LONGEST_LOADING_SECONDS if self.their_away else LOST_AFTER_SECONDS) and \
                not self.handover.loan:
            self._lost()
        elif not self.streaming and now >= self._next_match:
            self._next_match = now + SECONDS_BETWEEN_MATCHES
            self._match_lots()

    def receive(self, message, now):
        if isinstance(message, dict) and message.get('t') == 'delay':
            return self._see_delay(message.get('ms'))       # from our own helper, so it says nothing about the other game
        self._last_heard = now
        if isinstance(message, bytes):
            self.handover.piece(message)
            return
        kind = message.get('t') if isinstance(message, dict) else None
        strange = [key for key in NUMBERS if message.get(key) is not None and type(message[key]) is not int] if kind is not None else ()
        if strange:         # these go straight into the game's own calls
            self.log('strange message: %.40s, %s' % (kind, strange))
            return
        if kind == 'link':
            self.wired = bool(message.get('up'))
            if message.get('up'):
                if self.role == JOIN:
                    self.handover.meet_host(message.get('host'))
                self._linked_up()
                self.meet_partner(message.get('who'))
            else:
                self._lost(ours=message.get('ours') is True, closed=message.get('left') is True)
            return
        if not self.linked and kind != 'bye':       # hearing from them again is as good as a new connection
            self._linked_up()
        if self.role == JOIN and kind in ORDERS:
            if self.fits is False:
                return
            self._meet()
        if kind == 'bye':
            self._lost(left=True)
            self.apart.said_bye = True
            return
        if kind == 'away':
            self.their_away = True
            self.they_load = now if now - self.handover.ordered < SECONDS_TO_SET_OFF else 0.0
            self.apart.their_zone = None    # so nobody meets them on a lot they have just left
            if message.get('cas') is True:
                self.apart.they_dress()
        elif kind in SIGNS_OF_PLAY:
            self.their_away, self.they_load = False, 0.0
        elif kind == 'landed':      # on their copy of the house, where they say nothing until it comes back
            self.they_load = 0.0
        if kind is None:
            if self.role == JOIN:
                self._show(*message)
        elif kind == 'world':
            self.handover.world_coming(message)
        elif kind == 'tell':
            text = self.saving.heard_safe(clean(message.get('text'), LONGEST_TOLD))
            if self.zone_id is None or self.handover.going:
                self.log('to be told on arrival: %s' % text)
                self.missed = text
            else:
                self.tell(text)
        elif kind in ('save', 'saving', 'saved'):
            self.saving.receive(message)
        elif kind in ('mods', 'mods?'):
            self.mods.receive(message)
        elif kind in ('chat', 'phone'):
            self.chat.receive(message)
        elif kind in APART_KINDS:
            self.apart.receive(message)
        elif self.role == HOST:
            if kind == 'want':
                self.handover.wanted(message)
            elif kind == 'back':
                self.handover.back(message)
            elif kind == 'lot' and not self._fits(message):
                self.streaming = False
            elif kind == 'lot' and self.apart.on:
                self.apart.lot_said(message)
            elif kind == 'lot':
                self.apart.stray = False
                self.their_session = self.apart.session_of(message)
                self.apart.new_session(self.their_session)
                if self.streaming and self.their_lot is not None and \
                        all(message.get(key) == self.their_lot.get(key) for key in ('zone', 'visit', 'lost')):
                    self.their_lot = dict(self.their_lot, owes=message.get('owes'))
                    return      # it answered twice
                self.handover.lot_said(message.get('visit'))
                self.streaming, self.their_lot = False, message
                self._match_lots()
            elif kind == 'sim':
                self._they_play(message.get('sim'))
            elif kind == 'command' and self.streaming:
                self._run_for_joiner(message.get('name'), message.get('args'))
            elif kind == 'windows' and self.streaming:
                self._their_windows(message.get('open'))
            elif kind == 'drop' and self.streaming:
                self._drop_for_joiner(message)
            elif kind == 'move' and self.streaming:
                self._move_for_joiner(message)
            elif kind == 'away':
                self.streaming, self.their_lot = False, None
                if self.zone_id is not None and not self.apart.on:
                    self._pause()
        elif kind == 'view':
            self._begin_view(message.get('zone'))
        elif kind == 'cursor':
            self._on_cursor(message)
        elif kind == 'furniture':
            self._on_furniture(message)
        elif kind == 'where':
            if not self._fits(message):
                return
            if self.apart.on and not self.apart.homeward:
                self.apart.lost_host()
            before, self.their_save = self.their_save, message.get('save', self.their_save)
            said = str(self.their_save or '').split('/')[-1], message.get('evening')
            if self.last_save is not None and self.their_save not in (None, self.last_save[0]) and said != self.last_save[1]:
                # the same evening and household is only a save under another name. We follow by ourselves, wherever they go
                self.tell('The other player has opened another save or household than the last time.')
            self.last_save = (self.their_save, said) if self.their_save else self.last_save
            if before is not None and self.their_save != before:        # another one, or another household, so what was turned down may fit
                self.handover.offered = set()
                if self.handover.owed is None:
                    self.handover.offer()
            self.handover.host_asks()
            self._say_lot()
        elif kind == 'go':
            self.handover.go(message)
        elif kind == 'thanks':
            self.handover.thanked(message)
        elif kind == 'again':
            self.handover.pay_back()
        elif kind == 'away' and self.zone_id is not None and not self.handover.going and self.handover.errand is None \
                and not self.apart.on and not self.apart.homeward:
            self.tell('Your time apart is being put into the other player\'s game. One moment.' if message.get('merging') is True else
                      'You are travelling together. One moment.' if message.get('together') is True else
                      'Your changes are being put into the other player\'s game. One moment.' if message.get('built') is True else
                      'The other player is leaving the lot. One moment.')

    def _see_delay(self, ms):
        """How long a message takes to the other computer and back, every ten seconds."""
        if type(ms) not in (int, float):
            return
        self.delay, self.slow_for = ms, self.slow_for + 1 if ms > SLOW_MS else 0
        if self.slow_for == 3 and not self.told_slow and self.linked:
            self.told_slow = True
            self.tell('The connection between your computers is slow right now (%d ms), so things may happen a little late. It helps to be '
                      'closer to the router, to use a cable, or to pause downloads.' % ms)

    def paused_for(self, now, seconds):
        """Whether the game has stood still for so long."""
        try:
            paused = self.zone_id is not None and int(self._clock().clock_speed) == 0
        except (AttributeError, TypeError, ValueError):
            paused = False
        self.paused_since = (self.paused_since or now) if paused else None
        return paused and now - self.paused_since >= seconds

    def meet_partner(self, who):
        """Host: another computer than before has joined, which our player may not expect."""
        if self.role != HOST or not isinstance(who, str):
            return
        if self.partner not in (None, who):
            self.tell('This time another computer has joined, not the one you played with before.')
        self.partner = who

    def _meet(self):
        """From here until the game is closed, a joiner may be showing or holding the host's world, so it never saves."""
        if self.role == JOIN:
            self.joined = True
        if self.role == JOIN and self.world.may_save:
            if self.beside.keep():
                self.tell('Some files that other mods keep for each of your saves could not be copied, so afterwards they may hold what '
                          'belongs to this world. Which ones is in Housemates/housemates.log.')
            self.world.may_save = False
            self.log('met the host: no saving in this game until it is restarted')
            self.met_at = time.time()
            self.tell('Connected. You are the second player now, so the game is saved on the other computer, not on this one. '
                      'Restart the game before playing a save of your own.')

    def _linked_up(self):
        self.linked, self.their_away, self.fits = True, False, None     # they may have updated since
        self.mods.asked = None
        self.apart.not_alone()
        if self.news and self.news.startswith((GONE, LEFT, CLOSED)):
            self.news = None        # back before our player could hear of it
        elif self.told_gone and not self.news:
            self.news = BACK
        self.told_gone = False
        self.streaming, self.their_lot, self.apart.relinked, self.warned_alone = False, None, True, False
        self.handover.unsure, self.handover.fetched_visit, self.handover.next_fetch = True, None, 0.0
        kept = self.apart.kept      # a new connection is a good moment for another try
        if kept is not None or self.apart.failed is not None and self.apart.failed[0] not in self.apart.given_up:
            self.apart.failed = (kept[0].get('loan'), 0.0) if kept is not None else None
        self._their_client.update(copy.deepcopy(self._no_drag))        # whatever they had in hand or were asked is over
        self.their_save = None
        self.handover.offered = set()       # they may have opened another save since
        self.handover.offer()
        if self.role == HOST:
            self.homes.watch()
        elif self.handover.unheard and self.frozen:
            self.handover.token, self.handover.unheard = None, False     # load the lot again, that ends the loading screen
        if self.apart.on:
            self.apart.linked_again()
        elif self.role == JOIN and self.handover.declined is not None:
            self.handover.decline(self.handover.declined)
        self._say_lot()
        self._match_lots()

    def _lost(self, left=False, ours=False, closed=False):
        """Pause when the other player drops, so nobody's evening runs on without them."""
        if not self.linked:
            return
        self.linked = self.streaming = False
        self.apart.they_left()
        self.times_lost += 1        # the host may not have noticed, if it was its game that stood still. Then it starts the picture again
        self.their_lot = self.handover.incoming = None      # the rest of a world on its way is lost
        self.log('connection lost')
        self.handover.unheard = self.handover.unheard or time.time() - self._last_answer < SECONDS_UNHEARD
        waits = self.role == JOIN and not self.apart.on
        self.news = (LEFT if left else CLOSED if closed else GONE) + (    # on the next lot, if one is loading
            'This game waits until they are back.' if waits and (left or closed) else 'Until then this game waits.' if waits else
            'You can press play and go on alone.' + (
                ' What you do until then is kept if you leave this game open.' if self.role == JOIN else ''))
        self.saving.lost()
        if ours:
            self.news = None        # our own player has just gone to another game, or plays alone
        if self.role == JOIN and not self.apart.on:
            self.remind = time.time() + SECONDS_TO_REMIND, SECONDS_TO_REMIND
            self._pause_screen()
        elif self.zone_id is not None:
            self._pause()
