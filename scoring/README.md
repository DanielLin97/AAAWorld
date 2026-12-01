# Scoring games

Run the commands below from the repository root. Auto evaluates the playable build. The three GRA backends score a saved playthrough of that build against the original task and reference game.

**Comparing a new generator with the public rankings?** Choose [human ratings](ladder.md#human-ratings), [Gemini GRA](ladder.md#gemini-gra), [Qwen GRA](ladder.md#qwen-gra) or [AAAWorld GRA](ladder.md#aaaworld-gra) in the evaluation guide. The commands below score an individual game. [Published GameGen results](reference/gamegen-gra-v1/)

## Auto

Install Node.js 20+, an authenticated Codex CLI and Chromium.

```sh
npm --prefix scoring/auto_engine install --no-package-lock
(cd scoring/auto_engine && npx playwright install chromium)
python3 -m scoring.auto --game runs/first/index.html --task-id game-0071 --output reviews/auto.json
```

The CLI uses the deployed browser preflight, full reviewer prompt and six-gate rubric. The runner uses the deployed candidate validator and allows up to three scoring attempts. A repair receives the previous candidate and validation errors. Once navigation, a gameplay input and a subsequent observation have been verified, a repair reuses that playthrough with at most four browser calls. A new playthrough allows 20 calls. Recoverable transport interruptions with reusable evidence can extend the limit by up to three attempts. Each attempt saves its prompt, response and event log. When comparing systems, keep the model and runner fixed across builds. A fixed Playwright preflight checks reachability, initialization, canvas dimensions and rendered content. A Codex reviewer then uses Playwright to test entry into gameplay and blocking runtime errors. Failure of a game gate yields zero. Browser or reviewer errors cause a nonzero exit. After all gates pass, the runner sums the 41 observed items and divides by their applicable maximum, rounded to one decimal place. Reports include all item outcomes and the gate sequence. Revision feedback includes the six applicable items with the most points lost and the observed behavior for each. A sibling directory retains browser logs and screenshots.

Set `--model` or `AAAWORLD_AUTO_MODEL` to use the same reviewer throughout a comparison. `CODEX_BIN` selects a Codex executable. `AAAWORLD_CHROMIUM` can point to an installed Chromium executable. For an OpenRouter account, set `AAAWORLD_AUTO_PROVIDER=openrouter`, `OPENROUTER_API_KEY` and a Responses-compatible `AAAWORLD_AUTO_MODEL`. Use a dedicated authenticated worker for the Codex CLI. Package locally referenced game assets together with the HTML file. Auto serves the game from loopback and limits browser requests to its own origin.

## Prepare one replay for all GRA backends

```sh
python3 -m pip install -r scoring/requirements.txt
python3 -m playwright install chromium
python3 -m scoring.record --game runs/first/index.html --output reviews/play.webm
python3 -m scoring.prepare --video reviews/play.webm --task-id game-0071 --output reviews/frames
```

Play in the browser window, then press Return in the recording terminal. You can also supply an existing gameplay video directly to `scoring.prepare`. `--task-id` reads the reference title and original prompt directly from the 135-task catalog. To score a custom task, use `--task-file task.txt` with its original description and reference title. Specify `--source agent` or `--source scripted` for recordings produced by an agent or a script. The sampler takes 16 uniformly spaced presentation times and selects the most recent decoded frame at or before each time. It preserves aspect ratio and caps the long edge at 640 pixels. Use the same `replay.json` for each comparison.

## Choose the scoring model

| Backend | Model input | Configuration |
| --- | --- | --- |
| `frontier` | Single call with all 16 frames and the original scoring rubric | Multimodal Responses or Chat Completions endpoint and its deployed model ID |
| `qwen` | H0, H1 or H2 with exact local token accounting | Qwen/Qwen3.5-35B-A3B |
| `trained` | The same local harness and processor | Published step-13000 adapter on the Qwen base |

```sh
# Set GRA_API_KEY to your own OpenRouter key in the environment.
GRA_BASE_URL=https://openrouter.ai/api/v1 python3 -m scoring.gra frontier \
  --model openai/gpt-6-astra --wire chat --reasoning high \
  --replay reviews/frames/replay.json --output reviews/frontier.json

# Use a GPU with enough memory for the BF16 weights, or pass --device cpu on a high-memory host.
python3 -m pip install -r scoring/requirements-local.txt
python3 -m scoring.gra qwen --harness h2 --terminal \
  --replay reviews/frames/replay.json --output reviews/qwen.json
python3 -m scoring.gra trained --harness h2 --terminal \
  --replay reviews/frames/replay.json --output reviews/gra.json
```

The Astra example retains the archived 16-frame, single-call, high-reasoning protocol. The historical run used an account-authenticated Codex interface. The public command uses the provider HTTP API. [OpenRouter model card](https://openrouter.ai/openai/gpt-6-astra) · [Reasoning settings](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)

Use `--wire chat --base-url https://your-provider.example/v1` for another compatible Chat Completions endpoint. `--reasoning` is optional. Providers count reasoning and image tokens differently. To compare all three models on the same single-call evidence, select `--harness h0` for both local models. Local runs accept a model ID or an existing local model directory via `--base-model` and `--adapter`. The default trained adapter is on [Hugging Face](https://huggingface.co/Lance1573/AAAWorld-GRA-35B-A3B).

H0 reads all frames once. H1 first reads eight frames, writes up to 96 tokens of memory, then reads the remaining eight. H2 initially sees four evenly spaced frames and can revisit frames, compare two views, crop a region or write memory. The initial local budget is 4,096 image tokens, 32,768 prompt tokens and 384 output tokens in total, with at most eight calls in H2. The optional H2 terminal readout gives a failed scoring episode one additional greedy call of at most 384 output tokens using previously seen evidence. Its usage is recorded separately.

Each result records validity, overall score (0–100), four experience tiers (0–4), checklist booleans and a recommendation flag. The local scorer keeps the frozen parser’s support for task-specific checklist keys. The frontier comparison uses the four checklist IDs in the prompt. Invalid output is retained and causes a nonzero exit. For multiple playthroughs per game version, put one JSON object per line in a manifest with `instance_id` and a `result` path relative to the manifest. `python3 -m scoring.aggregate --manifest reviews/index.jsonl --output reviews/summary.json` averages valid replays per version, reports coverage, and averages available versions with equal weight.

For the real-browser protocol, run [live GRA](live.md). It pairs the base or trained reviewer with a fixed player and records their actions and observations.
