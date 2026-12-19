import argparse
from .seed import seed, reload_roads
from .runner import loop

ap = argparse.ArgumentParser(prog='python -m worker')
ap.add_argument('command', nargs='?', default='serve', choices=['serve', 'seed', 'reload-roads'])
ap.add_argument('--force-seed', action='store_true')
a = ap.parse_args()
if a.command == 'reload-roads':
    reload_roads()
else:
    seed(force=a.force_seed)
    if a.command == 'serve':
        loop()
