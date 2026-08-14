"""Benchmark harness for A/B testing agent variants against the standard
opponent set. Replaces the one-off Python snippets that got hand-rewritten
throughout strategy-tuning sessions -- same env.run() loop every time, just
varying which agent modules and how many seeds.

Usage:
    python bench.py agent.py
    python bench.py agent.py:baseline agent_variant.py:variant --seeds 6
    python bench.py agent.py --opponents starter,melon_agent --seeds 10
    python bench.py agent.py --steps 96 --seeds 2   # quick smoke test

Each positional arg is a path to a file defining agent(obs), optionally
suffixed with :label (default: the filename without .py). Opponent names
matching a builtin ('starter', 'random', 'pass') are passed straight to
kaggle_environments; anything else is imported the same way (a local
<name>.py in this directory defining agent(obs)) and its .agent used.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

from kaggle_environments import make

BUILTIN_OPPONENTS = {"starter", "random", "pass"}
DEFAULT_OPPONENTS = ["starter", "random", "pass", "carrot_agent", "melon_agent", "rancher_agent"]
HERE = Path(__file__).resolve().parent


def load_agent(path_str):
    label = None
    if ":" in path_str:
        path_str, label = path_str.rsplit(":", 1)
    path = Path(path_str)
    if not path.is_absolute():
        candidate = HERE / path
        path = candidate if candidate.exists() else path
    path = path.resolve()
    label = label or path.stem
    spec = importlib.util.spec_from_file_location(f"_bench_{label}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return label, module.agent


def resolve_opponent(name):
    if name in BUILTIN_OPPONENTS:
        return name, name
    label, agent_fn = load_agent(str(HERE / f"{name}.py"))
    return name, agent_fn


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("variants", nargs="+", help="agent file(s), optionally path:label")
    parser.add_argument("--opponents", default=",".join(DEFAULT_OPPONENTS),
                         help="comma-separated opponent names (builtin or local <name>.py)")
    parser.add_argument("--seeds", type=int, default=5, help="seeds 0..N-1 per matchup")
    parser.add_argument("--steps", type=int, default=720, help="episodeSteps (720 = full 30-day season)")
    parser.add_argument("--raw", action="store_true", help="print every seed's reward, not just the average")
    args = parser.parse_args()

    labeled_variants = [load_agent(v) for v in args.variants]
    opponents = [resolve_opponent(o) for o in args.opponents.split(",")]

    results = {}  # (opp_name, label) -> [rewards]
    for opp_name, opp_agent in opponents:
        for label, agent_fn in labeled_variants:
            rewards = []
            for seed in range(args.seeds):
                env = make("kaggriculture", configuration={"episodeSteps": args.steps, "seed": seed}, debug=True)
                env.run([agent_fn, opp_agent])
                rewards.append(env.steps[-1][0].reward)
            results[(opp_name, label)] = rewards
            avg = sum(rewards) / len(rewards)
            line = f"{opp_name:15s} {label:15s} avg={avg:8.0f}"
            if args.raw:
                line += "  " + str([f"{r:.0f}" for r in rewards])
            print(line, flush=True)

    if len(labeled_variants) > 1:
        print("\n=== summary (avg per variant across all opponents) ===")
        for label, _ in labeled_variants:
            vals = [sum(results[(o, label)]) / len(results[(o, label)]) for o, _ in opponents]
            print(f"{label:15s} avg={sum(vals) / len(vals):8.0f}  per-opponent={[f'{v:.0f}' for v in vals]}")


if __name__ == "__main__":
    sys.exit(main())
