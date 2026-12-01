# GameGen automatic leaderboards

GameGen ranks **game generators** independently under three reviewers. Each reviewer scores the same scripted playthrough of each build. The [published reference](reference/gamegen-gra-v1/) contains 1,053 builds and 3,159 valid judgments. The OpenCode first-round ladder has 573 builds from 11 generators across 135 open tasks (30 Easy, 40 Medium, 50 Hard and 15 Challenge). Generator coverage varies by task. The other 480 builds are grouped by generation harness, round and revision strategy.

## Prepare a build manifest

Run the commands from the repository root. Create one JSONL row per build. Use the exact task ID and tier from the [open-set catalog](../prompts/open-set.json), a unique build ID, and the generator and harness that produced it. Set `primary` to `true` for OpenCode first-round builds. Each track accepts one build per generator and task. For the full community evaluation, run your generator on all 135 prompts.

This example assumes your generated game and its assets are in `runs/my-generator/builds/game-0034/`.

```sh
mkdir -p runs/my-generator
cat > runs/my-generator/manifest.jsonl <<'JSONL'
{"instance_id":"my-generator-r1-game-0034","task_id":"game-0034","tier":"Easy","generator":"My Generator","round":1,"harness":"OpenCode","strategy":"Single-shot","primary":true,"local_entry":"builds/game-0034/index.html","replay":"replays/my-generator-r1-game-0034/replay.json"}
JSONL
```

Paths are relative to the manifest. Use a separate replay directory for each build. A hosted build can provide `play_url` in place of `local_entry`.

## Capture once and score with three reviewers

The local reviewers require Linux, CUDA and sufficient memory for BF16 Qwen3.5-35B-A3B. Gemini requires an OpenRouter API key in `OPENROUTER_API_KEY` or `GRA_API_KEY`. The following commands run the local reviewers sequentially on GPU 0.

```sh
python3 -m pip install -r scoring/requirements-local.txt
python3 -m playwright install chromium

RUN=runs/my-generator
python3 -m scoring.ladder_capture --manifest "$RUN/manifest.jsonl" --workers 2
python3 -m scoring.ladder_worker --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" --judge gemini
CUDA_VISIBLE_DEVICES=0 python3 -m scoring.ladder_worker --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" --judge qwen --device cuda:0
CUDA_VISIBLE_DEVICES=0 python3 -m scoring.ladder_worker --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" --judge trained --device cuda:0
python3 -m scoring.ladder_report --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" --report "$RUN/report"
```

Reference captures ran on Linux with Playwright 1.64.1 and Chromium 153.0.8010.12. To reproduce that environment, supply the matching Chromium executable with `--chromium /path/to/chrome` or `AAAWORLD_CHROMIUM`.

The capture protocol `gamegen-scripted-30s-v1` uses a 960 × 540 Chromium viewport, software WebGL and a fixed series of keyboard and mouse inputs. It saves 16 chronological frames at two-second target intervals, caps the long edge at 640 pixels, and records actual timestamps, browser version and actions. The reviewers receive the original first-round prompt and reference title for every version. A 30-second script can miss game-specific controls, later levels and mechanics. Read the scores as judgments of the visible playthrough.

| Worker | Model | Review protocol |
| --- | --- | --- |
| `gemini` | Gemini 4 Neon (`google/gemini-4-neon`) | H0 reads all 16 frames in one OpenRouter chat call, with high reasoning, provider-default temperature and a 16,384-token completion limit. |
| `qwen` | Qwen3.5-35B-A3B | H2 starts with four frames and can inspect, crop, compare and retain evidence. Decoding is greedy. |
| `trained` | AAAWorld GRA, Qwen3.5-35B-A3B with the step-13000 SFT adapter | Same H2 policy and budget as raw Qwen. [Adapter and model card](https://huggingface.co/Lance1573/AAAWorld-GRA-35B-A3B) |

Both H2 workers share an initial budget of eight calls, 4,096 image tokens, 32,768 prompt tokens and 384 generated tokens. An unscored episode with at least one model call receives one extra greedy readout of up to 384 tokens using previously seen evidence. The ladder uses each reviewer's `overall` score (0–100).

Each local worker loads its model once. To distribute one judge over multiple GPUs, run one worker per GPU with distinct zero-based shards such as `--shard 0/2` and `--shard 1/2`. Give every worker the same manifest order, replays and result root. `--wait-for-replays 3600` processes ready builds while capture continues and waits up to one idle hour for the rest. Restart with the same arguments to resume. Local weight directories can be supplied with `--base-model` and `--adapter`; use the reference weights for a comparable run.

## Read the rankings

The three `leaderboard_<judge>.csv` files use the builds with valid outputs from all three reviewers. Within a track and reviewer, each pair of generators is compared on its shared tasks. A win earns one point and a tie earns half a point. Each observed pair's mean win credit receives equal weight in a Bradley–Terry fit. A zero-mean Gaussian prior on log strength (SD 2.5) keeps estimates finite for undefeated models. Elo is 1,500 plus centered log strength times 400 / ln(10).

`coverage.csv` lists valid, invalid and pending judgments by generator. `pair_means.csv` gives opponent overlap and win credits. When the comparison graph is disconnected, only `component_rank` is defined within each connected group. An isolated generator has no Elo. `summary.json` records the scope, counts and completion status. Re-run the report command during scoring to view progress.

## Compare a new generator with the reference

Use a completed `task_scores.csv` for protocol `gamegen-gra-v1`. This CSV contains per-build identifiers, track metadata, scores and validity. Share it as a reference once `summary.json` shows zero pending judgments and status `final` or `finished_with_invalid`. In the latter case, each invalid judgment stays in the coverage denominator; the corresponding build is omitted from all three fits. The original games, recordings and individual reviewer traces can stay with their owners.

Capture and score the new generator's builds with the commands above. The repository includes the [final per-build scores](reference/gamegen-gra-v1/task_scores.csv). Refit the three ladders with those scores and the new builds.

```sh
RUN=runs/my-generator
python3 -m scoring.ladder_report --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" \
  --reference scoring/reference/gamegen-gra-v1/task_scores.csv --report "$RUN/comparison"
```

Open `comparison/leaderboard_gemini.csv`, `comparison/leaderboard_qwen.csv` and `comparison/leaderboard_trained.csv` inside the run directory. Adding a generator changes the set of opponents and can shift existing Elo values. Compare generators within the same refitted table and inspect their shared task counts.

## Reproduce the Average leaderboard

Average uses the human Overall Elo and the three OpenCode first-round GRA Elo ratings. Each contributes 25%. The mean is computed on the published numerical ratings before they are rounded for display. Generators must have a ranked primary Elo on all four ladders. Exact ties share a rank.

From the repository root, reproduce the published CSV with Python’s standard library.

```sh
REF=scoring/reference/gamegen-gra-v1
python3 -m scoring.ladder_average --report "$REF" --human "$REF/human_elo.csv" \
  --output runs/leaderboard_average.csv
```

To include a new generator, use the same command with `--report "$RUN/comparison"` and a human Overall Elo CSV for the expanded field. That file requires `generator` and `human_elo` columns. Use the same generator names across all four ladders. The command identifies generators missing any of the four ratings.
