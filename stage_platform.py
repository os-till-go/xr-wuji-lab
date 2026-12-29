"""Prepare a private Cerebellum source tree with Stop receipt logging for simulation."""
import argparse
from pathlib import Path
import shutil

import lab


def stage_platform(out):
    lab.check_sources()
    source = lab.XR / "xr-cerebellum/cerebellum"
    target = Path("robot/src/cerebellum_robot/rap_connection.py")
    original = (source / target).read_text(encoding="utf8")
    mark = "                raise RuntimeError('RAP stop acknowledgement missing')"
    if original.count(mark) != 1 or original.count("    def unary_write(") != 1:
        raise ValueError("review RAP client Stop handling before staging")
    # After native confirmation, before Control discards the operation identifiers.
    # Evidence I/O must never make an acknowledged write look retryable.
    code = original.replace(mark, mark + '''
            if capability == 'stop':
                try:
                    import json, os, time as _clock
                    row = dict(mono_ns=_clock.monotonic_ns(), request_id=terminal.request_id,
                        operation_id=terminal.operation_id, status=terminal.status, stopped=True,
                        outcome=terminal.WhichOneof("outcome"), event=terminal.event_type,
                        request_match=terminal.request_id == request.request_id,
                        handoff=values.get('reason') == 'platform ownership handoff')
                    with open(os.environ["XR_ACCEPT_LOG"],'a') as stream:
                        stream.write(json.dumps(row)+'\\n')
                        stream.flush()
                        os.fsync(stream.fileno())
                except Exception:
                    print('Stop evidence unavailable', flush=True)
''')
    compile(code, str(out / target), "exec")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    shutil.copytree(source, out, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", "node_modules"))
    (out / target).write_text(code, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new private directory")
    stage_platform(parser.parse_args().out)
