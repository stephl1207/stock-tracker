import argparse
import logging
from pathlib import Path

import uvicorn

from .main import create_app
from .service import Service

parser = argparse.ArgumentParser(prog="python -m app", description="Stock Signals")
parser.add_argument("--demo", action="store_true", help="use made-up prices, no internet needed")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()

logging.basicConfig(level=logging.WARNING)
service = Service(Path(__file__).parent.parent / "data", demo=args.demo)
service.refresh()
print(f"Stock Signals{' (DEMO)' if args.demo else ''}: http://localhost:{args.port}  (Ctrl+C to stop)")
uvicorn.run(create_app(service), host="127.0.0.1", port=args.port, log_level="warning")
