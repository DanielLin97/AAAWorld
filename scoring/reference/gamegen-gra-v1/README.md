# GameGen GRA leaderboards

The three reviewers scored the same scripted playthrough for each of 1,053 builds. All 3,159 judgments are valid. The OpenCode first-round ladder covers 573 builds from 11 generators on 135 distinct tasks (30 Easy, 40 Medium, 50 Hard and 15 Challenge).

| Generator | Tasks | Gemini 4 Neon rank / Elo | Qwen3.5-35B-A3B rank / Elo | AAAWorld GRA rank / Elo |
| --- | ---: | ---: | ---: | ---: |
| GPT-6.2 Astra | 15 | 1 / 1,833.8 | 1 / 1,775.2 | 1 / 1,686.4 |
| GPT-6 Astra | 135 | 2 / 1,715.9 | 2 / 1,736.8 | 3 / 1,576.5 |
| Opus 5.5 | 135 | 3 / 1,553.9 | 5 / 1,475.3 | 5 / 1,488.8 |
| Fable 5.2 | 15 | 4 / 1,507.0 | 4 / 1,493.0 | 4 / 1,534.9 |
| Gemini 4 Neon | 15 | 5 / 1,462.4 | 3 / 1,526.3 | 2 / 1,581.6 |
| Kimi K3 | 30 | 6 / 1,443.6 | 8 / 1,426.5 | 7 / 1,455.1 |
| Fable 5.1 | 68 | 7 / 1,443.0 | 7 / 1,439.7 | 9 / 1,446.8 |
| GLM-5.3 | 30 | 8 / 1,408.7 | 10 / 1,397.7 | 8 / 1,448.3 |
| GPT-5.6 Sol | 30 | 9 / 1,394.0 | 9 / 1,420.8 | 10 / 1,411.1 |
| Opus 5 | 70 | 10 / 1,382.5 | 6 / 1,440.4 | 6 / 1,470.7 |
| DeepSeek V4-Flash | 30 | 11 / 1,355.2 | 11 / 1,368.4 | 11 / 1,399.9 |

Each observed generator pair has equal weight in the Elo fit. Its win rate is measured on shared tasks. GPT-6.2 Astra, Gemini 4 Neon and Fable 5.2 each ran on the 15 Challenge tasks. The three reviewer scales are fitted independently.

Browse the [Gemini](https://bench.cardinal-agi.com/aaaworld/?judge=gemini#leaderboard), [Qwen](https://bench.cardinal-agi.com/aaaworld/?judge=qwen#leaderboard) and [AAAWorld GRA](https://bench.cardinal-agi.com/aaaworld/?judge=trained#leaderboard) ladders on the benchmark site.

## Results and comparison

- Download the full rankings from [Gemini 4 Neon](leaderboard_gemini.csv), [Qwen3.5-35B-A3B](leaderboard_qwen.csv) and [AAAWorld GRA](leaderboard_trained.csv). Each CSV includes the other 480 builds grouped by harness, round and revision strategy. Single-generator tracks report a mean score out of 100.
- Inspect the [per-build scores](task_scores.csv), [generator coverage](coverage.csv) and [pairwise win credits](pair_means.csv).
- To place a new generator on the same ladders, follow the [capture, scoring and comparison guide](../../ladder.md). Its comparison command loads the per-build reference included in this directory.

Gemini 4 Neon used H0 with high reasoning and a 16,384-token output limit. Raw Qwen and the step-13000 AAAWorld GRA adapter used H2 with terminal readout.
