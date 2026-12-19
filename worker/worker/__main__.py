import argparse
from .seed import seed, reload_roads, reload_households
from .runner import loop

ap = argparse.ArgumentParser(prog='python -m worker')
ap.add_argument('command', nargs='?', default='serve', choices=['serve', 'seed', 'reload-roads', 'reload-households'])
ap.add_argument('--force-seed', action='store_true')
a = ap.parse_args()
if a.command == 'reload-roads':
    reload_roads()
elif a.command == 'reload-households':
    reload_households()
else:
    seed(force=a.force_seed)
    if a.command == 'serve':
        loop()
