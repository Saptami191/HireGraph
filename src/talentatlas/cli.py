import argparse
import json
import sys
from pathlib import Path

from langchain_google_genai import ChatGoogleGenerativeAI

from .config import Settings
from .service import ScoutService
from .tools import Adzuna


def make_model(settings: Settings):
    return ChatGoogleGenerativeAI(
        model=settings.model,
        google_api_key=settings.google_key,
        vertexai=False,
        timeout=25,
        max_retries=0,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build an evidence-backed talent market brief."
    )
    parser.add_argument("request", help="Hiring request in natural language")
    parser.add_argument("--output", type=Path, default=Path("reports"))
    parser.add_argument(
        "--approve-plan", action="store_true", help="Review each proposed search plan"
    )
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        service = ScoutService(make_model(settings), Adzuna(settings), settings)
        run_id = service.start(args.request, require_plan_approval=args.approve_plan)
    except ValueError as error:
        parser.error(str(error))
    while service.get_status(run_id) == "paused":
        payload = service.get_interrupts(run_id)[0]
        try:
            if payload["type"] == "search_plan":
                print(json.dumps(payload["plan"], indent=2))
                if payload["error"]:
                    print(payload["error"])
                answer = input(
                    "Approve, cancel, or enter a JSON object with plan edits: "
                ).strip()
                if answer not in {"approve", "cancel"}:
                    try:
                        answer = {"action": "edit", "changes": json.loads(answer)}
                    except json.JSONDecodeError:
                        answer = "invalid"
            else:
                for question in payload["questions"]:
                    print(question["question"])
                answer = input("Answer: ")
        except (EOFError, KeyboardInterrupt):
            service.cancel(run_id)
            print("\nRun cancelled.", file=sys.stderr)
            return 2
        service.resume(run_id, answer)
    brief = service.get_brief(run_id)
    if brief is None:
        print("Run cancelled or failed before completion.", file=sys.stderr)
        return 2
    try:
        try:
            paths = service.export(run_id, args.output)
        except FileExistsError:
            paths = service.export(run_id, args.output / run_id)
        for path in paths:
            print(path)
    except OSError as error:
        print(f"Could not save reports: {error.strerror or error}", file=sys.stderr)
        return 1
    return 2 if brief.search_plan is None else 0


if __name__ == "__main__":
    raise SystemExit(main())
