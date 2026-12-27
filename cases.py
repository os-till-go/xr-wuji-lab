"""Reproducible table-top cases from the pinned, public RoboTwin evaluation table."""
import hashlib
import json
from pathlib import Path

TABLE = (Path(__file__).resolve().parent / 'vendor/HexaShell/hexashell/benches'
         / 'robotwin/eval_seeds.json')
TASKS = {'B': ('blocks_ranking_rgb', 1200), 'C': ('place_cans_plasticbox', 800)}
DEFAULT = 'B01'
CONFIG = 'demo_randomized'


def cases():
    data = json.loads(TABLE.read_text(encoding='utf8'))
    if data['task_config'] != CONFIG:
        raise ValueError('unexpected evaluation config')
    result = {}
    for code, (task, steps) in TASKS.items():
        rows = data['tasks'][task]
        if len(rows) != 5 or len({row['seed'] for row in rows}) != 5:
            raise ValueError('expected five distinct seeds per task')
        for index, row in enumerate(rows, 1):
            key = f'{code}{index:02}'
            text = row['task_language']
            if not text.strip() or type(row['seed']) is not int:
                raise ValueError(f'invalid evaluation entry: {key}')
            result[key] = dict(case=key, task=task, seed=row['seed'], config=CONFIG,
                               step_limit=steps, instruction=text,
                               instruction_sha256=hashlib.sha256(text.encode()).hexdigest())
    return result


def select(case=None, task=None, config=None, seed=None):
    """Named selections cannot silently change seed, config or instruction."""
    if case is None and task is None and config is None and seed is None:
        case = DEFAULT
    if case is not None:
        if any(v is not None for v in (task, config, seed)):
            raise ValueError('use --case alone or explicit --task/--config/--seed')
        if case not in cases():
            raise ValueError('unknown case, use B01..B05 or C01..C05')
        return cases()[case]
    if not task:
        raise ValueError('manual config or seed requires --task')
    known = task in {v[0] for v in TASKS.values()}
    config = config or (CONFIG if known else 'demo_clean')
    if seed is None:
        seed = 100000 if known else 0
    for spec in cases().values():
        if (task, config, seed) == (spec['task'], spec['config'], spec['seed']):
            return spec
    return dict(case=None, task=task, config=config, seed=seed)


def verify_start(spec, state):
    for field in ('task', 'seed', 'step_limit'):
        if field in spec and state.get(field) != spec[field]:
            raise ValueError(f'{field} mismatch: expected {spec[field]}, got {state.get(field)}')
    if state.get('steps') != 0 or state.get('physics_step') != 0 or state.get('done') is not False:
        raise ValueError('not a fresh episode')
    if spec.get('instruction') and state.get('instruction') not in ('', None, spec['instruction']):
        raise ValueError('environment instruction conflicts with evaluation table')
