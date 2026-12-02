# Blind Play Arena

[Play on AAAWorld](https://bench.cardinal-agi.com/aaaworld/arena/). Load both games, start the shared 30-second timer, then click inside either pane to take control. On touch devices, tap a pane or its control button, then use the on-screen keys and the game’s own controls. Vote A, B, or draw to reveal both models. A result has a public permalink and a PNG match card. Browsers with file sharing open their share sheet. Other browsers download the card.

To try a named model, open the [Wiki Model Arena](https://www.cardinal-agi.com/benchmark/aaaworld-wiki#arena). Choose **View details** where the game row meets the model column, then **Play now**. Guests can play immediately. To submit a rating, sign in, enable recording and play for at least one minute.

## Run locally

Requires Python 3.9+ and internet access for the published games.

```sh
python3 arena/server.py --database /tmp/aaaworld-arena.sqlite3
```

Open `http://127.0.0.1:8855/`. The server writes anonymous rounds and votes to SQLite. To deploy under a subpath, proxy that prefix to the service with the prefix stripped and retain the database between releases.

## Matchups

`matches.json` pairs Wave 3 Hard-set games using their original task ID, first-round prompt, and OpenCode harness. Four pairs cover arcade racing, cooperative cooking, city survival, and mountain sports. The server selects a task, randomizes the sides and serves neutral asset URLs. Its vote endpoint accepts one choice after 30 seconds. Reports describe one person's vote. The separate Frostdome free-play link opens the original single-file game.

Each game runs in its own sandboxed, cross-origin iframe. The game CDN carries the original runtime files under neutral names, with the annotation site's recording bridge removed. `catalog_id` identifies the original benchmark entry. Only server-side code reads model labels from the manifest. Both single-file HTML games and multi-file browser games use an HTML entry point.


To add a matchup, pair two builds from the same prompt in the manifest. A build can specify an absolute `play_url` pointing directly to a single HTML file and a `poster_url`. Use a dedicated game origin and model-neutral URLs. To enable the optional mobile keyboard, include `game-input.js` in the game and set `touch_keys` to true. Set `ARENA_ASSETS` to override the default CDN for directory-based builds.

The optional `deploy/` files mount the service at `/aaaworld/arena/` with Nginx and systemd. The unit reads the app from `/opt/aaaworld-arena/current/` and keeps votes in its own state directory.
