from collections import deque

# Simple animal-focused baseline: hire exactly 1 extra hand (flat, cheap),
# grow just enough wheat (farmer's job) for feed + a small cash cushion,
# buy 1 goose (cheapest animal, fastest ramp) as soon as affordable, build a
# coop, and have the hand place/feed/care/harvest it -- expanding to a
# second goose once cash allows. No land, no fertilizer, no crops besides
# wheat.

DIRS = [(0, -1, "NORTH"), (0, 1, "SOUTH"), (1, 0, "EAST"), (-1, 0, "WEST")]

WHEAT_SEED_COST = 10
WHEAT_FIRST_YIELD_DAY = 2  # engine: CROPS["WHEAT"]["first_yield_day"]
WHEAT_SEED_STOCK_TARGET = 6

GOOSE_COST = 300  # engine: ANIMALS["GOOSE"]["cost"], structure "COOP"
CASH_RESERVE = 150  # never buy a goose if it would leave less than this


def is_plant(tile):
    return isinstance(tile, dict) and tile.get("kind") == "PLANT"


def is_weed(tile):
    return isinstance(tile, dict) and tile.get("kind") == "WEED"


def is_coop(tile):
    return isinstance(tile, dict) and tile.get("kind") == "COOP"


def step_toward(pos, target):
    fx, fy = pos
    tx, ty = target
    dx, dy = tx - fx, ty - fy
    if dx == 0 and dy == 0:
        return None
    if abs(dx) >= abs(dy) and dx != 0:
        return "EAST" if dx > 0 else "WEST"
    return "SOUTH" if dy > 0 else "NORTH"


def bfs_find(board, start, predicate, reserved):
    w, h = len(board[0]), len(board)
    seen = {start}
    q = deque([start])
    while q:
        x, y = q.popleft()
        if (x, y) != start and (x, y) not in reserved and predicate(board[y][x]):
            return (x, y)
        for dx, dy, _ in DIRS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    return None


def shed_target(board_size):
    half = board_size // 2
    return (half - 1, half - 1)


def is_shed_adjacent(pos, board_size):
    half = board_size // 2
    return tuple(pos) in {(half - 1, half - 1), (half, half - 1), (half - 1, half), (half, half)}


def count_geese(board):
    return sum(1 for row in board for t in row if isinstance(t, dict) and t.get("animal") == "GOOSE")


def count_coops(board):
    return sum(1 for row in board for t in row if is_coop(t))


def wheat_action(pos, board, day, seeds, reserved):
    """Farmer's job: keep a wheat field going for feed + a little cash."""
    x, y = pos
    tile = board[y][x]

    if is_plant(tile):
        age = day - tile["planted_day"]
        if tile.get("yield_units", 0) > 0 and age >= WHEAT_FIRST_YIELD_DAY:
            return ["HARVEST"]
        if not tile.get("watered_today", False):
            return ["WATER"]
    elif is_weed(tile):
        return ["DIG"]
    elif tile is None and seeds.get("WHEAT", 0) > 0:
        return ["PLANT", "WHEAT"]

    def predicate(t):
        if is_weed(t):
            return True
        if is_plant(t):
            age = day - t["planted_day"]
            if t.get("yield_units", 0) > 0 and age >= WHEAT_FIRST_YIELD_DAY:
                return True
            return not t.get("watered_today", False)
        if t is None:
            return seeds.get("WHEAT", 0) > 0
        return False

    target = bfs_find(board, (x, y), predicate, reserved)
    if target:
        reserved.add(target)
        move = step_toward((x, y), target)
        if move:
            return [move]
    return ["PASS"]


def ranch_action(pos, board, private, inv, target_geese, reserved, board_size):
    """Hand's job: build coop(s), place/feed/care/harvest geese."""
    x, y = pos
    tile = board[y][x]

    if isinstance(tile, dict) and "animal" in tile:
        if not tile.get("fed_today") and inv.get("WHEAT", 0) > 0:
            return ["FEED"]
        if tile.get("yield_units", 0) > 0:
            return ["HARVEST"]
        if not tile.get("cared_today"):
            return ["CARE"]

    if is_coop(tile) and "animal" not in tile and inv.get("GOOSE", 0) > 0:
        return ["PLACE", "GOOSE"]

    if tile is None and count_coops(board) < target_geese:
        return ["BUILD_COOP"]

    unfed = any(
        isinstance(t, dict) and "animal" in t and not t.get("fed_today")
        for row in board for t in row
    )
    if unfed and inv.get("WHEAT", 0) == 0 and private["shed"].get("WHEAT", 0) > 0:
        if is_shed_adjacent(pos, board_size):
            return ["PICKUP", "WHEAT", 1]
        move = step_toward(pos, shed_target(board_size))
        if move:
            return [move]

    need_goose = (
        count_geese(board) < target_geese
        and private["shed"].get("GOOSE", 0) > 0
        and inv.get("GOOSE", 0) == 0
    )
    if need_goose:
        if is_shed_adjacent(pos, board_size):
            return ["PICKUP", "GOOSE", 1]
        move = step_toward(pos, shed_target(board_size))
        if move:
            return [move]

    def predicate(t):
        if isinstance(t, dict) and "animal" in t:
            return (
                (not t.get("fed_today") and inv.get("WHEAT", 0) > 0)
                or t.get("yield_units", 0) > 0
                or not t.get("cared_today")
            )
        if is_coop(t) and "animal" not in t:
            return inv.get("GOOSE", 0) > 0
        if t is None:
            return count_coops(board) < target_geese
        return False

    target = bfs_find(board, (x, y), predicate, reserved)
    if target:
        reserved.add(target)
        move = step_toward((x, y), target)
        if move:
            return [move]
    return ["PASS"]


def agent(obs):
    player = obs["player"]
    me = obs["farms"][player]
    private = obs["private"]
    board = me["tiles"]
    board_size = len(board)
    day = obs["day"]
    money = me["money"]
    prices = obs.get("market", {}).get("prices", {})
    shed = private.get("shed", {})
    seeds = private.get("seeds", {})
    inventories = private.get("inventories", [{}])

    market = []

    # Hire exactly one flat-cost extra hand for the day (fib(0) * mult = cheap).
    if me.get("hires_today", 0) < 1:
        market.append(["HIRE"])

    placed_geese = count_geese(board)
    # Count every goose we've paid for: placed, sitting in the shed, or
    # currently in transit in a unit's inventory (picked up, not yet placed) --
    # otherwise a goose mid-carry looks "not owned" and triggers a duplicate buy.
    in_transit_geese = sum(inv.get("GOOSE", 0) for inv in inventories)
    owned_geese = placed_geese + shed.get("GOOSE", 0) + in_transit_geese
    target_geese = 2 if owned_geese >= 1 else 1

    # Don't buy a goose until we actually have wheat on hand to feed it --
    # otherwise the first goose starves before our first wheat harvest lands.
    feed_on_hand = shed.get("WHEAT", 0) + sum(inv.get("WHEAT", 0) for inv in inventories)
    if owned_geese < target_geese and feed_on_hand >= 4 and money - GOOSE_COST >= CASH_RESERVE:
        market.append(["BUY_ANIMAL", "GOOSE", 1])

    if seeds.get("WHEAT", 0) < WHEAT_SEED_STOCK_TARGET and money >= WHEAT_SEED_COST:
        market.append(["BUY_SEED", "WHEAT", 1])

    # Sell wheat only above a feed reserve; sell eggs whenever there's a stack.
    wheat_qty = shed.get("WHEAT", 0)
    feed_reserve = max(2, placed_geese * 3)
    sellable = wheat_qty - feed_reserve
    if sellable >= 8 and prices.get("WHEAT", 25) >= 20:
        market.append(["SELL", "WHEAT", min(sellable, 12)])

    egg_qty = shed.get("EGG", 0)
    if egg_qty >= 4 and prices.get("EGG", 50) >= 35:
        market.append(["SELL", "EGG", min(egg_qty, 10)])

    market = market[:10]

    reserved = set()
    farmer_action = wheat_action(tuple(me["farmer"]), board, day, seeds, reserved)

    hands_actions = []
    for h_idx, hand_pos in enumerate(me.get("hands", [])):
        inv = inventories[h_idx + 1] if h_idx + 1 < len(inventories) else {}
        action = ranch_action(tuple(hand_pos), board, private, inv, target_geese, reserved, board_size)
        hands_actions.append(action)

    return {"farmer": farmer_action, "hands": hands_actions, "market": market}


if __name__ == "__main__":
    from kaggle_environments import make
    env = make("kaggriculture", configuration={"episodeSteps": 720}, debug=True)
    env.run([agent, "random"])
    final = env.steps[-1]
    for i, s in enumerate(final):
        print(f"Player {i}: reward={s.reward}, status={s.status}")
