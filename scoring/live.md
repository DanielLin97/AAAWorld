# Real-browser GRA review

A high-level reviewer can request more play or revisit evidence before scoring. A fixed player chooses the keyboard and mouse input for each half-second of play. Each evaluation opens a fresh local Chromium session and saves screenshots, input decisions, reviewer calls and the final judgment.

From the repository root, install the [local GRA dependencies](requirements-local.txt) and Chromium. A CUDA host with sufficient BF16 memory is recommended for interactive runs.

```sh
python3 -m pip install -r scoring/requirements-local.txt
python3 -m playwright install --with-deps chromium
python3 -m scoring.live qwen --game runs/first/index.html --task-id game-0071 \
  --seed 20261115 --output reviews/live-base.json
python3 -m scoring.live trained --game runs/first/index.html --task-id game-0071 \
  --seed 20261115 --output reviews/live-gra.json
```

Both commands use the same public Qwen3.5-35B-A3B base as the player. The trained condition disables its reviewer adapter while selecting inputs, then restores it for each review call. The default is an independently runnable public player condition. The original live DEV/TEST panel used a separate 9B player named `online-memory-short`, trained to checkpoint 6880. The 9B checkpoint is a project archive artifact. Reproducing that condition requires your own access to checkpoint 6880 and a vLLM Chat Completions endpoint serving it. Pass the same endpoint and model ID to both runs. `AAAWORLD_PLAYER_KEY` supplies its API key if required.

```sh
python3 -m scoring.live trained --game runs/first/index.html --task-id game-0071 \
  --player-url "$PLAYER_BASE_URL" --player-model "$SERVED_PLAYER_ID" \
  --output reviews/live-fixed-player.json
```

Use `--task-file FILE` for a build-specific visible game description, controls and checklist. For an open-set input, `--task-id` supplies the original task and reference title. The original panel used its per-build catalog description. `--base-model`, `--adapter`, `--device` and `AAAWORLD_CHROMIUM` can point to local installations. The game entry and its relative assets must be in the same local game directory.

## Episode protocol

- Chromium starts at 1280×720 with a seeded game random number generator and a virtual clock. The trace records any real-time fallback. Screenshots are JPEG images up to 640×480.
- The player sees up to two recent frames, current input state, game-reported events, task and the reviewer's current goal. It emits a 500 ms action block using at most 512 generated tokens. Invalid blocks consume one wait step. The first 20 blocks give the reviewer ten seconds of initial play.
- The reviewer can play another 0.5–30 seconds, reset, look at or compare two frames, crop one region, keep short memory or submit the score JSON. Resets preserve evidence and accumulated budgets. Total budgets are 90 game seconds, 180 player calls, eight reviewer calls, 4,096 reviewer image tokens, 32,768 reviewer prompt tokens and 384 generated reviewer tokens.
- Decoding is greedy. A valid judgment ends the episode. A reviewer that exhausts its budget produces an `invalid` result with a null prediction and a nonzero exit. Model transport and browser capture failures raise errors. The frozen panel used seed `20261115 + 10 × version_index` across reviewers.

The result uses the same format as replay scoring, including `status`, `backend`, `model`, `harness` and `prediction`. `trace_directory` locates the screenshots, player inputs and reviewer tool calls. Keep the player, task description, game version and seed fixed when comparing reviewers. Aggregate a single condition with [the scoring manifest command](README.md).

```sh
python3 -m unittest scoring.live_test
```
