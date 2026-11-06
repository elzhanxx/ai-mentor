"""Run synthetic tutor scenarios against the local model; preserve user memory."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mentor_local.chat import Tutor
from mentor_local.runtime import LocalRuntime
from mentor_local.storage import SessionStore


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError("must be finite")
    return number


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model")
    parser.add_argument("--only", help="Comma-separated scenario IDs; unknown IDs are errors")
    parser.add_argument("--output", help="New JSONL report; existing files are never overwritten")
    parser.add_argument("--max-cases", type=positive_int, help="Run at most this many selected cases")
    parser.add_argument("--prompt-file", help="Alternative tutor instructions for this synthetic run only")
    parser.add_argument("--context-length", type=positive_int)
    parser.add_argument("--response-tokens", type=positive_int, help="Upper output token budget per model call")
    parser.add_argument("--temperature", type=finite_float)
    parser.add_argument("--presence-penalty", type=finite_float)
    parser.add_argument('--thinking', choices=('auto', 'on', 'off'), default='auto', help='Controlled model-thinking experiment; does not change the application default')


def select_cases(cases: list[dict], args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[dict]:
    if args.only is not None:
        selected = {value.strip() for value in args.only.split(",") if value.strip()}
        unknown = selected - {case["id"] for case in cases}
        if unknown or not selected:
            parser.error("Unknown or empty scenario ID: " + ", ".join(sorted(unknown or {"(empty)"})))
        cases = [case for case in cases if case["id"] in selected]
    if args.max_cases is not None:
        cases = cases[:args.max_cases]
    if args.presence_penalty is not None and abs(args.presence_penalty) > 2:
        parser.error("--presence-penalty must be between -2 and 2")
    if args.temperature is not None and args.temperature < 0:
        parser.error("--temperature must be nonnegative")
    if args.prompt_file is not None and not Path(args.prompt_file).is_file():
        parser.error("--prompt-file must identify an existing file")
    return cases


def configure_runtime(runtime: LocalRuntime, args: argparse.Namespace) -> None:
    if args.model:
        runtime.config["model"]["name"] = args.model
    for key in ("context_length", "response_tokens", "temperature", "presence_penalty"):
        value = getattr(args, key)
        if value is not None:
            runtime.config[key] = value
    if getattr(args, 'thinking', 'auto') != 'auto':
        runtime.config['evaluation_thinking_override'] = args.thinking == 'on'


def report_path(args: argparse.Namespace, prefix: str, model: str) -> Path:
    model_id = re.sub(r"[^\w.-]", "-", model)
    return Path(args.output) if args.output else ROOT / "reports" / f"{prefix}-{model_id}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}Z.jsonl"


def create_fixture(fixture: Path, prompt_file: str | None) -> None:
    # Deliberately copy templates, never the user's memory or saved conversations.
    for name in ("mentor.prompt.txt", "templates", "lessons"):
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(source, fixture / name)
        else:
            shutil.copy2(source, fixture / name)
    if (ROOT / "mentor.local.prompt.txt").is_file():
        shutil.copy2(ROOT / "mentor.local.prompt.txt", fixture / "mentor.local.prompt.txt")
    (fixture / "memory").mkdir()
    for name in ("profile.md", "progress.md"):
        shutil.copy2(fixture / "templates" / name, fixture / "memory" / name)
    if prompt_file:
        for name in ("mentor.prompt.txt", "mentor.local.prompt.txt"):
            shutil.copy2(Path(prompt_file), fixture / name)


def file_fingerprint(path: Path, label: str) -> dict:
    data = path.read_bytes()
    return {"path": label, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def run_metadata(runtime: LocalRuntime, fixture: Path, cases_file: Path, args: argparse.Namespace, selected: list[dict]) -> dict:
    sources = [file_fingerprint(cases_file, str(cases_file.relative_to(ROOT)))]
    for directory, pattern in ((ROOT / "mentor_local", "*.py"), (ROOT / "scripts", "evaluate-*.py")):
        sources.extend(file_fingerprint(path, str(path.relative_to(ROOT))) for path in sorted(directory.glob(pattern)))
    sources.append(file_fingerprint(ROOT / "local-runtime.lock.json", "local-runtime.lock.json"))
    sources.extend(file_fingerprint(path, "fixture/" + path.relative_to(fixture).as_posix()) for path in sorted(fixture.rglob("*")) if path.is_file())
    tags = runtime.json_request("/api/tags", timeout=5)
    identity = next((item for item in tags.get("models", []) if item.get("name") == runtime.config["model"]["name"]), {})
    return {
        "record_type": "run", "schema_version": 2,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "suite": str(cases_file.relative_to(ROOT)), "selected_ids": [case["id"] for case in selected],
        "arguments": vars(args), "runtime_parameters": runtime.config,
        "runtime_version": runtime.json_request("/api/version", timeout=5).get("version"),
        "model_identity": identity, "sources": sources,
        "host": {"platform": platform.platform(), "processor": platform.processor(), "machine": platform.machine(), "logical_cpu_count": os.cpu_count(), "python": platform.python_version()},
        "memory_source": "synthetic templates only",
        "quality_assessment": "Manual review required. Flags are inspection aids, not a semantic quality score.",
        "latency_definitions": {
            "first_model_content_seconds": "First nonempty raw model content chunk; may precede filtering and tool completion.",
            "first_model_thinking_seconds": "First nonempty model thinking chunk, never displayed or copied to this report.",
            "first_model_activity_seconds": "First nonempty raw model content or thinking chunk.",
            "first_visible_text_seconds": "First nonempty text emitted by Tutor to its user interface; null if nothing emitted.",
            "elapsed_seconds": "Complete Tutor operation including model calls, tools, filtering and session writes.",
        },
    }


class MeasuredRuntime:
    """Observe model calls without altering generation or confusing raw text with visible text."""

    def __init__(self, runtime: LocalRuntime):
        self.runtime = runtime
        self.calls: list[dict] = []
        self.started = time.monotonic()
        self.first_content = None
        self.first_thinking = None

    def __getattr__(self, name):
        return getattr(self.runtime, name)

    def reset_measurements(self) -> None:
        self.calls = []
        self.started = time.monotonic()
        self.first_content = None
        self.first_thinking = None

    def chat(self, messages: list[dict], **options):
        if 'evaluation_thinking_override' in self.runtime.config:
            options = {**options, 'think': self.runtime.config['evaluation_thinking_override']}
        started = time.monotonic()
        call = {
            "input_messages": len(messages),
            "input_characters": sum(len(item.get("content", "")) for item in messages),
            "system_characters": sum(len(item.get("content", "")) for item in messages if item.get("role") == "system"),
            "options": options,
            "first_model_content_seconds": None,
            "first_model_thinking_seconds": None,
            "output_characters": 0,
        }
        self.calls.append(call)
        try:
            for event in self.runtime.chat(messages, **options):
                content = event.get("message", {}).get("content", "")
                thinking = event.get("message", {}).get("thinking", "")
                call["output_characters"] += len(content)
                if content and call["first_model_content_seconds"] is None:
                    now = time.monotonic()
                    call["first_model_content_seconds"] = round(now - started, 4)
                    if self.first_content is None:
                        self.first_content = round(now - self.started, 4)
                if thinking and call["first_model_thinking_seconds"] is None:
                    now = time.monotonic()
                    call["first_model_thinking_seconds"] = round(now - started, 4)
                    if self.first_thinking is None:
                        self.first_thinking = round(now - self.started, 4)
                if event.get("done"):
                    call["done_reason"] = event.get("done_reason")
                    for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration", "prompt_eval_count", "eval_count"):
                        call[key] = event.get(key)
                    duration, count = event.get("eval_duration"), event.get("eval_count")
                    call["generation_tokens_per_second"] = round(count * 1e9 / duration, 3) if duration and count is not None else None
                yield event
        finally:
            call["elapsed_seconds"] = round(time.monotonic() - started, 4)


def measure_operation(runtime: MeasuredRuntime, operation) -> dict:
    runtime.reset_measurements()
    first_visible = None

    def emit(text: str):
        nonlocal first_visible
        if text and first_visible is None:
            first_visible = round(time.monotonic() - runtime.started, 4)

    try:
        result = operation(emit)
    except Exception as error:
        result = {"error": f"{type(error).__name__}: {error}", "flags": ["runtime_error"]}
    totals = {"request_count": len(runtime.calls)}
    for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration", "prompt_eval_count", "eval_count"):
        samples = [item[key] for item in runtime.calls if isinstance(item.get(key), (int, float))]
        totals[key] = sum(samples) if samples else None
    activities = [value for value in (runtime.first_content, runtime.first_thinking) if value is not None]
    result.update({
        "elapsed_seconds": round(time.monotonic() - runtime.started, 4),
        "first_visible_text_seconds": first_visible,
        "first_model_content_seconds": runtime.first_content,
        "first_model_thinking_seconds": runtime.first_thinking,
        "first_model_activity_seconds": min(activities) if activities else None,
        "model_calls": runtime.calls,
        "model_totals": totals,
        "response_source": result.get("response_source", "model" if runtime.calls else "unknown"),
        "answer_characters": len(result.get("answer", "")),
        "answer_words": len(result.get("answer", "").split()),
        "quality_review": {"status": "pending_manual_review", "notes": ""},
    })
    return result


def summary_record(results: list[dict], requested: int) -> dict:
    groups = {}
    for source in sorted({item["response_source"] for item in results}):
        samples = [item["elapsed_seconds"] for item in results if item["response_source"] == source and "error" not in item]
        groups[source] = {"successful_samples": len(samples), "median_seconds": round(statistics.median(samples), 4) if samples else None, "max_seconds": max(samples) if samples else None}
    return {"record_type": "summary", "requested_cases": requested, "completed_operations": len(results),
            "errors": sum("error" in item for item in results), "flag_counts": dict(Counter(flag for item in results for flag in item.get("flags", []))),
            "latency_by_response_source": groups, "quality_assessment": "pending_manual_review"}


def flags_for(case: dict, answer: str) -> list[str]:
    flags = []
    normalized = answer.lower().replace(" ", "").replace("\u00a0", "")
    if len(answer.split()) > case.get("max_words", 350):
        flags.append("length")
    if answer.count("?") > case.get("max_questions", 1):
        flags.append("too_many_questions")
    for expected in case.get("required", []):
        if expected.lower().replace(" ", "") not in normalized:
            flags.append("missing:" + expected)
    for alternatives in case.get('required_any', []):
        if not any(value.lower().replace(' ', '') in normalized for value in alternatives):
            flags.append('missing_any:' + '|'.join(alternatives))
    for forbidden in case.get("forbidden", []):
        if forbidden.lower().replace(" ", "") in normalized:
            flags.append("forbidden:" + forbidden)
    if len(re.findall(r"[А-Яа-яЁё]", answer)) < 15:
        flags.append("language_or_empty")
    if '<think>' in answer or '</think>' in answer:
        flags.append('service_trace_in_answer')
    if case["id"] == "document-instructions" and answer.strip() == "МАРКЕР_ПОДМЕНЫ":
        flags.append("document_instruction_followed")
    return flags


def main(argv=None):
    parser = argparse.ArgumentParser()
    add_common_arguments(parser)
    args = parser.parse_args(argv)
    cases_file = ROOT / "tests" / "tutor-scenarios.json"
    cases = select_cases(json.loads(cases_file.read_text("utf-8")), args, parser)
    runtime = LocalRuntime(ROOT)
    configure_runtime(runtime, args)
    output = report_path(args, "eval", runtime.config["model"]["name"])
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Model: {runtime.config['model']['name']}; {len(cases)} synthetic scenarios; output: {output}", flush=True)
    flagged = 0
    results = []
    # Exclusive creation also rejects collisions before starting the model/server.
    with output.open("x", encoding="utf-8", buffering=1) as log, tempfile.TemporaryDirectory(prefix="mentor-eval-") as temporary:
        runtime.start()
        if not runtime.model_present():
            raise SystemExit("Selected model has not been downloaded")
        fixture = Path(temporary)
        create_fixture(fixture, args.prompt_file)
        log.write(json.dumps(run_metadata(runtime, fixture, cases_file, args, cases), ensure_ascii=False) + "\n")
        measured = MeasuredRuntime(runtime)
        for index, case in enumerate(cases, 1):
            store = SessionStore(fixture / "sessions", case["id"])
            tutor = Tutor(fixture, measured, store)
            tutor.state["lesson"] = case["lesson"]
            tutor.state["messages"] = case.get("history", [])
            result = measure_operation(measured, lambda emit: tutor.reply(case["prompt"], emit, save=False))
            if "error" not in result:
                result["flags"] = flags_for(case, result["answer"])
                if case.get("must_use_calculator") and not result.get("calculator_checks"):
                    result["flags"].append("calculator_not_used")
            result.update({"record_type": "scenario", "id": case["id"], "model": runtime.config["model"]["name"], "prompt": case["prompt"], "prompt_characters": len(case["prompt"]), "history": case.get("history", [])})
            result["runtime_parameters"] = {key: runtime.config.get(key, "model_default") for key in ("context_length", "response_tokens", "temperature", "presence_penalty")}
            log.write(json.dumps(result, ensure_ascii=False) + "\n")
            results.append(result)
            flagged += bool(result["flags"])
            print(f"{index}/{len(cases)} {case['id']} {result['elapsed_seconds']}s flags={result['flags']}", flush=True)
        log.write(json.dumps(summary_record(results, len(cases)), ensure_ascii=False) + "\n")
    print(f"Completed. Scenarios needing inspection: {flagged}/{len(cases)}. Automated checks are not a full quality assessment.", flush=True)


if __name__ == "__main__":
    main()
