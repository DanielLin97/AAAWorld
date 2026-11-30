"""Score one playable-game replay with a frontier API, raw Qwen, or AAAWorld GRA."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from .protocol import BASE_MODEL, TRAINED_MODEL, evidence, parse


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend", choices=["frontier", "qwen", "trained"])
    p.add_argument("--replay", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--harness", choices=["h0", "h1", "h2"], default="h0")
    p.add_argument("--terminal", action="store_true", help="One extra greedy readout of already-seen evidence after invalid H2")
    p.add_argument("--base-model", default=BASE_MODEL)
    p.add_argument("--adapter", default=TRAINED_MODEL)
    p.add_argument("--device", default="auto", help="Transformers device_map, e.g. auto or cuda:0")
    p.add_argument("--model", help="Provider's deployed model ID for frontier API")
    p.add_argument("--base-url", default=os.getenv("GRA_BASE_URL", "https://api.openai.com/v1"))
    p.add_argument("--wire", choices=["responses", "chat"], default="responses")
    p.add_argument("--reasoning", help="Provider-supported reasoning effort, e.g. high")
    p.add_argument("--max-output-tokens", type=int, default=16384, help="Frontier response budget including reasoning")
    args = p.parse_args()
    if args.terminal and args.harness != "h2":
        p.error("--terminal applies to H2")
    if args.backend == "frontier" and (not args.model or args.harness != "h0"):
        p.error("The frontier API comparison requires --model and the single-call H0 harness")
    messages = evidence(args.replay)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.backend == "frontier":
        from .frontier import review
        result = review(messages, args.model, args.base_url, os.getenv("GRA_API_KEY"),
                        args.wire, args.reasoning, args.max_output_tokens)
        result.update(prediction=parse(result["completion"]), model=args.model, wire=args.wire,
                      reasoning=args.reasoning, max_output_tokens=args.max_output_tokens)
    else:
        from .local_model import Reviewer
        from .replay import review
        adapter = args.adapter if args.backend == "trained" else None
        reviewer = Reviewer(args.base_model, adapter, args.device)
        work = Path(tempfile.mkdtemp(prefix="gra-evidence-", dir=args.output.parent))
        result = review(messages, args.harness, reviewer, work, args.terminal)
        result.update(model=adapter or args.base_model, base_model=args.base_model, trace_directory=work.name)
    result.update(status="completed" if result["prediction"] else "invalid", backend=args.backend,
                  harness=args.harness, terminal=args.terminal, replay=str(args.replay))
    payload = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    with tempfile.NamedTemporaryFile("w", dir=args.output.parent, delete=False, encoding="utf-8") as f:
        f.write(payload)
    Path(f.name).replace(args.output)
    print(json.dumps({"status": result["status"], "prediction": result["prediction"]}, ensure_ascii=False))
    if not result["prediction"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
