import argparse
import json
import sys
from pathlib import Path

from .core import Policy
from .demo import export, run_demo
from .record import record
from .sensors import IIO
from .server import make_server
from .storage import Store


def main():
    parser = argparse.ArgumentParser(description="Knockline motion-event recorder")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="Record a synthetic scenario into a new session")
    demo.add_argument("--scenario", choices=("tap", "motor", "gap", "quiet"), default="tap")
    demo.add_argument("--database", default=".data/knockline.sqlite")
    generate = sub.add_parser("export-demo")
    generate.add_argument("--output", default="web/demo.json")
    capture = sub.add_parser("record", help="Read an already configured Linux IIO accelerometer")
    capture.add_argument("--device", required=True, help="Explicit iio:device directory; no device autodetection")
    capture.add_argument("--database", default=".data/knockline.sqlite")
    capture.add_argument("--seconds", type=float, default=30)
    capture.add_argument("--rate", type=int, default=50)
    capture.add_argument("--threshold", type=float, default=0.18)
    output = sub.add_parser("export", help="Verify and export one recorded session")
    output.add_argument("session")
    output.add_argument("--database", default=".data/knockline.sqlite")
    output.add_argument("--output", required=True)
    serve = sub.add_parser("serve", help="Local inspector; optionally open a verified database recording")
    serve.add_argument("--port", type=int, default=4220)
    serve.add_argument("--session")
    serve.add_argument("--database", default=".data/knockline.sqlite")
    args = parser.parse_args()
    if args.command == "export-demo":
        print(json.dumps(export(args.output)))
        return
    if args.command == "serve":
        snapshot = None
        if args.session:
            store = Store(args.database)
            try:
                snapshot = store.export(args.session)
            finally:
                store.close()
        server = make_server(args.port, snapshot)
        print(f"Knockline inspector: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return
    store = Store(args.database)
    try:
        if args.command == "demo":
            # Every invocation receives an independent identity, including repeated scenarios.
            result = run_demo(args.scenario, store, deterministic=False)
            print(json.dumps({"session": result["id"], "events": len(result["events"]), "source": "synthetic"}))
        elif args.command == "record":
            from .core import number
            number(args.seconds, 0.1, 600, "duration")
            policy = Policy(rate_hz=args.rate, threshold_g=args.threshold, pre_samples=args.rate,
                            post_samples=2 * args.rate, warmup_samples=args.rate, cooldown_samples=args.rate)
            sid = record(IIO(args.device), store, policy, args.seconds)
            result = store.export(sid)
            stats = {key: value for key, value in result["session"]["stats"].items() if key != "overview"}
            print(json.dumps({"session": sid, "events": len(result["session"]["events"]), "stats": stats}))
        elif args.command == "export":
            data = store.export(args.session)
            path = Path(args.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
            print(json.dumps({"session": args.session, "output": str(path)}))
    finally:
        store.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print(f"Knockline: {exc}", file=sys.stderr)
        sys.exit(1)
