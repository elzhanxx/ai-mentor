"""Verify a fixed synthetic transcript's checkpoint and actual restarted reply.

Usage: python verify-replayed-dialogue.py SYNTHETIC_REPORT OUTPUT_REPORT
No earlier turn is regenerated or counted as a new model response.
"""

import importlib
import argparse
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
evaluation = importlib.import_module('evaluate-local')
from mentor_local.chat import Tutor
from mentor_local.runtime import LocalRuntime
from mentor_local.storage import SessionStore, fresh_session, timestamp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('output')
    parser.add_argument('--refresh-ending', action='store_true', help='Execute the final closing request again on the current implementation')
    args = parser.parse_args()
    source, output = Path(args.source), Path(args.output)
    rows = [json.loads(line) for line in source.read_text('utf-8').splitlines()]
    if rows[0].get('memory_source') != 'synthetic templates only':
        raise ValueError('Only a synthetic evaluation transcript is accepted')
    turns = [row for row in rows if row.get('record_type') == 'turn' and row.get('phase') != 'after_restart']
    if not turns or any('error' in row for row in turns):
        raise ValueError('A complete, successful transcript is required')
    cases_file = ROOT / 'tests' / 'teaching-dialogues.json'
    case = next(case for case in json.loads(cases_file.read_text('utf-8')) if case['id'] == turns[0]['dialogue'])
    if len(turns) != len(case['turns']) or [row['prompt'] for row in turns] != case['turns']:
        raise ValueError('Transcript must contain all scripted turns, in order')
    runtime = LocalRuntime(ROOT)
    runtime.start()
    if not runtime.model_present():
        raise ValueError('Selected model is not installed')
    with output.open('x', encoding='utf-8', buffering=1) as log, tempfile.TemporaryDirectory(prefix='mentor-restart-check-') as temporary:
        fixture = Path(temporary)
        evaluation.create_fixture(fixture, None)
        metadata = evaluation.run_metadata(runtime, fixture, cases_file, args, [case])
        metadata['replayed_transcript'] = evaluation.file_fingerprint(source, str(source.resolve()))
        metadata['replayed_turns'] = len(turns) - int(args.refresh_ending)
        metadata['replay_note'] = 'Earlier synthetic replies are supplied as history, not regenerated or scored as new replies.'
        metadata['sources'].append(evaluation.file_fingerprint(Path(__file__), 'scripts/verify-replayed-dialogue.py'))
        log.write(json.dumps(metadata, ensure_ascii=False) + '\n')
        store = SessionStore(fixture / 'sessions', 'replayed')
        state = fresh_session('replayed')
        state['lesson'] = case['lesson']
        if args.refresh_ending and not turns[-1]['prompt'].casefold().startswith('закончили'):
            raise ValueError('Only a closing request can be refreshed')
        for turn in (turns[:-1] if args.refresh_ending else turns):
            state['messages'].extend([
                {'role': 'user', 'content': turn['prompt'], 'at': timestamp()},
                {'role': 'assistant', 'content': turn['answer'], 'at': timestamp()},
            ])
        store.save(state)
        measured = evaluation.MeasuredRuntime(runtime)
        tutor = Tutor(fixture, measured, store)
        results = []
        if args.refresh_ending:
            ending = evaluation.measure_operation(measured, lambda emit: tutor.reply(turns[-1]['prompt'], emit))
            ending.update({'record_type': 'turn', 'dialogue': case['id'], 'turn': len(turns), 'phase': 'ending_refresh', 'prompt': turns[-1]['prompt']})
            log.write(json.dumps(ending, ensure_ascii=False) + '\n')
            results.append(ending)
            if 'error' in ending:
                raise RuntimeError(ending['error'])
        def checkpoint(_emit):
            note = tutor.checkpoint()
            reopened = Tutor(fixture, measured, SessionStore(fixture / 'sessions', 'replayed'))
            persisted = reopened.state['checkpoint'] == note and reopened.state['messages'] == tutor.state['messages']
            return {'checkpoint': note, 'persisted_after_restart': persisted, 'flags': [] if persisted else ['restart_mismatch']}
        result = evaluation.measure_operation(measured, checkpoint)
        result.update({'record_type': 'checkpoint', 'dialogue': case['id']})
        log.write(json.dumps(result, ensure_ascii=False) + '\n')
        if 'error' in result:
            raise RuntimeError(result['error'])
        reopened = Tutor(fixture, measured, SessionStore(fixture / 'sessions', 'replayed'))
        prompt = 'Продолжить. Напомни один следующий шаг с учётом нашей беседы, без нового урока.'
        continuation = evaluation.measure_operation(measured, lambda emit: reopened.reply(prompt, emit))
        continuation.update({'record_type': 'turn', 'dialogue': case['id'], 'turn': len(turns) + 1, 'phase': 'after_restart', 'prompt': prompt})
        log.write(json.dumps(continuation, ensure_ascii=False) + '\n')
        log.write(json.dumps(evaluation.summary_record(results + [result, continuation], 1), ensure_ascii=False) + '\n')
        print('Checkpoint persisted:', result['persisted_after_restart'], '; continued:', 'error' not in continuation, flush=True)


if __name__ == '__main__':
    main()
