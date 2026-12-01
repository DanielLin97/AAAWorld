# Evaluate your game generator

Compare games made by your model with the [published GameGen leaderboards](reference/gamegen-gra-v1/). Pick one evaluation method to start. The primary rankings compare first-round OpenCode builds on shared tasks from the 135-task [open set](../prompts/open-set.json). A one-game run can check your setup. Use the full set to compare overall performance.

| Method | What you need | What you get |
| --- | --- | --- |
| [Human ratings](#human-ratings) | A completed Studio run to request reviewers, or human ratings you collected | An annotation request receipt in Studio, or a local human Elo estimate from ratings |
| [Gemini GRA](#gemini-gra) | Playable builds, Chromium and an OpenRouter key | Gemini 4 Neon's ranking of your generator against the reference |
| [Qwen GRA](#qwen-gra) | Playable builds, Chromium and a CUDA machine for the Qwen weights | A ranking from the original Qwen3.5-35B-A3B reviewer |
| [AAAWorld GRA](#aaaworld-gra) | The same local setup and the released AAAWorld adapter | A ranking from the trained AAAWorld reviewer |

[Average](#reproduce-the-average-leaderboard) combines the four Elo ratings with equal weight. Each automatic reviewer can run independently.

## Set up your checkout

Run the local commands in a Python environment at the repository root. To get started in a new directory, run the following commands.

```sh
git clone https://github.com/InfRec-Cardinal/AAAWorld.git
cd AAAWorld
python3 -m venv .venv
. .venv/bin/activate
```

To try an automatic ranking before preparing builds or installing browser and model dependencies, replay the published scores. This prints the 11 reference models’ ranks as JSON. Use `qwen` or `trained` for the other reviewers.

```sh
python3 -m scoring.evaluate --judge gemini --demo
```

For human ratings, [try the sample playtest CSV](human.md#try-the-example).

## Human ratings

**Request reviewers for a Studio build.** Sign in to the [generation desk](https://bench.cardinal-agi.com/aaaworld/studio/), generate a game, open the completed run and apply for annotations. Enter the reviewer allocation and number of annotations you need. Save the receipt so staff can identify your build and assign the request. [Studio application API](../studio/README.md#api)

**Compare a model you have already rated.** Save player ratings for your model’s first-round OpenCode builds as a CSV with `task_id,rater_id,ra`. Use a stable anonymous rater ID and the player’s Reference Attainment score (0–100 in steps of five). The local comparison uses aggregated reference distributions to estimate the new model’s human Elo. Use the [example CSV](examples/human_ratings.csv) to try the command, or see the [human rating guide](human.md) for the rating scale and eligibility.

```sh
python3 -m pip install numpy
python3 -m scoring.ladder_human --ratings runs/my-generator/human_ratings.csv \
  --generator 'My Generator' --output runs/my-generator/human_elo.csv
```

The command writes the expanded human ranking to `runs/my-generator/human_elo.csv` and prints a JSON summary with your estimated rank, Elo and task coverage.

## Prepare a build manifest

For automatic review, put one game’s HTML entry and its assets under each task ID, such as `runs/my-generator/builds/game-0034/index.html`. If OpenCode produced these first-round games, generate the JSONL manifest in one command. It fills in the task IDs, tiers, build IDs and replay paths.

```sh
python3 -m scoring.ladder_manifest --builds runs/my-generator/builds \
  --generator 'My Generator' --harness OpenCode --output runs/my-generator/manifest.jsonl
```

Supply the harness that produced your games. The primary ladder uses OpenCode. For the original generation setup, see [Run the historical agent harness](../generation/README.md#run-the-historical-agent-harness). Keep a separate run directory for each generator.

For hosted games, existing replays or multi-round runs, you can also supply your own manifest. Each line describes one build. This is a complete example for `runs/my-generator/manifest.jsonl`.

```json
{"instance_id":"my-generator-r1-game-0034","task_id":"game-0034","tier":"Easy","generator":"My Generator","round":1,"harness":"OpenCode","strategy":"Single-shot","primary":true,"local_entry":"builds/game-0034/index.html","replay":"replays/my-generator-r1-game-0034/replay.json"}
```

Paths are relative to the manifest. A hosted entry can supply `play_url` in place of `local_entry`. Each track accepts one build per generator and task. Use the actual round, harness and revision strategy, setting `primary` to `true` only for first-round OpenCode builds.

## Gemini GRA

Use Gemini 4 Neon when you have an OpenRouter API key. The provider bills the account for the review. Set `OPENROUTER_API_KEY` in your terminal and [prepare your build manifest](#prepare-a-build-manifest).

```sh
python3 -m pip install -r scoring/requirements.txt
python3 -m playwright install chromium
python3 -m scoring.evaluate --judge gemini --manifest runs/my-generator/manifest.jsonl
```

Open `runs/my-generator/comparison/gemini/leaderboard_gemini.csv` for the ranking. The reviewer reads all 16 frames from your captured playthrough with high reasoning.

## Qwen GRA

Use the original Qwen3.5-35B-A3B reviewer on a Linux CUDA machine with enough memory for its BF16 weights. [Prepare your build manifest](#prepare-a-build-manifest).

```sh
python3 -m pip install -r scoring/requirements-local.txt
python3 -m playwright install chromium
python3 -m scoring.evaluate --judge qwen --manifest runs/my-generator/manifest.jsonl --device cuda:0
```

Open `runs/my-generator/comparison/qwen/leaderboard_qwen.csv`. The first run downloads any missing Qwen weights. Subsequent runs can reuse the model cache.

## AAAWorld GRA

Use the trained reviewer on the same class of Linux CUDA machine. The runner loads Qwen3.5-35B-A3B with the [released step-13000 adapter](https://huggingface.co/Lance1573/AAAWorld-GRA-35B-A3B). [Prepare your build manifest](#prepare-a-build-manifest).

```sh
python3 -m pip install -r scoring/requirements-local.txt
python3 -m playwright install chromium
python3 -m scoring.evaluate --judge trained --manifest runs/my-generator/manifest.jsonl --device cuda:0
```

Open `runs/my-generator/comparison/trained/leaderboard_trained.csv`. The base and trained Qwen reviewers use the same replay, frame limits and decoding settings.

### Read your comparison

In the reviewer’s CSV, find your generator and check its rank, Elo, number of scored tasks and number of opponents. Rankings are refitted with your model included, so compare scores **within that file**. Inspect `pair_means.csv` beside it for the number of tasks shared with each opponent, and `summary.json` for completion status. The command writes per-build scores under `runs/my-generator/scores/<judge>/`. Run it again with the same manifest to reuse captures and finished reviews. Add `--report-only` to refit from saved scores without calling the reviewer. For scripts, read the JSON printed to standard output. It includes `candidates`, `status` and the path to the leaderboard. Progress messages go to standard error.

## Capture once and score with three reviewers

For all three GRA ladders on exactly the same valid builds, use the shared report below. The reference covers 1,053 builds and 3,159 valid judgments. The primary GRA rankings use 573 OpenCode first-round builds from 11 generators across 135 open tasks (30 Easy, 40 Medium, 50 Hard and 15 Challenge). The other 480 builds are grouped by harness, round and revision strategy. Set `OPENROUTER_API_KEY` or `GRA_API_KEY` for Gemini. The local reviewers run sequentially on GPU 0.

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

To compute Average for your own model, run each GRA on the same manifest. The three runs share `scores/`. Use the same generator name in the [human Elo CSV](#human-ratings), then refit the three GRA rankings on the builds all three scored. Supply that report directory to the Average command.

```sh
RUN=runs/my-generator
python3 -m scoring.ladder_report --manifest "$RUN/manifest.jsonl" --output "$RUN/scores" \
  --reference scoring/reference/gamegen-gra-v1/task_scores.csv --report "$RUN/comparison/all-three"
python3 -m scoring.ladder_average --report "$RUN/comparison/all-three" --human "$RUN/human_elo.csv" \
  --output "$RUN/comparison/leaderboard_average.csv"
```

Open `runs/my-generator/comparison/leaderboard_average.csv` for your four-way result. The command lists generators missing any component. A local composite that includes an estimated human Elo is itself an estimate.
