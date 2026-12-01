# AAAWorld

Generate playable games from 135 open-set tasks, compare revision strategies, and evaluate the resulting HTML builds with Auto or a Game Review Agent (GRA).

[Blind Play Arena](https://bench.cardinal-agi.com/aaaworld/arena/) · [Generation desk](https://bench.cardinal-agi.com/aaaworld/studio/) · [Open-set dataset](https://huggingface.co/datasets/Lance1573/AAAWorld-Open-Set) · [GRA weights](https://huggingface.co/Lance1573/AAAWorld-GRA-35B-A3B) · [Project site](https://bench.cardinal-agi.com/aaaworld/)

## Play a blind match

Play two games built for the same prompt side by side for 30 seconds. Choose A, B or a draw to reveal the models and share your match card. [Enter the arena](https://bench.cardinal-agi.com/aaaworld/arena/)

## Generate a game

The [open set](prompts/open-set.json) contains 30 Easy, 40 Medium, 50 Hard and 15 Challenge tasks. Each entry has a stable task ID and the original four round prompts. Use Python 3.10+ from the repository root.

```sh
export OPENAI_BASE_URL=https://openrouter.ai/api/v1
export OPENAI_API_KEY=your-provider-key
python3 -m generation list --tier Easy
python3 -m generation run --task game-0071 --model YOUR_MODEL --mode single --out runs/first
```

Open `runs/first/index.html` to play. For comparisons, reuse the same first round with `--from-run runs/first`.

| Generation mode | Feedback used for revision |
| --- | --- |
| Single | First prompt only |
| Fixed | The task's predefined instructions across four rounds |
| Self-Corr | Auto's objective checks and feedback |
| HITL-Dev | A developer plays and comments on each preceding version |
| HITL-Player | A player supplies an overall rating, four dimension ratings and optional feedback |
| Sub-RSI | The same model generates, plays, scores and revises its game |

The [generation guide](generation/README.md) covers model and browser requirements, round artifacts, human feedback and the scope of the public HTML harness.

## Request human annotation

Sign in to the benchmark, generate a game in the desk, then select its finished run. Enter the default reviewer accounts, additional accounts requested and total annotations. The receipt identifies the application for that exact server-generated build. [Open the generation desk](https://bench.cardinal-agi.com/aaaworld/studio/) · [Application API](studio/README.md)

## Score a game

| Pipeline | Input and output |
| --- | --- |
| Auto | Runs the game in Chromium, checks six gates and scores 41 rubric items with evidence |
| Frontier GRA | Sends playthrough frames and the task to a multimodal model API |
| Base Qwen GRA | Runs Qwen3.5-35B-A3B locally on the same replay |
| Trained GRA | Loads the published AAAWorld LoRA adapter on the same Qwen base |

The [scoring guide](scoring/README.md) covers recording, frame sampling, H0/H1/H2, individual judgments and aggregation. For autonomous review, the [live GRA runner](scoring/live.md) lets the reviewer request additional play, inspect frames and score the game in Chromium. The [model card](https://huggingface.co/Lance1573/AAAWorld-GRA-35B-A3B) includes loading instructions.

## GameGen leaderboards

Explore the [Average, human Overall and three GRA rankings](scoring/reference/gamegen-gra-v1/), with GRA scores for 1,053 builds. To compare a new generator, [score its builds and refit the ladders with the published reference](scoring/ladder.md).

## Licenses

Project code is available under [Apache 2.0](LICENSE). The open-set prompt collection is available under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). The bundled Three.js library retains its [MIT license](generation/vendor/THREE-LICENSE.txt). Referenced game titles belong to their respective owners.
