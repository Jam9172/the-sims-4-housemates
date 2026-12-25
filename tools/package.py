"""Put what a player needs into one zip: the mod, its phone app, a short text and the license. Run build.py first.

usage: package.py. The files are not in a folder of their own, because the game only looks one folder deep for script mods.
"""
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'build')
with open(os.path.join(ROOT, 'mod', 'housemates', '__init__.py'), encoding='utf-8') as f:
    VERSION = re.search(r"^VERSION = '([^']+)'", f.read(), re.M).group(1)
FILES = (('housemates.ts4script', os.path.join(BUILD, 'housemates.ts4script')),
         ('Housemates_Phone.package', os.path.join(BUILD, 'Housemates_Phone.package')),
         ('Read me first.txt', os.path.join(ROOT, 'Read me first.txt')), ('LICENSE.txt', os.path.join(ROOT, 'LICENSE')))
missing = [path for _name, path in FILES if not os.path.isfile(path)]
if missing:
    sys.exit('Run build.py first. Missing: %s' % ', '.join(missing))
with zipfile.ZipFile(FILES[0][1]) as z:
    if 'housemates/courier.pyc' not in z.namelist() or 'housemates/experiments.pyc' in z.namelist():
        sys.exit('That build is an old one, or one with the developers\' tools.')
out = os.path.join(BUILD, 'Housemates-%s.zip' % VERSION)
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for name, path in FILES:
        with open(path, 'rb') as f:
            data = f.read()
        if name.endswith('.txt'):
            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)       # the same files always make the same zip
print('packed build/%s' % os.path.basename(out))
