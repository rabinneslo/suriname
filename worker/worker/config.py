import os
from pathlib import Path

ROOT = Path(os.environ.get('APP_ROOT', Path(__file__).resolve().parents[2]))
DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql://sim:sim@localhost:5432/sim')
DATA_DIR = Path(os.environ.get('DATA_DIR', ROOT / '.data'))          # generated files (population, run scratch)
POPULATION_CODE = ROOT / 'population'
SIM_SCRIPT = ROOT / 'sim' / 'sim.py'
STATIC_DATA = ROOT / 'data'
SCHEMA_SQL = ROOT / 'db' / 'init' / '001_schema.sql'
# runs queued automatically on an empty database so the app has something to show
DEFAULT_RUNS = [s.strip() for s in os.environ.get('DEFAULT_RUNS', 'oil_balanced,no_oil,oil_spend_more,oil_balanced_solar').split(',') if s.strip()]
DEFAULT_HOURS = os.environ.get('DEFAULT_HOURS', 'sample')
DEFAULT_YEARS = os.environ.get('DEFAULT_YEARS', '2027-2035')
POPULATION_SEED = int(os.environ.get('POPULATION_SEED', '2024'))
