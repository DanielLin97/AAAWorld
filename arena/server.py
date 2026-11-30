"""Serve the blind arena, its immutable results, and the play/vote API."""
import argparse
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
MATCHES = {row['task']: row for row in json.loads((ROOT / 'matches.json').read_text())}
ASSETS = os.environ.get('ARENA_ASSETS', 'https://games.cardinal-agi.com/_content/aaaworld-blind-arena-v2').rstrip('/')
PLAYTIME = 30
ROUND_URL = re.compile(r'/api/rounds/([A-Za-z0-9_-]{24})/(start|vote)')
REPORT_URL = re.compile(r'/api/reports/([A-Za-z0-9_-]{24})')


class RequestError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def prepare_database(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS rounds (
            id TEXT PRIMARY KEY, task TEXT NOT NULL, flipped INTEGER NOT NULL, snapshot TEXT,
            started REAL, choice TEXT, report TEXT UNIQUE
        )''')
        columns = [r[1] for r in conn.execute('PRAGMA table_info(rounds)')]
        if 'snapshot' not in columns:
            conn.execute('ALTER TABLE rounds ADD COLUMN snapshot TEXT')
        for task, match in MATCHES.items():
            conn.execute('UPDATE rounds SET snapshot=? WHERE task=? AND snapshot IS NULL',
                         (json.dumps(match, ensure_ascii=False), task))
        conn.commit()


def response_data(row, reveal=False):
    match = json.loads(row['snapshot'])
    builds = match['builds']
    data = {key: match[key] for key in ('title', 'task', 'reference', 'prompt')}
    data['seconds'] = PLAYTIME
    data['sides'] = {}
    for side, game in zip(('A', 'B'), reversed(builds) if row['flipped'] else builds):
        url = ASSETS + '/' + game['slug']
        data['sides'][side] = {'poster': game.get('poster_url', url + '/cover.webp')}
        if reveal:
            data['sides'][side].update(model=game['model'], game=game['game'])
        else:
            data['sides'][side]['play'] = game.get('play_url', url + '/index.html')
            data['sides'][side]['touch_keys'] = game.get('touch_keys', 'play_url' not in game)
    if reveal:
        data.update(choice=row['choice'], report=row['report'])
    else:
        data['round'] = row['id']
    return data


class Arena(SimpleHTTPRequestHandler):
    def __init__(self, *args, database, **kwargs):
        self.database = database
        super().__init__(*args, directory=str(ROOT / 'static'), **kwargs)

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        # Nginx strips the public mount prefix. Local runs use / directly.
        return urlsplit(self.path).path

    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def do_GET(self):
        path = self.route()
        report = REPORT_URL.fullmatch(path)
        if report:
            with closing(self.connect()) as db:
                row = db.execute('SELECT * FROM rounds WHERE report=?', report.groups()).fetchone()
            if row is None:
                return self.send_json(404, {'error': 'This result could not be found.'})
            return self.send_json(200, response_data(row, reveal=True))
        if path.startswith('/api/'):
            return self.send_json(404, {'error': 'Unknown arena route.'})
        super().do_GET()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def do_POST(self):
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 <= size <= 4096:
                raise RequestError(413, 'The request is too large.')
            data = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(data, dict):
                raise ValueError()
            with closing(self.connect()) as db, db:
                payload = self.update_round(db, self.route(), data)
            self.send_json(200, payload)
        except RequestError as err:
            self.send_json(err.status, {'error': err.message})
        except (ValueError, UnicodeError):
            self.send_json(400, {'error': 'Expected a JSON object.'})

    def update_round(self, db, path, data):
        if path == '/api/rounds':
            tasks = [t for t in MATCHES if t != data.get('previous')] or list(MATCHES)
            uid = secrets.token_urlsafe(18)
            task = secrets.choice(tasks)
            db.execute('INSERT INTO rounds(id,task,flipped,snapshot) VALUES (?,?,?,?)',
                       (uid, task, secrets.randbelow(2), json.dumps(MATCHES[task], ensure_ascii=False)))
            row = db.execute('SELECT * FROM rounds WHERE id=?', (uid,)).fetchone()
            return response_data(row)
        route = ROUND_URL.fullmatch(path)
        if not route:
            raise RequestError(404, 'Unknown arena route.')
        uid, action = route.groups()
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM rounds WHERE id=?', (uid,)).fetchone()
        if row is None:
            raise RequestError(404, 'Please start a new round.')
        now = time.time()
        if action == 'start':
            if row['report']:
                raise RequestError(409, 'This round already has a result.')
            db.execute('UPDATE rounds SET started=COALESCE(started, ?) WHERE id=?', (now, uid))
            return {'seconds': max(0, PLAYTIME - (now - (row['started'] or now)))}
        choice = data.get('choice')
        if choice not in ('A', 'B', 'tie'):
            raise RequestError(400, 'Choose Build A, Build B, or a draw.')
        if row['started'] is None or now < row['started'] + PLAYTIME:
            raise RequestError(409, 'Finish the 30-second round before voting.')
        if not row['report']:
            db.execute('UPDATE rounds SET choice=?,report=? WHERE id=?',
                       (choice, secrets.token_urlsafe(18), uid))
        row = db.execute('SELECT * FROM rounds WHERE id=?', (uid,)).fetchone()
        return response_data(row, reveal=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8855)
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--database', default=os.environ.get('ARENA_DATABASE', 'arena.sqlite3'))
    args = parser.parse_args()
    prepare_database(args.database)
    handler = partial(Arena, database=args.database)
    with ThreadingHTTPServer((args.bind, args.port), handler) as server:
        print(f'Blind Play Arena listening on http://{args.bind}:{args.port}/', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
