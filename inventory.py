"""Index a LOCAL deployment by filename. No content reads, execution or uploads."""
import argparse
import json
import os
from pathlib import Path
import re
import time

RULES = {
    'policy': r'pi0[._-]?5|pi05|(?:^|[_-])ode(?:[_-]|\.)|openpi|lerobot|policy',
    'deployment': r'client|deploy|inference|serve|launch|rollout|replay|dockerfile|compose|requirements|environment\.ya?ml',
    'weights': r'\.(safetensors|ckpt|pth|pt|onnx|bin)$|^(_metadata|manifest\.ocdbt)$',
    'transforms': r'norm|stats|processor|transform|tokenizer|dataset_info|info\.json',
    'robot': r'wuji|franka|fr3|camera|joint|controller|calib|\.urdf$',
    'evidence': r'\.(mp4|mcap|bag|jsonl)$|summary|result|metrics',
}
SKIP = {'.git', 'node_modules', '.venv', 'venv', '.cache', '__pycache__', '.ssh', 'site-packages'}
PRIVATE = re.compile(r'credential|password|\.env|secret|token\b|\.pem$|\.key$|id_rsa', re.I)


def scan(root, limit=200):
    files = {k: [] for k in RULES}
    counts = dict.fromkeys(RULES, 0)
    errors = []

    def inaccessible(err):
        errors.append(err.errno)

    for here, dirs, names in os.walk(root, followlinks=False, onerror=inaccessible):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not PRIVATE.search(d)
                         and not (Path(here) / d).is_symlink())
        for name in sorted(names):
            path = Path(here) / name
            if PRIVATE.search(name) or path.is_symlink():
                continue
            for label, rule in RULES.items():
                if re.search(rule, name, re.I):
                    counts[label] += 1
                    if len(files[label]) < limit:
                        files[label].append(path.relative_to(root).as_posix())
    return {'matches': counts, 'paths': files, 'per_category_limit': limit,
            'unreadable_directories': len(errors)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='one trusted project or checkpoint directory')
    args = parser.parse_args()
    root = args.root.expanduser().resolve(strict=True)
    if not root.is_dir() or root == Path(root.anchor) or root == Path.home():
        parser.error('Choose a project directory, not a filesystem root or home')
    dest = Path(__file__).resolve().parent / 'local' / f'inventory-{time.time_ns()}.json'
    result = scan(root)
    dest.parent.mkdir(exist_ok=True)
    with dest.open('x', encoding='utf8') as fout:
        json.dump(result, fout, indent=2, ensure_ascii=False)
    print(result['matches'])
    print('Private local report:', dest.name, 'under local/')
