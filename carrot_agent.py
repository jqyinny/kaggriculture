from collections import deque

# Simple single-farmer carrot loop: same shape as base_wheat_agent.py but
# carrot-only. No hands, no land, no animals, no fertilizer.

DIRS = [(0, -1, "NORTH"), (0, 1, "SOUTH"), (1, 0, "EAST"), (-1, 0, "WEST")]

CARROT_SEED_COST = 20
CARROT_FIRST_YIELD_DAY = 2  # engine: CROPS["CARROT"]["first_yield_day"]
CARROT_SEED_STOCK_TARGET = 3
SELL_MIN_QTY = 6
SELL_MIN_PRICE = 28


def is_plant(tile):
    return isinstance(tile, dict) and tile.get("kind") == "PLANT"


def is_weed(tile):
    return isinstance(tile, dict) and tile.get("kind") == "WEED"


def step_toward(pos, target):
    fx, fy = pos
    tx, ty = target
    dx, dy = tx - fx, ty - fy
    if dx == 0 and dy == 0:
        return None
    if abs(dx) >= abs(dy) and dx != 0:
        return "EAST" if dx > 0 else "WEST"
    return "SOUTH" if dy > 0 else "NORTH"


def bfs_find(board, start, predicate):
    w, h = len(board[0]), len(board)
    seen = {start}
    q = deque([start])
    while q:
        x, y = q.popleft()
        if (x, y) != start and predicate(board[y][x]):
            return (x, y)
        for dx, dy, _ in DIRS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    return None


def tile_action(tile, day, has_seed):
    """Action to take while standing on this tile, or None if nothing to do here."""
    if is_plant(tile):
        age = day - tile["planted_day"]
        if tile.get("yield_units", 0) > 0 and age >= CARROT_FIRST_YIELD_DAY:
            return ["HARVEST"]
        if not tile.get("watered_today", False):
            return ["WATER"]
        return None
    if is_weed(tile):
        return ["DIG"]
    if tile is None and has_seed:
        return ["PLANT", "CARROT"]
    return None


def agent(obs):
    player = obs["player"]
    me = obs["farms"][player]
    private = obs["private"]
    board = me["tiles"]
    day = obs["day"]
    money = me["money"]
    prices = obs.get("market", {}).get("prices", {})
    shed = private.get("shed", {})
    seeds = private.get("seeds", {})

    market = []

    qty = shed.get("CARROT", 0)
    price = prices.get("CARROT", 35)
    if qty >= SELL_MIN_QTY and price >= SELL_MIN_PRICE:
        market.append(["SELL", "CARROT", min(qty, 15)])

    if seeds.get("CARROT", 0) < CARROT_SEED_STOCK_TARGET and money >= CARROT_SEED_COST:
        market.append(["BUY_SEED", "CARROT", 1])

    fx, fy = me["farmer"]
    tile = board[fy][fx]
    has_seed = seeds.get("CARROT", 0) > 0

    action = tile_action(tile, day, has_seed)
    if action is not None:
        return {"farmer": action, "hands": [], "market": market}

    target = bfs_find(board, (fx, fy), lambda t: tile_action(t, day, has_seed) is not None)
    if target:
        move = step_toward((fx, fy), target)
        if move:
            return {"farmer": [move], "hands": [], "market": market}

    return {"farmer": ["PASS"], "hands": [], "market": market}


if __name__ == "__main__":
    from kaggle_environments import make
    env = make("kaggriculture", configuration={"episodeSteps": 720}, debug=True)
    env.run([agent, "random"])
    final = env.steps[-1]
    for i, s in enumerate(final):
        print(f"Player {i}: reward={s.reward}, status={s.status}")
