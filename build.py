"""Compile the mod with the game's own Python 3.7 and zip it. Mac only, with The Sims 4 and Apple's command line tools.

usage: build.py [--tools] [folder of The Sims 4.app]

--tools puts the developers' own tools in as well, which can do anything to a game. No release has them.
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
given = [one for one in sys.argv[1:] if one != '--tools']
APP = given[0] if given else '/Applications/EA Games/The Sims 4.app'
TOOLS = () if '--tools' in sys.argv[1:] else ('experiments.pyc', 'probe.pyc')
OUT, RUNNER = os.path.join(ROOT, 'build'), os.path.join(ROOT, 'build', 'py37run')

os.makedirs(OUT, exist_ok=True)
shutil.rmtree(os.path.join(OUT, 'housemates'), ignore_errors=True)      # what this script compiled last time
LIBRARIES = os.path.join(APP, 'Contents', 'Frameworks')
subprocess.run(['cc', '-o', RUNNER, os.path.join(ROOT, 'tools', 'py37run.c'), os.path.join(LIBRARIES, 'libpython370.dylib'),
                '-Wl,-rpath,' + LIBRARIES], check=True)
done = subprocess.run([RUNNER, os.path.join(APP, 'Contents/Data/Simulation/Gameplay/base.zip/lib'),
                os.path.join(ROOT, 'tools', 'compile37.py'), os.path.join(ROOT, 'mod', 'housemates'), OUT],
               stderr=subprocess.PIPE)
if done.returncode:
    sys.exit(done.stderr.decode('utf-8', 'replace') or 'The mod could not be compiled.')
with zipfile.ZipFile(os.path.join(OUT, 'housemates.ts4script'), 'w', zipfile.ZIP_DEFLATED) as z:
    for name in sorted(os.listdir(os.path.join(OUT, 'housemates'))):
        if name not in TOOLS:
            with open(os.path.join(OUT, 'housemates', name), 'rb') as f:
                code = f.read()
            # Neither the time its source was changed nor that of the build, so the same source always makes the same file
            z.writestr(zipfile.ZipInfo('housemates/' + name, (2026, 1, 1, 0, 0, 0)), code[:8] + bytes(4) + code[12:], zipfile.ZIP_DEFLATED)
subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'phone_app.py'), os.path.join(OUT, 'Housemates_Phone.package')], check=True)
print('built build/housemates.ts4script')
