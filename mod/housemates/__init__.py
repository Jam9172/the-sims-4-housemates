"""Housemates: two players, one household. The part that runs inside The Sims 4.

Buttons on the main menu decide who hosts and who joins (choice.py). Until one of them is clicked, the game is played alone.
What Housemates keeps is in the folder Housemates, beside Mods.
"""
import functools
import importlib.util
import io
import json
import os
import re
import sys
import time
import traceback

VERSION = '1.01'
FOLDER = 'Housemates'
NAMELESS = 'names left out'
SECONDS_OF_NAMES = 5.0
LONGEST_LOG = 3 * 1024 * 1024
PAIRING_CODE = re.compile(r'\b(?:[A-Z2-7]{4}-){5}[A-Z2-7]{4}\b')      # whoever has it can connect, so it stays out of the log
_state = {'link': None, 'sync': None, 'errors': {}}


def user_dir():
    """The folder that holds Mods, found from where this file was loaded. None if that is not in Mods, so not in the game."""
    path = os.path.abspath(__file__)
    while True:
        parent = os.path.dirname(path)
        if parent == path:
            return None
        if os.path.basename(path).lower() == 'mods':
            return parent
        path = parent


def without_names(text):
    """People send this log to others when they need help. So a Sim is only a number in it."""
    try:
        found = [name for name in all_names() if len(name) > 2 and name in text]
        names = _state['names'][1]
    except Exception:
        return text
    if not found:
        return text
    return re.sub(r'(?<!\w)(?:%s)(?!\w)' % '|'.join(re.escape(name) for name in sorted(found, key=len, reverse=True)),
                  lambda match: names[match.group(0)], text)


def all_names():
    """{name: what the log says instead}. A big save has thousands of Sims, so this is not made anew for every line. If the game can't be
    asked right now, the names of a moment ago count."""
    when, names = _state.get('names') or (0.0, {})
    if 0 <= time.time() - when < SECONDS_OF_NAMES:
        return names
    try:
        import services
        manager, names = services.sim_info_manager(), dict(names)
        for info in list(manager.get_all()) if manager is not None else ():
            names[('%s %s' % (info.first_name, info.last_name)).strip()] = 'Sim %d' % info.id
            household = getattr(info, 'household', None)        # of the players' own, also what we say by first name or for the family
            if household is not None and getattr(household, 'is_player_household', False):
                names.setdefault(info.first_name, 'Sim %d' % info.id)
                names.setdefault(household.name, 'household %d' % household.id)
    except Exception:
        pass
    _state['names'] = time.time(), names
    return names


def log(folder, message):
    try:
        message = without_names(str(message))
        with io.open(os.path.join(folder, 'housemates.log'), 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), PAIRING_CODE.sub('(pairing code)', message)))
    except Exception:
        pass


def fresh_log(folder):
    """The log of many evenings would grow for ever. The last long one is kept beside the new one."""
    path = os.path.join(folder, 'housemates.log')
    try:
        if os.path.getsize(path) > LONGEST_LOG:
            os.replace(path, os.path.join(folder, 'housemates-before.log'))
    except OSError:
        pass            # there is none, or somebody is reading it


def read_config(folder):
    """Only for tests and for developers. There is no need for one."""
    try:
        with io.open(os.path.join(folder, 'config.json'), encoding='utf-8') as f:
            config = json.load(f)
    except (IOError, OSError, ValueError):
        config = None
    return config if isinstance(config, dict) else {}


def run_after(cls, name, after):
    original = getattr(cls, name)

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        after(self)
        return result
    setattr(cls, name, wrapper)


def guarded(folder, fn):
    """Never let our mistakes reach the game. The log gets each of them three times at most, so one that comes back all the time
    does not hide the others, and 60 different ones."""
    def run(*args):
        try:
            fn(*args)
        except Exception:
            text, seen = traceback.format_exc(), _state['errors']
            places = '\n'.join(line for line in text.splitlines() if line.startswith('  File '))
            if places in seen or len(seen) < 60:
                seen[places] = seen.get(places, 0) + 1
                if seen[places] <= 3:
                    log(folder, text)
    return run


def install_mirror(folder, config, role, link):
    """The real thing: the host's game on both screens."""
    from housemates.mirror import Mirror
    from housemates.world import World
    from zone import Zone
    say = functools.partial(log, folder)
    # A joiner's game saves normally until it meets a host (see Mirror._meet). "test": true: nobody saves at all.
    world = World(config.get('test') is not True, say)
    mirror = Mirror(role, link, say, world)
    _state.update(link=link, sync=mirror)
    mirror.autosaves.put_back(sure=False)       # if the game closed before it could
    mirror.beside.put_back()
    where = mirror.beside.unheard()
    if where:
        mirror.early.append('The list of the files that other mods keep for each of your saves was damaged, so some of them may still hold '
                            'what belongs to the other world. Your own ones are in %s.' % where)
    extras = []
    if config.get('probe') is True and importlib.util.find_spec('housemates.probe') is not None:
        from housemates.probe import Probe
        extras.append(Probe(folder))
        extras[-1].install()
    if config.get('dev') is True:
        try:
            from housemates.experiments import Experiments
            extras.append(Experiments(folder, say))
        except ImportError:
            say('this Housemates was built without its developer tools')
    world.install()
    mirror.install()
    mirror.mods.look()
    from housemates.guide import Guide
    extras.append(Guide(folder, mirror, say))
    extras[-1].install()
    breathe = lambda said: None         # with a role in config.json, something else makes the connection, as in our tests
    if role == 'alone':
        from housemates.choice import Choice
        extras.append(Choice(folder, mirror, say))
        extras[-1].install()
        breathe = mirror.breathe = extras[-1].connection.breathe

    def pump():
        now = time.time()
        for message in link.receive():
            if mirror.role != 'alone':
                guarded(folder, mirror.receive)(message, now)
        if link.unread:
            say('%d messages from the other game made no sense and were skipped' % link.unread)
            link.unread = 0
        mirror.tick(now)
        mirror.homes.tick(now)
        mirror.callers.tick(now)
        for extra in extras:
            extra.tick(now)
    pump = guarded(folder, pump)
    world.while_held = pump
    original, heard = Zone.update, [0]

    @functools.wraps(original)
    def update(self, *args, **kwargs):
        if 'sims4multiplayer' in sys.modules:
            return original(self, *args, **kwargs)
        if mirror.role == 'alone':
            pump()
            return original(self, *args, **kwargs)
        breathe(link.writer.count != heard[0])      # what arrived is read in this turn, not in the next one
        pump()
        try:
            if mirror.frozen:
                return None
            return original(self, *args, **kwargs)
        finally:
            said, heard[0] = link.writer.count != heard[0], link.writer.count
            if said:
                breathe(True)       # and what we say leaves in this turn too
    Zone.update = update
    say('Housemates %s ready as %s, session %s, %s' % (VERSION, role, link.session, NAMELESS))
    return mirror


def our_place():
    """The folder that holds housemates.ts4script, somewhere in Mods. The menu goes beside it."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def menu_file(folder):
    from housemates import menu
    return os.path.join(our_place(), menu.FILE)


def find_ui():
    """The game's own UI.package, which the menu is made from. It is only read."""
    for place in sys.path:
        parts = os.path.abspath(place).replace('\\', '/').split('/')
        if 'Simulation' in parts and 'Gameplay' in parts:
            path = os.path.join('/'.join(parts[:parts.index('Simulation')]), 'Client', 'UI.package')
            if os.path.isfile(path):
                return path
    return None


def put(path, data):
    try:
        with open(path + '.new', 'wb') as f:
            f.write(data)
        os.replace(path + '.new', path)
    except OSError:
        if os.path.exists(path + '.new'):
            os.remove(path + '.new')
        raise


def make_menu(folder, say):
    """The main menu with our buttons, made from the one of this game version. The game has loaded its files already, so a new one shows
    at the next start. 'there', 'new' (none was there before), 'changed' (the old one is still on the screen), or 'none'."""
    from housemates import menu
    path, ours, ui = os.path.join(folder, 'menu.json'), menu_file(folder), find_ui()
    try:
        with io.open(path, encoding='utf-8') as f:
            made = json.load(f)
    except (IOError, OSError, ValueError):
        made = {}
    had = os.path.isfile(ours)
    if ui is None:
        say('the game\'s own menu was not found, so there are no buttons')
        return 'there' if had else 'none'
    if had and isinstance(made, dict) and made.get('mark') == menu.mark(ui):
        return 'there'
    try:
        data = menu.build(ui)
    except OSError:
        raise               # it can't be read right now, which says nothing about the menu
    except Exception as e:
        say('the game\'s menu has changed too much, so there are no buttons: %r' % e)
        if had:
            os.remove(ours)
        return 'none'
    put(ours, data)
    with io.open(path, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'mark': menu.mark(ui)}))
    say('made the main menu with our buttons. It shows at the next start')
    return 'changed' if had else 'new'


def install(folder=None):
    folder = folder or os.path.join(user_dir(), FOLDER)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    config = read_config(folder)
    if config.get('off') is True:
        return None
    fresh_log(folder)
    say = functools.partial(log, folder)
    from housemates.spool import Link
    try:
        buttons = make_menu(folder, say)
    except Exception:
        say(traceback.format_exc())
        buttons = 'there' if os.path.isfile(menu_file(folder)) else 'none'       # it is in use
    mirror = install_mirror(folder, config, 'alone', Link(folder))
    if buttons in ('new', 'none'):
        from housemates.choice import NEXT_TIME
        mirror.choice.offer = NEXT_TIME if buttons == 'new' else ''
    elif buttons == 'changed':
        mirror.menu_is_old = True
        mirror.early.append('The game was updated, and the main menu with the Housemates buttons is still from before. Close the game and '
                            'open it once more, and it is right again.')
    return mirror


COULD_NOT = 'Housemates could not start, so you can only play alone. That usually happens after a game update, until there is a newer ' \
            'Housemates. What went wrong is in Housemates/housemates.log.'


def cannot_start(folder, why=COULD_NOT):
    """Our player would click the buttons and nothing would happen, so say why on the first lot. With as little of the game as possible."""
    from zone import Zone
    told = []

    def say(_zone):
        if told:
            return
        told.append(True)
        import services
        from sims4.localization import LocalizationHelperTuning
        from ui.ui_dialog_notification import UiDialogNotification
        words = lambda text: lambda *_args, **_kwargs: LocalizationHelperTuning.get_raw_text(text)
        UiDialogNotification.TunableFactory().default(
            services.active_sim_info(), title=words('Housemates'), text=words(why)).show_dialog()
    run_after(Zone, 'on_loading_screen_animation_finished', guarded(folder, say))


try:
    if user_dir() is not None:      # a tool that only wants to read some of this must not take the connection from a running game
        install()
except Exception:
    log(os.path.join(user_dir(), FOLDER), traceback.format_exc())
    try:
        cannot_start(os.path.join(user_dir(), FOLDER))
    except Exception:
        log(os.path.join(user_dir(), FOLDER), traceback.format_exc())
