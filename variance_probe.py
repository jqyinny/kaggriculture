#!/usr/bin/env python3
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kaggle_environments import make
from kaggriculture.base_wheat_agent import agent as wheat_agent
from kaggriculture.agent import agent as current_agent

OPPONENTS = ['random', 'starter', 'pass']
CONFIGS = [
    {'episodeSteps': 720},
    {'episodeSteps': 720, 'seed': 1},
    {'episodeSteps': 720, 'seed': 42},
    {'episodeSteps': 720, 'seed': 99},
]

AGENTS = {
    'wheat': wheat_agent,
    'current': current_agent,
}

for label, fn in AGENTS.items():
    print(f'\n=== {label} ===')
    for opp in OPPONENTS:
        print(f'Opponent: {opp}')
        for cfg in CONFIGS:
            scores = []
            for i in range(10):
                env = make('kaggriculture', configuration=cfg, debug=True)
                env.run([fn, opp])
                scores.append(env.steps[-1][0].reward)
            avg = sum(scores) / len(scores)
            print(f'  cfg={cfg}: avg={avg:.1f}, min={min(scores):.1f}, max={max(scores):.1f}, unique={sorted(set(scores))}')
