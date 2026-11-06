"""Exercise natural corrections, intermediate checkpoints and process-level reopening."""

import argparse
import importlib
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
evaluation = importlib.import_module('evaluate-local')

from mentor_local.chat import Tutor
from mentor_local.runtime import LocalRuntime
from mentor_local.storage import SessionStore


def main():
    parser = argparse.ArgumentParser()
    evaluation.add_common_arguments(parser)
    args = parser.parse_args()
    cases_file = ROOT / 'tests' / 'continuity-scenarios.json'
    cases = evaluation.select_cases(json.loads(cases_file.read_text('utf-8')), args, parser)
    runtime = LocalRuntime(ROOT)
    evaluation.configure_runtime(runtime, args)
    output = evaluation.report_path(args, 'continuity', runtime.config['model']['name'])
    output.parent.mkdir(parents=True, exist_ok=True)
    results = []
    print(f'{len(cases)} continuity dialogues; output={output}', flush=True)
    with output.open('x', encoding='utf-8', buffering=1) as log, tempfile.TemporaryDirectory(prefix='mentor-continuity-') as temporary:
        runtime.start()
        if not runtime.model_present():
            raise SystemExit('Selected model is not installed')
        fixture = Path(temporary)
        evaluation.create_fixture(fixture, args.prompt_file)
        log.write(json.dumps(evaluation.run_metadata(runtime, fixture, cases_file, args, cases), ensure_ascii=False) + '\n')
        measured = evaluation.MeasuredRuntime(runtime)
        for case in cases:
            directory = fixture / 'sessions'
            tutor = Tutor(fixture, measured, SessionStore(directory, case['id']))
            tutor.select_lesson(case['lesson'])
            for turn, prompt in enumerate(case['turns'], 1):
                result = evaluation.measure_operation(measured, lambda emit: tutor.reply(prompt, emit))
                result.update({'record_type': 'turn', 'dialogue': case['id'], 'turn': turn, 'prompt': prompt, 'review_criteria': case['review']})
                log.write(json.dumps(result, ensure_ascii=False) + '\n')
                results.append(result)
                print(f'{case["id"]} {turn}/{len(case["turns"])} {result["elapsed_seconds"]}s', flush=True)
                if 'error' in result:
                    break
                if turn in case.get('checkpoint_after', []):
                    def checkpoint(emit):
                        before = json.loads(json.dumps(tutor.state, ensure_ascii=False))
                        note = tutor.checkpoint()
                        reopened = Tutor(fixture, measured, SessionStore(directory, case['id']))
                        retained = (reopened.state['messages'] == before['messages']
                                    and reopened.state['lesson'] == before['lesson']
                                    and reopened.state['checkpoint'] == note)
                        return {'checkpoint': note, 'persisted_after_restart': retained,
                                'flags': [] if retained else ['checkpoint_restart_mismatch']}
                    saved = evaluation.measure_operation(measured, checkpoint)
                    saved.update({'record_type': 'checkpoint', 'dialogue': case['id'], 'after_turn': turn})
                    log.write(json.dumps(saved, ensure_ascii=False) + '\n')
                    results.append(saved)
                    print(f'{case["id"]} checkpoint at {turn}: persisted={saved.get("persisted_after_restart")} {saved["elapsed_seconds"]}s', flush=True)
                    # Reopen even after a failed note: completed exchanges must survive.
                    tutor = Tutor(fixture, measured, SessionStore(directory, case['id']))
        log.write(json.dumps(evaluation.summary_record(results, len(cases)), ensure_ascii=False) + '\n')
    print('Completed. Read actual replies, quote evidence and latest facts; this is synthetic practice.', flush=True)


if __name__ == '__main__':
    main()
