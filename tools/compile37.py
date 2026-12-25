"""Compile one package directory to .pyc. Runs on the game's Python 3.7 (build/py37run).

argv: <source package dir> <output dir>
"""
import os
import py_compile
import sys

source_dir, out_dir = sys.argv[1], sys.argv[2]
package = os.path.basename(source_dir.rstrip('/'))
target = os.path.join(out_dir, package)
if not os.path.isdir(target):
    os.makedirs(target)
count = 0
for name in sorted(os.listdir(source_dir)):
    if name.endswith('.py'):
        py_compile.compile(os.path.join(source_dir, name), cfile=os.path.join(target, name + 'c'),
                           dfile='%s/%s' % (package, name), doraise=True)
        count += 1
print('compiled %d module(s) with Python %s' % (count, sys.version.split()[0]))
