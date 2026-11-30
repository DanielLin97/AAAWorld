# Generate a game

From the repository root, on Linux or macOS with Python 3.10+, set the model provider and choose a task.

```bash
export OPENAI_BASE_URL=https://api.openai.com/v1
export OPENAI_API_KEY=your-provider-key
python3 -m generation list --tier Challenge
python3 -m generation run --task game-0071 --model MODEL --mode single --out runs/first
```

The provider must implement OpenAI-compatible Chat Completions. Use the model identifier returned by that provider. An optional `AAAWORLD_MAX_COMPLETION_TOKENS` sets the API output budget. The release uses the same single-HTML harness across modes. Each revision sees the previous source, original task and earlier round prompts. The harness embeds the bundled Three.js r160 library in the playable HTML. All other assets are generated inline.

| Mode | Input to each revision after R1 |
| --- | --- |
| `single` | Ends after R1. |
| `fixed` | The task's original R2–R4 prompts. R3 and R4 receive an actual playtest of the preceding game. A final playtest is saved. |
| `self-corr` | Auto's gate outcome, score and checklist findings for the preceding game. |
| `hitl-dev` | A developer's comment after playing the preceding game. |
| `hitl-player` | The preceding game's overall and four dimension ratings, plus optional player comments. |
| `sub-rsi` | The generator plays and reviews its own result through the same provider and model. Each version, including R4, receives a score and written feedback. |

For Fixed and Sub-RSI, use a vision-capable model and install Chromium. The model sees the launch frame and selects keyboard and mouse actions. The reviewer sees the resulting frames, input trace and browser errors. `AAAWORLD_CHROMIUM` can point to an existing Chromium executable. For Self-Corr, also install and configure [Auto](../scoring/README.md).

```bash
python3 -m pip install -r generation/requirements.txt
python3 -m playwright install chromium
python3 -m generation run --task game-0071 --model MODEL --mode sub-rsi \
  --from-run runs/first --out runs/self-review
```

Use `--from-run` across branches to copy the same R1 game for a controlled comparison. It requires the same task, model and API endpoint. A run always gets its own output directory. The hosted API harness supplies procedural inline assets.

## Human feedback

```bash
python3 -m generation run --task game-0071 --model MODEL --mode hitl-dev \
  --from-run runs/first --out runs/developer
python3 -m generation resume --out runs/developer --feedback-file round-2.json
```

Each human-feedback run exits with `awaiting_feedback` after R1, R2 and R3. Play the current `index.html`, save feedback on that version, and invoke `resume` once per round. Developers provide a JSON object such as `{"comment":"The guard turns without a cue. Add a visible warning before the alarm."}`. Player input uses overall reference attainment (0–100) and four dimension means (0–4).

```json
{"overall":52,"playability":2.5,"stability":3,"visual_quality":2,"interaction_feedback":1.5,"comment":"I could move, but could not see what triggered the alarm."}
```

## Run the historical agent harness

The original scheduler runs each game in a project workspace and preserves its agent session across rounds. Its public `new_branch` contains the OpenCode, Codex, DeepSeek, Prime and NVIDIA AVO adapters. The exporter prepares Single and Fixed runs for OpenCode or Codex. Human and Auto feedback for a newly generated version comes from that specific version. The six-mode single-file runner above handles those live feedback cycles. [Game-Gen source](https://github.com/XiaoQiangSHI/Game-Gen/tree/new_branch)

Run the export command from the AAAWorld repository. Choose a provider/model authenticated in OpenCode. The example selects one Challenge task; omit `--task` to export all 135. With `--download-cardinal` the workspace gets the official Cardinal skill. During a Fixed run, its asset requests use your own Cardinal account and may incur charges. The archived skill is v1.4.6. To run that version, pass `--cardinal-skill PATH_TO_INSTALLED_SKILL` in place of the download flag. The official download tracks the current release. [Cardinal skill ZIP](https://www.cardinal-agi.com/api/aigc/v1/skill/releases/latest/download?target=codex)

```bash
python3 -m generation.gamegen --out runs/original --harness opencode --mode fixed \
  --task game-0071 --model PROVIDER/MODEL --download-cardinal
GEN_CONFIG="$PWD/runs/original/benchmark.json"
git clone --branch new_branch --single-branch https://github.com/XiaoQiangSHI/Game-Gen.git
cd Game-Gen
npm ci
npm run build
npm start -- validate -c "$GEN_CONFIG"
npm start -- run -c "$GEN_CONFIG"
```

Use Node.js 24+ with the original scheduler. Set `CARDINAL_AIGC_API_KEY` for live asset calls. A Codex run additionally requires Codex CLI on PATH and a CC Switch CLI with `cc-switch start codex` and a configured provider. The included launcher forwards the original provider/model selection to CC Switch and starts the Codex app-server. The exporter records the selected model and skill version, and Game-Gen stores per-round transcripts with its workspace. Historical multi-file workspaces run locally; benchmark Studio starts its submissions inside the hosted single-file harness.

## Artifacts

`run.json` records the task, model, provider, mode, status and completed rounds. The root `index.html` is the latest generated artifact, and `rounds/rN/index.html` preserves each earlier version. `source.html` keeps the model's original HTML. Human feedback, Auto reports, playtest frames and self-reviews live with their respective rounds. A failed provider call can be retried with `python3 -m generation resume --out RUN_DIR`. Completed rounds and available reviews are reused.

The vendored Three.js build is licensed under the [MIT license](vendor/THREE-LICENSE.txt).

For Fixed and Sub-RSI playtests, the controller receives a screenshot, visible interface text and reference title. Structured calls request JSON mode and accept one well-formed answer inside prose or a Markdown fence. A format failure gets one correction from the same model with the same evidence. Local `controller-failure-*.json` and `self-review-failure-*.json` distinguish provider errors from invalid model replies and retain the failed output for diagnosis. A resumed playtest keeps the previous attempt's screenshots. [OpenRouter JSON mode](https://openrouter.ai/docs/api/reference/parameters#response-format)
