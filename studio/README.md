# Generation desk

[Open the hosted desk](https://bench.cardinal-agi.com/aaaworld/studio/). Sign in to the benchmark in the same browser, pick a task, mode and model, and enter your provider key. The hosted worker uses OpenRouter. Choose a model available to the hosted provider in its region, with image input for Fixed and Sub-RSI. Self-Corr also bills the hosted independent Auto reviewer (`qwen/qwen4-max`) to that key.

Each run has an owner and a server-created artifact directory. The owner can open the playable preview, resume an interrupted run or add round feedback. The final application takes default reviewer usernames, additional accounts needed, and the total annotation count. The operator receives the exact finished artifact, run manifest and allocation request. Staff review the request before assigning work.

## API

All routes below are relative to `/aaaworld/studio/api/`. Authenticated requests use the existing benchmark session cookie. The API accepts JSON and keys only for the duration of a generation call.

| Method | Route | Body or result |
| --- | --- | --- |
| GET | `tasks` | Public task list and available providers |
| POST | `runs` | `{"task":"game-0071","mode":"single","model":"MODEL","provider":"OpenRouter","key":"YOUR_KEY"}` |
| GET | `runs` | Signed-in user's history |
| GET | `runs/{id}` | State, round count and receipt |
| GET | `runs/{id}/preview` | Generated game as a JSON string in `html`; render in a sandboxed iframe |
| POST | `runs/{id}/resume` | `{"key":"YOUR_KEY","feedback":{"comment":"..."}}`. Supply feedback when requested. |
| POST | `runs/{id}/apply` | `{"accounts":["reviewer1"],"extra":2,"annotations":6}` |

Applying twice returns the original receipt. The application endpoint resolves the game from the server's completed run. Account names are preferences for the benchmark operator to verify at assignment.

## Deployment

Use a Linux host with Docker, Python 3.10+ and the benchmark session endpoint. From the repository root build the worker image.

```sh
docker build -f studio/Dockerfile -t aaaworld-studio-worker:release .
AAAWORLD_WORKER_IMAGE=aaaworld-studio-worker:release \
AAAWORLD_STUDIO_PROVIDERS=OpenRouter \
python3 -m studio.server --state /var/lib/aaaworld-studio \
  --session-url http://127.0.0.1:8787/api/auth/session
```

Install the repository under `/opt/aaaworld-studio` to use the supplied systemd unit. The dedicated service account needs access to the worker runtime. Include `nginx.conf` inside the benchmark HTTPS virtual host and proxy the original path. Each disposable worker mounts only its run directory. The service stores completed games and requests in its state directory.

To retrieve pending applications with their artifact paths, run on the host:

```sh
python3 -m studio.server --state /var/lib/aaaworld-studio --applications
```
