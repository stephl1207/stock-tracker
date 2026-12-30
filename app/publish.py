"""Build a read-only copy of the app for static hosting such as GitHub Pages."""
import argparse
import json
import logging
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .main import STATIC
from .service import Service

CSP = ("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'self'; "
       "style-src 'self' 'unsafe-inline'\">")


def build(service: Service, out: Path, action: str = "none", repo_url: str | None = None) -> None:
    """Update prices and the paper portfolios, then write the site. Raises if prices cannot be loaded."""
    if action == "reset":
        service.reset_paper()
    elif action == "resume":
        service.resume_paper()
    service._load()
    service.last_attempt = time.time()  # stops snapshot() from starting a background refresh
    service._write("settings.json", service.settings.model_dump())

    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(STATIC, out / "static")
    html = (out / "static" / "index.html").read_text()
    (out / "static" / "index.html").unlink()
    html = html.replace("<html", "<html data-static", 1).replace('<meta charset="utf-8">', f'<meta charset="utf-8">\n{CSP}', 1)
    (out / "index.html").write_text(html)

    stocks = out / "data" / "stock"
    stocks.mkdir(parents=True)
    state = service.snapshot()
    state["repo_url"] = repo_url
    (out / "data" / "state.json").write_text(json.dumps(state))

    def write_stock(ticker):
        (stocks / f"{ticker}.json").write_text(json.dumps(service.stock(ticker)))

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(write_stock, [s["ticker"] for s in state["signals"]]))


def main():
    parser = argparse.ArgumentParser(prog="python -m app.publish", description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("site"))
    parser.add_argument("--state", type=Path, default=Path("state"), help="where settings, news scores and paper portfolios are kept")
    parser.add_argument("--action", choices=["none", "reset", "resume"], default="none")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    repo = os.environ.get("GITHUB_REPOSITORY")
    service = Service(args.state, demo=args.demo)
    build(service, args.out, args.action, f"https://github.com/{repo}" if repo else None)
    _, prices, _, errors = service.loaded
    print(f"Built {args.out}: {len(prices)} funds loaded, {len(errors)} failed")
    for ticker, error in errors.items():
        print(f"  {ticker}: {error}")
    print("Sources:", ", ".join(sorted(p["source"].iloc[-1] for p in prices.values())))


if __name__ == "__main__":
    main()
