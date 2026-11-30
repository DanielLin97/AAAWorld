"""Record a human playthrough of a local game for replay scoring."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from threading import Thread
from urllib.parse import quote


def main():
    from playwright.sync_api import sync_playwright

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True, help="New WebM recording")
    args = p.parse_args()
    game = args.game if args.game.is_file() else args.game / "index.html"
    game = game.resolve(strict=True)
    if args.output.exists():
        p.error("Use a new output file for each replay")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    handler = partial(SimpleHTTPRequestHandler, directory=str(game.parent))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=False, executable_path=os.getenv("AAAWORLD_CHROMIUM"))
        context = browser.new_context(viewport={"width": 1280, "height": 720},
                                      record_video_dir=str(args.output.parent),
                                      record_video_size={"width": 1280, "height": 720})
        page = context.new_page()
        recording = page.video
        try:
            page.goto(f"http://127.0.0.1:{server.server_port}/{quote(game.name)}")
            input("Play in the browser, then press Return here to save the replay. ")
            context.close()
            recording.save_as(args.output)
            recording.delete()
        finally:
            browser.close()
            server.shutdown()
    print(args.output)


if __name__ == "__main__":
    main()
