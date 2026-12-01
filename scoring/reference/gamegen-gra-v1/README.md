# GameGen leaderboards

The three reviewers scored the same scripted playthrough for each of 1,053 builds. All 3,159 judgments are valid. The OpenCode first-round ladder covers 573 builds from 11 generators on 135 distinct tasks (30 Easy, 40 Medium, 50 Hard and 15 Challenge).

**Average** gives 25% weight each to the human Overall Elo, Gemini 4 Neon Elo, raw Qwen Elo and trained AAAWorld GRA Elo. Generators are ranked by the arithmetic mean of the four published fit values before display rounding. The human Overall fit covers 575 builds and the GRA fits cover 573. Two Medium builds with unresolved generator identity were excluded from the GRA schedule. All four ladders cover 135 distinct tasks.

| Generator | Tasks (human / GRA) | Average rank / Elo | Human rank / Elo | Gemini 4 Neon rank / Elo | Qwen3.5-35B-A3B rank / Elo | AAAWorld GRA rank / Elo |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GPT-6.2 Astra | 15 / 15 | **1 / 1,746.95** | 2 / 1,692.5 | 1 / 1,833.8 | 1 / 1,775.2 | 1 / 1,686.4 |
| GPT-6 Astra | 135 / 135 | **2 / 1,678.60** | 3 / 1,685.1 | 2 / 1,715.9 | 2 / 1,736.8 | 3 / 1,576.5 |
| Fable 5.2 | 15 / 15 | **3 / 1,580.89** | 1 / 1,788.6 | 4 / 1,507.0 | 4 / 1,493.0 | 4 / 1,534.9 |
| Opus 5.5 | 135 / 135 | **4 / 1,543.76** | 4 / 1,657.1 | 3 / 1,553.9 | 5 / 1,475.3 | 5 / 1,488.8 |
| Gemini 4 Neon | 15 / 15 | **5 / 1,526.09** | 6 / 1,534.2 | 5 / 1,462.4 | 3 / 1,526.3 | 2 / 1,581.6 |
| Fable 5.1 | 70 / 68 | **6 / 1,466.30** | 5 / 1,535.7 | 7 / 1,443.0 | 7 / 1,439.7 | 9 / 1,446.8 |
| Opus 5 | 70 / 70 | **7 / 1,427.02** | 7 / 1,414.5 | 10 / 1,382.5 | 6 / 1,440.4 | 6 / 1,470.7 |
| Kimi K3 | 30 / 30 | **8 / 1,426.97** | 8 / 1,382.7 | 6 / 1,443.6 | 8 / 1,426.5 | 7 / 1,455.1 |
| GLM-5.3 | 30 / 30 | **9 / 1,396.50** | 10 / 1,331.3 | 8 / 1,408.7 | 10 / 1,397.7 | 8 / 1,448.3 |
| GPT-5.6 Sol | 30 / 30 | **10 / 1,391.46** | 9 / 1,339.9 | 9 / 1,394.0 | 9 / 1,420.8 | 10 / 1,411.1 |
| DeepSeek V4-Flash | 30 / 30 | **11 / 1,315.45** | 11 / 1,138.4 | 11 / 1,355.2 | 11 / 1,368.4 | 11 / 1,399.9 |

Each observed generator pair has equal weight in the Elo fit. Its win rate is measured on shared tasks. GPT-6.2 Astra, Gemini 4 Neon and Fable 5.2 each ran on the 15 Challenge tasks. The three reviewer scales are fitted independently.

Browse the [🏆 Overall (human)](https://bench.cardinal-agi.com/aaaworld/#leaderboard), [🏆 Gemini GRA](https://bench.cardinal-agi.com/aaaworld/?judge=gemini#leaderboard), [🏆 Qwen GRA](https://bench.cardinal-agi.com/aaaworld/?judge=qwen#leaderboard), [🏆 AAAWorld GRA](https://bench.cardinal-agi.com/aaaworld/?judge=trained#leaderboard) and [🏆 Average](https://bench.cardinal-agi.com/aaaworld/?judge=average#leaderboard) ladders on the benchmark site.

## Results and comparison

- Download the [Average leaderboard and its four component Elo ratings](leaderboard_average.csv) and the [human Overall ratings with task counts](human_elo.csv). Human Elo values come from the Overall fit before rounding for the website.
- Download the full GRA rankings from [Gemini 4 Neon](leaderboard_gemini.csv), [Qwen3.5-35B-A3B](leaderboard_qwen.csv) and [AAAWorld GRA](leaderboard_trained.csv). Each CSV includes the other 480 builds grouped by harness, round and revision strategy. Single-generator tracks report a mean score out of 100.
- Inspect the [per-build scores](task_scores.csv), [generator coverage](coverage.csv) and [pairwise win credits](pair_means.csv).
- To compare your model, choose [human ratings](../../ladder.md#human-ratings), [Gemini GRA](../../ladder.md#gemini-gra), [Qwen GRA](../../ladder.md#qwen-gra) or [AAAWorld GRA](../../ladder.md#aaaworld-gra). Each GRA command captures your games, scores them with that reviewer and refits its ladder with the published reference.

Gemini 4 Neon used H0 with high reasoning and a 16,384-token output limit. Raw Qwen and the step-13000 AAAWorld GRA adapter used H2 with terminal readout.
