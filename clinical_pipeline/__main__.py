"""Command line: python -m clinical_pipeline run|serve|bad-inputs"""
import argparse
import sys
from pathlib import Path

from .badinputs import run_bad_inputs
from .ingest import PipelineError
from .pipeline import DATABASE, REJECTS, REPORT, run_pipeline
from .query import RESEARCH_QUESTION, QueryEngine


def _run(args) -> int:
    print(f"Reading {args.data} ...")
    report = run_pipeline(args.data, args.out, args.key_file)
    print(f"\n{'File':<14}{'Read':>11}{'Kept':>11}{'Left out':>11}")
    for f in report["files"]:
        print(f"{f['file']:<14}{f['read']:>11,}{f['kept']:>11,}{f['left_out']:>11,}")
    print(f"\n{'File':<14}{'Rule':<26}{'Action':<10}{'Rows':>10}")
    for r in report["rules"]:
        print(f"{r['file']:<14}{r['rule']:<26}{r['action']:<10}{r['rows']:>10,}")
    print(f"\nPrivacy check passed. Finished in {report['seconds']} s.")
    print(f"Wrote {DATABASE}, {REJECTS} and {REPORT} to {args.out}")
    engine = QueryEngine(Path(args.out) / DATABASE)
    answer = engine.count(RESEARCH_QUESTION)
    engine.close()
    print("\nResearch question: adults at first metformin, with type 2 diabetes,")
    print("and an HbA1c above 5.7% on a later day")
    print(f"Answer: {answer.message}")
    return 0


def _bad_inputs(args) -> int:
    results = run_bad_inputs()
    for r in results:
        print(f"\n[{'PASS' if r['passed'] else 'FAIL'}] {r['name']}")
        print(f"  Given:    {r['given']}\n  Expected: {r['expected']}\n  Observed: {r['observed']}")
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed} of {len(results)} bad inputs handled as expected")
    return 0 if passed == len(results) else 1


def _serve(args) -> int:
    import uvicorn

    from .api import create_app

    app = create_app(args.out)
    print(f"Open http://127.0.0.1:{args.port}")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")  # this computer only
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="clinical_pipeline", description=__doc__)
    commands = parser.add_subparsers(required=True)

    run = commands.add_parser("run", help="clean a data folder and answer the research question")
    run.add_argument("--data", required=True, type=Path, help="folder holding the four CSV files")
    run.add_argument("--out", default=Path("output"), type=Path, help="where to write results (default: output)")
    run.add_argument("--key-file", type=Path, help="secret key for made-up IDs (default: .secrets/pseudonym.key)")
    run.set_defaults(action=_run)

    serve = commands.add_parser("serve", help="open the web page and query API")
    serve.add_argument("--out", default=Path("output"), type=Path, help="folder written by run")
    serve.add_argument("--port", default=8000, type=int)
    serve.set_defaults(action=_serve)

    bad = commands.add_parser("bad-inputs", help="run the bad-input tests and show each response")
    bad.set_defaults(action=_bad_inputs)

    args = parser.parse_args()
    try:
        return args.action(args)
    except (PipelineError, FileNotFoundError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
