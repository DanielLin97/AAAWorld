# AAAWorld Open Set

The manifest contains 135 distinct game-generation tasks. Each task has its published tier, reference title, and four original Chinese prompts in execution order. R1 is the single-turn input. R2–R4 supply the task-specific Fixed revisions.

| Tier | Tasks |
| --- | ---: |
| Easy | 30 |
| Medium | 40 |
| Hard | 50 |
| Challenge | 15 |

The 135-task inventory determines tier membership and the first-round wording. The task IDs also match the archived game-generation catalog. Each first-round prompt matches its entry in the original four-round prompt inventory. The two overlapping Medium candidates occur once, under Easy.

Read `games[].rounds[0].prompt` for a single-turn run. The aggregate JSON can also be imported into the original [Game-Gen harness](https://github.com/XiaoQiangSHI/Game-Gen/tree/new_branch).
