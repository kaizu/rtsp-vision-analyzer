from __future__ import annotations

import argparse
import contextlib
import logging
import signal
from pathlib import Path
from typing import Sequence
from uuid import UUID

from vision_analyzer.state_estimation_sila2.config import StateEstimationSilaServerConfig
from vision_analyzer.state_estimation_sila2.server import Server


logger = logging.getLogger(__name__)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--camera-data-path",
        type=Path,
        default=None,
        help="Path to the single camera_data directory to serve",
    )
    parser.add_argument("--host", default=None, help="Bind address")
    parser.add_argument("--port", type=int, default=None, help="Bind port")
    parser.add_argument("--server-name", default=None, help="Override server name")
    parser.add_argument(
        "--server-description",
        default=None,
        help="Override server description",
    )
    parser.add_argument(
        "--server-uuid",
        default=None,
        help="Optional fixed server UUID",
    )
    parser.add_argument(
        "--server-vendor-url",
        default=None,
        help="Server vendor URL",
    )
    parser.add_argument(
        "--enable-discovery",
        action="store_true",
        help="Enable SiLA discovery",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only log errors",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable info logging",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging",
    )
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> StateEstimationSilaServerConfig:
    env_config = None
    if args.camera_data_path is None:
        env_config = StateEstimationSilaServerConfig.from_env()
    else:
        with contextlib.suppress(ValueError):
            env_config = StateEstimationSilaServerConfig.from_env()

    if env_config is None:
        return StateEstimationSilaServerConfig(
            camera_data_path=args.camera_data_path,
            host=args.host or "0.0.0.0",
            port=args.port or 50051,
            server_name=args.server_name,
            server_description=args.server_description,
            server_uuid=UUID(args.server_uuid) if args.server_uuid else None,
            server_vendor_url=args.server_vendor_url or "https://example.invalid/vision-analyzer",
            enable_discovery=args.enable_discovery,
        )

    config = env_config
    return StateEstimationSilaServerConfig(
        camera_data_path=args.camera_data_path or config.camera_data_path,
        host=args.host or config.host,
        port=args.port or config.port,
        server_name=args.server_name or config.server_name,
        server_description=args.server_description or config.server_description,
        server_uuid=UUID(args.server_uuid) if args.server_uuid else config.server_uuid,
        server_vendor_url=args.server_vendor_url or config.server_vendor_url,
        enable_discovery=args.enable_discovery or config.enable_discovery,
    )


def initialize_logging(*, quiet: bool = False, verbose: bool = False, debug: bool = False) -> None:
    if sum((quiet, verbose, debug)) > 1:
        raise ValueError("--quiet, --verbose and --debug are mutually exclusive")

    level = logging.WARNING
    if verbose:
        level = logging.INFO
    if debug:
        level = logging.DEBUG
    if quiet:
        level = logging.ERROR

    logging.basicConfig(level=level, format="%(asctime)s:%(levelname)s:%(name)s:%(message)s")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    initialize_logging(quiet=args.quiet, verbose=args.verbose, debug=args.debug)
    config = build_config(args)

    server = Server(config)
    server.start_insecure(config.host, config.port, enable_discovery=config.enable_discovery)
    logger.info("Server startup complete")
    signal.signal(signal.SIGTERM, lambda *unused: server.grpc_server.stop())

    try:
        with contextlib.suppress(KeyboardInterrupt):
            server.grpc_server.wait_for_termination()
    finally:
        server.stop()
        logger.info("Server shutdown complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
