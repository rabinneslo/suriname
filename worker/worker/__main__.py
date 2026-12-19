import argparse
from .seed import seed
from .runner import loop

ap = argparse.ArgumentParser(prog='python -m worker')
ap.add_argument('command', nargs='?', default='serve', choices=['serve', 'seed'])
ap.add_argument('--force-seed', action='store_true')
a = ap.parse_args()
seed(force=a.force_seed)
if a.command == 'serve':
    loop()
