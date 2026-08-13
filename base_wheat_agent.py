from collections import deque

DIRS = [
    (0, -1, "NORTH"),
    (0, 1, "SOUTH"),
    (-1, 0, "WEST"),
    (1, 0, "EAST"),
]
CROP_PRIORITY = ["WHEAT", "CARROT", "TOMATO", "STRAWBERRY", "MELON"]
SEED_COST = {"WHEAT": 10, "CARROT": 20, "TOMATO": 50, "STRAWBERRY": 100, "MELON": 80}


def is_plant(tile):
    return isinstance(tile, dict) and tile.get("kind") == "PLANT"


def is_weed(tile):
    return isinstance(tile, dict) and tile.get("kind") == "WEED"


def crop_phase_priority(day, money):
    return ["WHEAT", "WHEAT", "WHEAT", "CARROT", "WHEAT"]


def choose_crop(private, day, money):
    seeds = private.get("seeds", {})
    for crop in crop_phase_priority(day, money):
        if seeds.get(crop, 0) > 0:
            return crop
    if money >= SEED_COST["CARROT"] and day >= 2:
        return "CARROT"
    return "WHEAT"


def nearest_move_toward(me, target_x, target_y):
    fx, fy = me["farmer"]
    best = None
    for dx, dy, name in DIRS:
        nx = fx + dx
        ny = fy + dy
        if not (0 <= nx < len(me["tiles"][0]) and 0 <= ny < len(me["tiles"])):
            continue
        dist = abs(nx - target_x) + abs(ny - target_y)
        if best is None or dist < best[0]:
            best = (dist, name)
    return best[1] if best else None


def find_target_tile(me):
    fx, fy = me["farmer"]
    board = me["tiles"]
    q = deque([(fx, fy)])
    seen = {(fx, fy)}

    while q:
        x, y = q.popleft()
        tile = board[y][x]

        if tile is None:
            return x, y
        if is_weed(tile):
            return x, y
        if is_plant(tile):
            needs_work = tile.get("yield_units", 0) > 0 or not tile.get("watered_today", False)
            if needs_work:
                return x, y

        for dx, dy, _ in DIRS:
            nx = x + dx
            ny = y + dy
            if 0 <= nx < len(board[0]) and 0 <= ny < len(board) and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))

    return fx, fy


def should_hire(me, day):
    if day < 2:
        return False
    if me.get("hires_today", 0) >= 2:
        return False
    return me["money"] >= 500


def choose_seed_purchase(private, money, day):
    # Aggressive wheat baseline: stock up on cheap seed and only diversify late if cash permits.
    if day < 8:
        targets = {"WHEAT": 12, "CARROT": 2, "TOMATO": 0, "STRAWBERRY": 0, "MELON": 0}
    elif day < 15:
        targets = {"WHEAT": 8, "CARROT": 4, "TOMATO": 0, "STRAWBERRY": 0, "MELON": 0}
    else:
        targets = {"WHEAT": 6, "CARROT": 3, "TOMATO": 1, "STRAWBERRY": 0, "MELON": 0}

    for crop in CROP_PRIORITY:
        if private["seeds"].get(crop, 0) < targets.get(crop, 0) and money >= SEED_COST.get(crop, 0):
            return crop
    return None


def sell_surplus(private, market_prices):
    sell_actions = []
    items = ["WHEAT", "CARROT", "TOMATO", "STRAWBERRY", "MELON"]
    for item in items:
        qty = private["shed"].get(item, 0)
        if qty <= 0:
            continue
        price = market_prices.get(item, 0)

        if item == "WHEAT" and price >= 35 and qty >= 10:
            sell_actions.append(["SELL", item, min(qty, 12)])
        elif item == "CARROT" and price >= 45 and qty >= 8:
            sell_actions.append(["SELL", item, min(qty, 12)])
        elif item in {"TOMATO", "STRAWBERRY", "MELON"} and price >= 110 and qty >= 6:
            sell_actions.append(["SELL", item, min(qty, 8)])

    return sell_actions


def agent(obs):
    player = obs["player"]
    me = obs["farms"][player]
    private = obs["private"]
    fx, fy = me["farmer"]
    tile = me["tiles"][fy][fx]
    market = []
    day = obs["day"]
    prices = obs.get("market", {}).get("prices", {})

    if should_hire(me, day):
        market.append(["HIRE"])

    seed_crop = choose_seed_purchase(private, me["money"], day)
    if seed_crop is not None:
        market.append(["BUY_SEED", seed_crop, 1])

    for action in sell_surplus(private, prices):
        market.append(action)

    if tile is not None and is_plant(tile):
        if tile.get("yield_units", 0) > 0:
            return {"farmer": ["HARVEST"], "hands": [], "market": market}
        if not tile.get("watered_today", False):
            return {"farmer": ["WATER"], "hands": [], "market": market}

    if tile is not None and is_weed(tile):
        return {"farmer": ["DIG"], "hands": [], "market": market}

    if tile is None:
        crop = choose_crop(private, day, me["money"])
        if private["seeds"].get(crop, 0) > 0:
            return {"farmer": ["PLANT", crop], "hands": [], "market": market}

    target_x, target_y = find_target_tile(me)
    if (target_x, target_y) != (fx, fy):
        move = nearest_move_toward(me, target_x, target_y)
        if move is not None:
            return {"farmer": [move], "hands": [], "market": market}

    return {"farmer": ["PASS"], "hands": [], "market": market}


if __name__ == "__main__":
    from kaggle_environments import make
    env = make("kaggriculture", configuration={"episodeSteps": 720}, debug=True)
    env.run([agent, "random"])
    final = env.steps[-1]
    for i, s in enumerate(final):
        print(f"Player {i}: reward={s.reward}, status={s.status}")
