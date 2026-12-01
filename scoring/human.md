# Evaluate a generator with human playtests

**Need playtesters?** Sign in to the benchmark and open the [Generation desk](https://bench.cardinal-agi.com/aaaworld/studio/). Generate a game, preview the finished build, then apply for annotation. Choose the reviewers or request additional accounts and enter the number of playtests. The receipt lets staff assign the work. The application covers that desk run. [Studio API and receipt](../studio/README.md#api)

**Already have your own game builds?** Collect human Reference Attainment (RA) ratings for your generator and compare them locally with the 11 published Overall models. The command needs only your candidate's ratings and runs on a CPU. Public Arena A/B votes measure blind preference; the Overall ladder uses individual RA scores.

## Try the example

The example shows the Overall point-estimate calculation with fictional ratings. For your own comparison, confirm that each build came from the **first OpenCode round on the original prompt**. The ratings CSV contains no harness or round metadata, so the command relies on your build records. A Studio annotation receipt alone does not establish this eligibility.

From the repository root, run the following with Python 3.10+.

```sh
python3 -m pip install numpy
python3 -m scoring.ladder_human --generator "Example Generator" \
  --ratings scoring/examples/human_ratings.csv --output runs/example-human/human_elo.csv
```

The [sample CSV](examples/human_ratings.csv) covers two of 135 tasks. These rows illustrate the calculation; use your own playtests to estimate your model. The command prints the candidate's estimated rank, Elo, task count and number of opponents as JSON. Open `runs/example-human/human_elo.csv` for the entire refitted table.

## Score your builds

1. Use one first-round OpenCode build per task. Match each build to its original [open-set task ID and prompt](../prompts/open-set.json). The full suite covers 135 tasks. A smaller run reports how many of those tasks and reference opponents actually contributed.
2. Have each player review the reference game brief and gameplay video, play the candidate build, and rate how closely its playable scene attains the reference. Use an overall RA from 0 to 100 in steps of five. Keep the screened playtests, with one score per player per build. For a stable estimate, collect several independent playtests per build.
3. Copy the sample CSV and replace its rows with your ratings. Reuse each player's local anonymous `rater_id` across tasks. Use `task_id,rater_id,ra` as the header. Replace the generator name, input path and output path in the example command. Use the same generator name in all four ladders.

For a build that fails the benchmark's runnability gate, add the optional `status` column and use one row `game-0034,,0,failed_gate`. Rated builds can leave `status` empty. Omit tasks you have not evaluated. One rated task can give a preliminary estimate. Interpret a small run only for the tasks and opponents it covers. If all observed pairwise outcomes are wins or all are losses, there is no finite unpenalized Elo. The command exits without producing a ranking and asks for more shared tasks or playtests.

## Read the result

Every row is marked `local_estimate`. Compare models within the same output, since adding a model can shift the others. Use this CSV with the [Average command](ladder.md#reproduce-the-average-leaderboard) after scoring the same generator in all three GRAs. The command writes files locally. Publishing an official entry requires benchmark review.

The published human Overall fit compares same-task RA, gives ties half credit, weights each observed generator pair equally, and fits an unpenalized Bradley–Terry model centered at 1500. Its [37 reference pair credits](reference/gamegen-gra-v1/human_pair_means.csv) reproduce all 11 [published point estimates](reference/gamegen-gra-v1/human_elo.csv) to eight decimals.

For a new independent cohort, the command resamples candidate player weights 16,384 times and compares its mean RA with the [reference distributions](reference/gamegen-gra-v1/human_ra_reference.csv) for the same tasks. The reference stores 256 equally weighted midpoint quantiles of the original rater-resampled mean RA for each of 575 builds, or one value for a constant distribution. Historical pair credits stay fixed; candidate-versus-reference win probabilities use these quantile approximations. The reference contains aggregate distributions only. Task coverage and the comparability of the new playtest cohort affect the estimate.
