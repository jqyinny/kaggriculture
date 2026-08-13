from collections import deque

# Simple single-farmer melon-focused loop. Melon has the best net $/day of
# any crop (research_economics.py) but a long 10-day cycle and an $80 seed,
# so this agent bridges the early game on cheap wheat before switching its
# planting focus over to melon. No hands, no land, no fertilizer.

DIRS = [(0, -1, "NORTH"), (0, 1, "SOUTH"), (1, 0, "EAST"), (-1, 0, "WEST")]

CROPS_INFO = {
    "WHEAT": {"seed_cost": 10, "first_yield_day": 2},
    "MELON": {"seed_cost": 80, "first_yield_day": 10},
}

# Bridge: keep planting wheat for cash flow through the early days; only
# switch the planting focus to melon once we're past the opening days AND
# sitting on a real cash cushion (a few melon seeds' worth).
MELON_SWITCH_DAY = 5
MELON_SWITCH_CASH = 300

WHEAT_SEED_STOCK_TARGET = 5
MELON_SEED_STOCK_TARGET = 2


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


def choose_crop(day, money):
    if day >= MELON_SWITCH_DAY and money >= MELON_SWITCH_CASH:
        return "MELON"
    return "WHEAT"


def tile_action(tile, day, seeds, chosen_crop):
    """Action to take while standing on this tile, or None if nothing to do here.
    Handles whatever crop happens to already be growing on the tile (any mix
    of leftover wheat and current-focus melon), not just chosen_crop."""
    if is_plant(tile):
        info = CROPS_INFO.get(tile["crop"])
        if info is None:
            return None
        age = day - tile["planted_day"]
        if tile.get("yield_units", 0) > 0 and age >= info["first_yield_day"]:
            return ["HARVEST"]
        if not tile.get("watered_today", False):
            return ["WATER"]
        return None
    if is_weed(tile):
        return ["DIG"]
    if tile is None and chosen_crop and seeds.get(chosen_crop, 0) > 0:
        return ["PLANT", chosen_crop]
    return None


def choose_seed_purchase(seeds, money, chosen_crop):
    target = MELON_SEED_STOCK_TARGET if chosen_crop == "MELON" else WHEAT_SEED_STOCK_TARGET
    cost = CROPS_INFO[chosen_crop]["seed_cost"]
    if seeds.get(chosen_crop, 0) < target and money >= cost:
        return chosen_crop
    return None


def sell_actions(shed, prices):
    actions = []
    wheat_qty = shed.get("WHEAT", 0)
    if wheat_qty >= 8 and prices.get("WHEAT", 25) >= 20:
        actions.append(["SELL", "WHEAT", min(wheat_qty, 15)])
    melon_qty = shed.get("MELON", 0)
    if melon_qty >= 2 and prices.get("MELON", 250) >= 180:
        actions.append(["SELL", "MELON", min(melon_qty, 6)])
    return actions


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

    chosen_crop = choose_crop(day, money)

    market = sell_actions(shed, prices)
    seed_buy = choose_seed_purchase(seeds, money, chosen_crop)
    if seed_buy:
        market.append(["BUY_SEED", seed_buy, 1])

    fx, fy = me["farmer"]
    tile = board[fy][fx]

    action = tile_action(tile, day, seeds, chosen_crop)
    if action is not None:
        return {"farmer": action, "hands": [], "market": market}

    target = bfs_find(board, (fx, fy), lambda t: tile_action(t, day, seeds, chosen_crop) is not None)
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
