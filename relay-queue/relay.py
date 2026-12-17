"""Run a producer or a worker. Jobs are data, never shell commands."""
import argparse
import json
import time
from collections import Counter
from queue_db import Conflict, Queue


def execute(payload):
    text = payload["text"]
    if payload["task"] == "words":
        return Counter(text.casefold().split()).most_common(10)
    if payload["task"] == "stats":
        return {"lines": len(text.splitlines()), "characters": len(text),
                "words": len(text.split())}
    raise ValueError("unsupported task")


def process(queue):
    job = queue.claim()
    if not job:
        return False
    key, token, payload = job
    try:
        result = execute(payload)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        queue.finish(key, token, error=str(exc))
    else:
        queue.finish(key, token, result)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="relay.db")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("submit")
    add.add_argument("key")
    add.add_argument("task", choices=["stats", "words"])
    add.add_argument("text")
    add.add_argument("--priority", type=int, default=0)
    add.add_argument("--tries", type=int, default=3)
    commands.add_parser("show").add_argument("key")
    commands.add_parser("worker").add_argument("--once", action="store_true")
    args = parser.parse_args()
    queue = Queue(args.db)
    try:
        if args.command == "submit":
            created = queue.submit(args.key, {"task": args.task, "text": args.text},
                                   args.priority, args.tries)
            print("created" if created else "duplicate")
        elif args.command == "show":
            print(json.dumps(queue.inspect(args.key), indent=2, ensure_ascii=False))
        else:
            while True:
                try:
                    busy = process(queue)
                except Conflict:
                    print("lease lost; ignoring stale result")
                    busy = False
                if args.once:
                    return
                if not busy:
                    time.sleep(.5)
    except (Conflict, KeyError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
