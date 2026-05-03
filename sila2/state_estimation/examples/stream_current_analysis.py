from __future__ import annotations

import argparse
import json
from typing import Sequence

from vision_analyzer.state_estimation_sila2 import Client


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Connect to the State Estimation SiLA2 server and print CurrentAnalysis updates.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Server host")
    parser.add_argument("--port", type=int, default=50051, help="Server port")
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Print raw JSON strings instead of pretty-printing them",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Fetch the current value once and exit",
    )
    return parser.parse_args(argv)


def render(payload: str, *, raw: bool) -> str:
    if raw:
        return payload
    try:
        return json.dumps(
            json.loads(payload), indent=2, ensure_ascii=False, sort_keys=True
        )
    except json.JSONDecodeError:
        return payload


def print_properties(client: Client) -> None:
    feature = client.StateEstimationProvider
    print(f"AnalysisRateHz: {feature.AnalysisRateHz.get()}")
    print(f"RtspUrl: {feature.RtspUrl.get()}")
    print(f"CameraDescription: {feature.CameraDescription.get()}")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    client = Client(args.host, args.port, insecure=True)
    print_properties(client)

    if args.once:
        payload = client.StateEstimationProvider.CurrentAnalysis.get()
        print(render(payload, raw=args.raw))
        return 0

    subscription = client.StateEstimationProvider.CurrentAnalysis.subscribe()
    try:
        for payload in subscription:
            print(render(payload, raw=args.raw), flush=True)
    except KeyboardInterrupt:
        return 0
    finally:
        subscription.cancel()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
