"""Replay fixed synthetic learning dialogues and test checkpoint continuity."""

import argparse
import importlib
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Both public commands share reporting and measurements; this module's file name
# keeps the existing command line compatible.
evaluation = importlib.import_module("evaluate-local")

from mentor_local.chat import Tutor
from mentor_local.runtime import LocalRuntime
from mentor_local.storage import SessionStore


def main(argv=None):
    parser = argparse.ArgumentParser()
    evaluation.add_common_arguments(parser)
    parser.add_argument('--max-turns', type=evaluation.positive_int, help='At most this many scripted turns per dialogue, excluding an optional resumed turn')
    parser.add_argument('--skip-checkpoints', action='store_true', help='Skip the additional checkpoint model call')
    parser.add_argument('--resume-after-checkpoint', action='store_true', help='After checkpoint persistence, add one continuation turn using the reopened tutor')
    args = parser.parse_args(argv)
    if args.resume_after_checkpoint and args.skip_checkpoints:
        parser.error('--resume-after-checkpoint requires checkpoints; remove --skip-checkpoints')
    cases_file = ROOT / 'tests' / 'teaching-dialogues.json'
    cases = evaluation.select_cases(json.loads(cases_file.read_text('utf-8')), args, parser)
    runtime = LocalRuntime(ROOT)
    evaluation.configure_runtime(runtime, args)
    output = evaluation.report_path(args, 'dialogues', runtime.config['model']['name'])
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f'{len(cases)} synthetic dialogues; model={runtime.config["model"]["name"]}; output={output}', flush=True)
    results = []
    with output.open('x', encoding='utf-8', buffering=1) as log, tempfile.TemporaryDirectory(prefix='mentor-dialogues-') as temporary:
        runtime.start()
        if not runtime.model_present():
            raise SystemExit('Selected model is not installed')
        fixture = Path(temporary)
        evaluation.create_fixture(fixture, args.prompt_file)
        log.write(json.dumps(evaluation.run_metadata(runtime, fixture, cases_file, args, cases), ensure_ascii=False) + '\n')
        measured = evaluation.MeasuredRuntime(runtime)
        for case in cases:
            store = SessionStore(fixture / 'sessions', case['id'])
            tutor = Tutor(fixture, measured, store)
            tutor.select_lesson(case['lesson'])
            turns = case['turns'][:args.max_turns] if args.max_turns is not None else case['turns']
            failed = False
            for turn, prompt in enumerate(turns, 1):
                result = evaluation.measure_operation(measured, lambda emit: tutor.reply(prompt, emit))
                result.update({'record_type': 'turn', 'dialogue': case['id'], 'turn': turn, 'prompt': prompt, 'prompt_characters': len(prompt), 'seconds': result['elapsed_seconds'], 'model': runtime.config['model']['name']})
                log.write(json.dumps(result, ensure_ascii=False) + '\n')
                results.append(result)
                print(f'{case["id"]} turn {turn}/{len(turns)} {result["seconds"]}s', flush=True)
                if 'error' in result:
                    failed = True
                    break
            if case.get('checkpoints') and not args.skip_checkpoints and not failed:
                reopened = None

                def checkpoint(emit):
                    nonlocal reopened
                    note = tutor.checkpoint()
                    reopened = Tutor(fixture, measured, SessionStore(fixture / 'sessions', case['id']))
                    saved = reopened.state.get('checkpoint') == note
                    return {'checkpoint': note, 'persisted_after_restart': saved, 'flags': [] if saved else ['checkpoint_not_persisted']}

                result = evaluation.measure_operation(measured, checkpoint)
                result.update({'record_type': 'checkpoint', 'dialogue': case['id']})
                log.write(json.dumps(result, ensure_ascii=False) + '\n')
                results.append(result)
                print(f'{case["id"]} checkpoint persisted={result.get("persisted_after_restart", False)} {result["elapsed_seconds"]}s', flush=True)
                if args.resume_after_checkpoint and result.get('checkpoint') is not None and result.get('persisted_after_restart') and reopened is not None:
                    prompt = 'Продолжить. Напомни один следующий шаг с учётом нашей беседы, без нового урока.'
                    result = evaluation.measure_operation(measured, lambda emit: reopened.reply(prompt, emit))
                    result.update({'record_type': 'turn', 'dialogue': case['id'], 'turn': len(turns) + 1,
                                   'phase': 'after_restart', 'prompt': prompt, 'prompt_characters': len(prompt),
                                   'seconds': result['elapsed_seconds'], 'model': runtime.config['model']['name']})
                    log.write(json.dumps(result, ensure_ascii=False) + '\n')
                    results.append(result)
                    print(f'{case["id"]} after restart turn {len(turns) + 1} {result["seconds"]}s', flush=True)
        log.write(json.dumps(evaluation.summary_record(results, len(cases)), ensure_ascii=False) + '\n')
    print('Completed. Read the full dialogue and checkpoint for quality; automated metrics do not assess teaching quality.', flush=True)


if __name__ == '__main__':
    main()
