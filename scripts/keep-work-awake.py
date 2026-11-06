"""Temporary system-only power request for the explicitly requested continuous run."""

import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--until', required=True)
    args = parser.parse_args()
    deadline = datetime.fromisoformat(args.until)
    if deadline.tzinfo is None or deadline <= datetime.now(timezone.utc):
        raise ValueError('Нужен будущий срок с часовым поясом.')
    if os.name != 'nt':
        raise ValueError('Этот временный запрос питания предназначен для Windows.')
    state_file = ROOT / '.local' / 'keep-awake-state.json'
    stop_file = ROOT / '.local' / 'stop-keep-awake'
    state_file.parent.mkdir(parents=True, exist_ok=True)
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    set_state.argtypes = [ctypes.c_uint]
    set_state.restype = ctypes.c_uint
    previous = set_state(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED; no display request.
    state = {'pid': os.getpid(), 'until': args.until, 'status': 'holding' if previous else 'failed', 'display_required': False, 'stop_file': str(stop_file)}
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), 'utf-8')
    if not previous:
        raise OSError('Windows не приняла временный запрос предотвращения сна.')
    try:
        while not stop_file.exists():
            remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                break
            time.sleep(min(30, remaining))
    finally:
        set_state(0x80000000)
        state['status'] = 'released'
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), 'utf-8')


if __name__ == '__main__':
    main()
