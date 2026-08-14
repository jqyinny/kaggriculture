from collections import deque

DIRS = [(0, -1, "NORTH"), (0, 1, "SOUTH"), (1, 0, "EAST"), (-1, 0, "WEST")]
DEBUG = False

# -----------------------------
# Game data (verified against the shipped engine, see research_economics.py)
# -----------------------------
CROPS_INFO = {
    "WHEAT":  {"seed_cost": 10, "first_yield_day": 2, "ongoing": False},
    "CARROT": {"seed_cost": 20, "first_yield_day": 2, "ongoing": False},
    "MELON":  {"seed_cost": 80, "first_yield_day": 10, "ongoing": False},
}
ANIMALS_INFO = {
    "COW":   {"seed_cost": 400, "structure": "PASTURE", "product": "MILK", "first_yield_day": 8},
    "SHEEP": {"seed_cost": 500, "structure": "PASTURE", "product": "WOOL", "first_yield_day": 6},
    "GOOSE": {"seed_cost": 300, "structure": "COOP", "product": "EGG", "first_yield_day": 4},
}
SEASON_LENGTH = 30
# Fertilizer is never worth buying under current base prices: wheat/carrot's
# real yield bump is too cheap to clear the $100 cost, and melon/tomato/
# strawberry get literally zero benefit (harvest-day gating / hard yield
# caps). See research_economics.py section 3b. So it's simply never used.

# Net $/day ranking from research_economics.py: cared sheep (~$264) and cared
# cow (~$235) dwarf every crop (melon, the best crop, is ~$142/day) because
# the banked CARE bonus compounds over the whole interval between production
# ticks. Animals are the primary profit driver here; crops mainly fund the
# early game and keep a wheat feed supply flowing.
BASE_PRICE = {"WHEAT": 25, "CARROT": 35, "TOMATO": 60, "STRAWBERRY": 120, "MELON": 250,
               "EGG": 50, "MILK": 160, "WOOL": 200, "FERTILIZER": 100}

# Sell rules from research_economics.py's sell-point analysis: wheat/egg have
# shallow glut curves and absorb big batches; carrot/melon/wool are moderate;
# milk/tomato/strawberry crash hard on even modest dumps, so sell small and
# often. min_frac gates on how depressed the live price is vs base.
SELL_RULES = {
    "WHEAT":      {"min_frac": 0.75, "batch": 50, "min_qty": 15},
    "EGG":        {"min_frac": 0.75, "batch": 50, "min_qty": 10},
    "CARROT":     {"min_frac": 0.80, "batch": 25, "min_qty": 10},
    "MELON":      {"min_frac": 0.85, "batch": 15, "min_qty": 3},
    "WOOL":       {"min_frac": 0.85, "batch": 10, "min_qty": 2},
    "MILK":       {"min_frac": 0.85, "batch": 8,  "min_qty": 2},
    "TOMATO":     {"min_frac": 0.85, "batch": 8,  "min_qty": 2},
    "STRAWBERRY": {"min_frac": 0.85, "batch": 6,  "min_qty": 2},
    # We never fertilize, so any FERTILIZER in the shed only comes from free
    # COLLECT_FERTILIZER off animals -- just cash it in.
    "FERTILIZER": {"min_frac": 0.50, "batch": 20, "min_qty": 5},
}
LAND_PRICES = [1000, 2000, 4000]
CASH_RESERVE = 200   # never spend on capital (land/animals) below this cushion
# Swept 0-900: every value from 0-200 gave bit-for-bit identical results
# (the reserve never actually bound below there against the opponents/seeds
# tested), while 300+ started costing real money by delaying animal
# purchases -- 500 was pure friction with no offsetting benefit. Picked 200
# for a small margin over 0 rather than the literal minimum, on no stronger
# basis than "why not," since 0-200 were indistinguishable in testing.
SEED_RESERVE = 150   # never buy a seed below this cushion (seeds are a multi-day bet)
# Swept 0-300 too: unlike CASH_RESERVE this one is NOT free friction -- 0 is
# a disaster (-35 to -40%, the exact reinvest-every-dollar-into-seeds death
# spiral this constant was added to prevent) and 150 was the best or
# tied-best value across every opponent tested, clearly better than both
# lower (50, 100) and higher (200, 300) values. Already at a real optimum;
# leave it alone.

# Town shops (see engine SHOPS table). Each unlocked instance drains its listed
# products from the *shared* market inventory every few turns, which pushes
# those items' prices up over time (single-product shops drain 2x). Instances
# stack (same shop can unlock repeatedly) and never expire, so more instances
# of a shop = more sustained upward price pressure on its products.
SHOPS = {
    "BAKERY":         ["EGG", "WHEAT"],
    "PIZZA_SHOP":     ["MILK", "TOMATO", "WHEAT"],
    "BRUNCH_SPOT":    ["EGG", "WHEAT", "STRAWBERRY"],
    "YARN_STORE":     ["WOOL"],
    "ICE_CREAM_SHOP": ["STRAWBERRY", "MILK", "WHEAT"],
    "PET_CAFE":       ["CARROT"],
    "SMOOTHIE_SHOP":  ["STRAWBERRY", "MILK"],
    "FARMERS_MARKET": ["WHEAT", "CARROT", "TOMATO", "STRAWBERRY"],
}


def is_plant(tile):
    return isinstance(tile, dict) and tile.get("kind") == "PLANT"


def is_weed(tile):
    return isinstance(tile, dict) and tile.get("kind") == "WEED"


def is_structure(tile):
    return isinstance(tile, dict) and tile.get("kind") in ("COOP", "PASTURE")


# -----------------------------
# Movement helpers
# -----------------------------

def step_toward(pos, target):
    fx, fy = pos
    tx, ty = target
    dx, dy = tx - fx, ty - fy
    if dx == 0 and dy == 0:
        return None
    if abs(dx) >= abs(dy) and dx != 0:
        return "EAST" if dx > 0 else "WEST"
    return "SOUTH" if dy > 0 else "NORTH"


def manhattan(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def global_assign(candidates_by_unit, reserved):
    """candidates_by_unit: dict idx -> {"pos": (x, y), "targets": [(x, y), ...]}.
    Greedy shortest-effective-distance-first matching across ALL units and
    targets simultaneously. Each unit independently picking its own nearest
    target (the previous design) is biased by processing order -- unit 1
    could grab a merely-okay target while unit 3 was standing right next to
    it. This instead builds every (unit, target) edge, sorts by distance
    once, and greedily commits the globally shortest edges first, which
    approximates the optimal assignment without a full Hungarian-algorithm
    implementation.

    Effective distance also adds a light lookahead term toward each
    candidate's nearest OTHER pending target, nudging a unit toward whichever
    task keeps it close to the rest of the work rather than off in a corner.
    That's a cheap stand-in for real route/tour planning: a stateless
    per-call agent can't commit to a multi-stop plan across turns, but this
    at least avoids picking a target that immediately strands the unit far
    from everything else still needing attention."""
    all_targets = set()
    for info in candidates_by_unit.values():
        all_targets.update(info["targets"])

    edges = []
    for idx, info in candidates_by_unit.items():
        pos = info["pos"]
        for t in info["targets"]:
            if t in reserved:
                continue
            others = all_targets - {t}
            lookahead = min((manhattan(t, o) for o in others), default=0)
            score = manhattan(pos, t) + 0.5 * lookahead
            edges.append((score, idx, t))
    edges.sort(key=lambda e: e[0])

    assigned = {}
    used = set()
    for _, idx, t in edges:
        if idx in assigned or t in used:
            continue
        assigned[idx] = t
        used.add(t)
    return assigned


def shed_target(board_size):
    half = board_size // 2
    return (half - 1, half - 1)


def is_shed_adjacent(pos, board_size):
    half = board_size // 2
    return tuple(pos) in {(half - 1, half - 1), (half, half - 1), (half - 1, half), (half, half)}


# -----------------------------
# Crop role: plant / water / harvest / weed a tile, no fertilizer
# -----------------------------

def crop_immediate_action(tile, day, seeds_left, chosen_crop):
    """Action for standing on this tile right now, or None. `seeds_left` is a
    shared, mutable per-turn budget (decremented on a granted PLANT) so
    multiple units landing on different empty tiles in the same turn can't
    jointly request more PLANTs than seeds actually exist -- the engine
    drops ALL PLANT requests for a crop this turn if total demand exceeds
    supply, so over-committing wastes every unit's turn, not just the
    excess one."""
    if is_plant(tile):
        info = CROPS_INFO.get(tile["crop"])
        age = day - tile["planted_day"]
        if tile.get("yield_units", 0) > 0 and info and age >= info["first_yield_day"]:
            return ["HARVEST"]
        if not tile.get("watered_today", False):
            return ["WATER"]
        return None
    if is_weed(tile):
        return ["DIG"]
    if tile is None and chosen_crop and seeds_left.get(chosen_crop, 0) > 0:
        seeds_left[chosen_crop] -= 1
        return ["PLANT", chosen_crop]
    return None


def crop_candidate_tiles(board, day, chosen_crop):
    """Tiles worth walking toward: unwatered/harvest-ready plants, weeds,
    and (if we have a crop to plant) empty tiles."""
    candidates = []
    for y, row in enumerate(board):
        for x, t in enumerate(row):
            if is_weed(t):
                candidates.append((x, y))
            elif is_plant(t):
                info = CROPS_INFO.get(t["crop"])
                age = day - t["planted_day"]
                if t.get("yield_units", 0) > 0 and info and age >= info["first_yield_day"]:
                    candidates.append((x, y))
                elif not t.get("watered_today", False):
                    candidates.append((x, y))
            elif t is None and chosen_crop:
                candidates.append((x, y))
    return candidates


def crop_batch_actions(unit_items, board, day, seeds_left, chosen_crop, reserved):
    """unit_items: list of (idx, pos). Returns dict idx -> action."""
    actions = {}
    remaining = []
    for idx, pos in unit_items:
        x, y = pos
        imm = crop_immediate_action(board[y][x], day, seeds_left, chosen_crop)
        if imm:
            actions[idx] = imm
        else:
            remaining.append((idx, pos))

    if not remaining:
        return actions

    # Stage: a MELON that already missed a watering today dies tonight if
    # missed again, wasting the $80 seed and up to 10-13 days of prior
    # watering it took to get this far -- melon has by far the longest daily-
    # watering exposure window of any crop, and was empirically where most
    # crop losses happened (death-before-harvest rate was ~60% before this
    # fix). Globally assign these ahead of routine weeds/harvest/new-
    # planting, same priority fix as the ranch side's unfed-animal stage --
    # otherwise a purely nearest-distance assignment can leave an at-risk
    # tile unvisited while units service closer but less valuable work.
    # Deliberately MELON-only, not all crops: A/B'd both -- extending this
    # same urgency treatment to wheat/carrot was a net loss (6/6 opponents
    # worse, up to -6.8%) despite also cutting their (much smaller) death
    # rate, because wheat's total rescue value (~$87) rarely justifies
    # pulling a unit off higher-value work, and its exposure window is short
    # (2-4 days) anyway. Restricting to melon alone was a clear win instead
    # (5/6 opponents better, up to +14%, one roughly flat).
    urgent_tiles = [
        (x, y) for y, row in enumerate(board) for x, t in enumerate(row)
        if is_plant(t) and t.get("crop") == "MELON"
        and not t.get("watered_today", False) and t.get("consecutive_unwatered", 0) >= 1
    ]
    if urgent_tiles:
        assigned = global_assign(
            {idx: {"pos": pos, "targets": [t for t in urgent_tiles if t != pos]} for idx, pos in remaining},
            reserved,
        )
        for idx, target in assigned.items():
            reserved.add(target)
            pos = next(p for i, p in remaining if i == idx)
            move = step_toward(pos, target)
            actions[idx] = [move] if move else ["PASS"]
        remaining = [(idx, pos) for idx, pos in remaining if idx not in assigned]
    if not remaining:
        return actions

    candidates = crop_candidate_tiles(board, day, chosen_crop)
    candidates_by_unit = {
        idx: {"pos": pos, "targets": [c for c in candidates if c != pos]}
        for idx, pos in remaining
    }
    assigned = global_assign(candidates_by_unit, reserved)
    for idx, pos in remaining:
        target = assigned.get(idx)
        if target:
            reserved.add(target)
            move = step_toward(pos, target)
            actions[idx] = [move] if move else ["PASS"]
        else:
            actions[idx] = ["PASS"]
    return actions


def seed_targets(day, wheat_buffer):
    if day < 8:
        return {"WHEAT": wheat_buffer, "CARROT": 4, "MELON": 1}
    return {"WHEAT": wheat_buffer, "CARROT": 2, "MELON": 3}


def crop_plantable(crop, day):
    # Same class of bug as the animal-runway gate: a crop planted too late
    # to reach first_yield_day before the season ends is a pure write-off --
    # verified empirically, melon (first_yield_day=10) was still being
    # bought and planted on day 29, guaranteed to never be harvested.
    return day + CROPS_INFO[crop]["first_yield_day"] + 1 < SEASON_LENGTH


def choose_seed_purchase(seeds, money, day, feed_need):
    # Gated by the same cash reserve as animals/land: an unplanted seed is a
    # 10-day-payoff bet (melon) that shouldn't be made with money that's
    # needed to keep hands hired and animals fed *right now*. Without this,
    # every incoming dollar gets reinvested into more seeds immediately and
    # the farm never accumulates working capital (verified empirically --
    # it loses to a naive single-tile melon strategy that paces itself).
    #
    # Tried also capping total concurrently-growing (unharvested) melon
    # tiles, reasoning that with only 1-3 crop units able to visit ~30
    # simultaneous melons a day, some are guaranteed to be missed regardless
    # of prioritization. Empirically backfires: A/B'd caps of 4/6/10 against
    # uncapped, all 6 opponents -- tighter caps (4, 6) were clearly worse,
    # and even the loosest (10) was never a clear win over uncapped. Melon's
    # raw value is high enough that even a ~30-40% death rate still nets a
    # better expected return per crop-unit-turn than the guaranteed-but-tiny
    # wheat payout a cap forces units into instead. The lever that actually
    # helped was cutting the death rate (the watering-priority fix above),
    # not cutting volume.
    wheat_buffer = feed_need * 4 + 6
    targets = seed_targets(day, wheat_buffer)
    for crop in ["WHEAT", "MELON", "CARROT"]:
        if not crop_plantable(crop, day):
            continue
        cost = CROPS_INFO[crop]["seed_cost"]
        if seeds.get(crop, 0) < targets.get(crop, 0) and money - cost >= SEED_RESERVE:
            return crop
    return None


def choose_crop(seeds, day):
    for crop in ["MELON", "WHEAT", "CARROT"]:
        if seeds.get(crop, 0) > 0 and crop_plantable(crop, day):
            return crop
    return None


# -----------------------------
# Ranch role: build structures, place/feed/care/harvest animals
# -----------------------------


def animal_targets(day):
    # Day-based, NOT money-reactive: targets must stay stable while cash
    # dips after a purchase, or they thrash (buy X, cash dips, target drops,
    # cash recovers, re-add X, ...). Affordability is a separate gate in
    # choose_animal_purchase(); this just says what we're building toward.
    # No hard cap on herd size other than land/labor/cash -- at ~$235-264
    # net $/day per cared animal against a trivial feed cost, more is better
    # as long as there's cash and hands to run them, so ramp aggressively.
    if day > 24:
        return {"SHEEP": 0, "COW": 0}
    if day >= 20:
        return {"SHEEP": 6, "COW": 6}
    if day >= 14:
        return {"SHEEP": 4, "COW": 4}
    if day >= 8:
        return {"SHEEP": 2, "COW": 2}
    return {"SHEEP": 1, "COW": 1}


def count_placed(board, structure, species=None):
    n = 0
    for row in board:
        for t in row:
            if isinstance(t, dict) and t.get("kind") == structure:
                if species is None or t.get("animal") == species:
                    n += 1
    return n


def count_empty_structures(board, structure):
    return count_placed(board, structure) - sum(
        1 for row in board for t in row
        if isinstance(t, dict) and t.get("kind") == structure and "animal" in t
    )


def structure_build_needed(board, private, targets):
    deficits = {"COOP": 0, "PASTURE": 0}
    for species, info in ANIMALS_INFO.items():
        target = targets.get(species, 0)
        placed = count_placed(board, info["structure"], species)
        deficits[info["structure"]] += max(0, target - placed)
    empty = {k: count_empty_structures(board, k) for k in deficits}
    return {k: max(0, deficits[k] - empty[k]) for k in deficits}


def find_build_sites(board, structure_kind, board_size, reserved, limit):
    """Up to `limit` empty tiles near the existing cluster of `structure_kind`
    (BFS outward from existing structures of that kind, or a shed anchor for
    the very first one), so new pastures/coops cluster together instead of
    scattering wherever a hand happens to be standing when it decides to
    build, and multiple hands building at once get distinct nearby sites
    instead of piling onto the single closest tile. Shrinks rancher travel
    radius a lot once the herd grows -- verified empirically that ~46% of
    unit-turns were pure movement, worsening as land/herd size grew, with no
    prior mechanism keeping animal structures near each other."""
    seeds = [
        (x, y) for y, row in enumerate(board) for x, t in enumerate(row)
        if isinstance(t, dict) and t.get("kind") == structure_kind
    ]
    if not seeds:
        half = board_size // 2
        seeds = [(half - 1, half - 1)]
    seen = set(seeds)
    q = deque(seeds)
    found = []
    while q and len(found) < max(1, limit):
        x, y = q.popleft()
        tile = board[y][x]
        if (x, y) not in seeds and tile is None and (x, y) not in reserved:
            found.append((x, y))
        for dx, dy, _ in DIRS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < board_size and 0 <= ny < board_size and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    return found


def species_needing_pickup(board, private, targets):
    for species, info in ANIMALS_INFO.items():
        target = targets.get(species, 0)
        placed = count_placed(board, info["structure"], species)
        if placed < target and private["shed"].get(species, 0) > 0:
            return species
    return None


def animal_immediate_action(tile, inv):
    if isinstance(tile, dict) and "animal" in tile:
        if not tile.get("fed_today") and inv.get("WHEAT", 0) > 0:
            return ["FEED"]
        if tile.get("yield_units", 0) > 0:
            return ["HARVEST"]
        if tile.get("fertilizer_available"):
            return ["COLLECT_FERTILIZER"]
        if not tile.get("cared_today"):
            return ["CARE"]
    return None


def count_unfed_animals(board):
    return sum(
        1 for row in board for t in row
        if isinstance(t, dict) and "animal" in t and not t.get("fed_today")
    )


def count_urgent_unfed_animals(board):
    """Animals that will escape tonight if not fed (already missed yesterday)."""
    return sum(
        1 for row in board for t in row
        if isinstance(t, dict) and "animal" in t and not t.get("fed_today") and t.get("consecutive_unfed", 0) >= 1
    )


def ranch_batch_actions(unit_items, board, private, targets, board_size, reserved):
    """unit_items: list of (idx, pos, inv). Returns dict idx -> action.

    Staged like the old per-unit version (immediate action > urgent feed >
    fetch cargo > everything else), but each movement stage now assigns ALL
    still-undecided units in that stage at once via global_assign() instead
    of each unit independently walking to its own nearest match in a fixed
    farmer-then-hands order."""
    actions = {}
    remaining = []
    for idx, pos, inv in unit_items:
        x, y = pos
        tile = board[y][x]
        imm = animal_immediate_action(tile, inv)
        if imm:
            actions[idx] = imm
            continue
        if is_structure(tile) and "animal" not in tile:
            placed_species = next(
                (sp for sp, info in ANIMALS_INFO.items()
                 if info["structure"] == tile["kind"] and inv.get(sp, 0) > 0),
                None,
            )
            if placed_species:
                actions[idx] = ["PLACE", placed_species]
                continue
        build_needed = structure_build_needed(board, private, targets)
        build_kind = "PASTURE" if build_needed.get("PASTURE", 0) > 0 else (
            "COOP" if build_needed.get("COOP", 0) > 0 else None)
        if tile is None and build_kind:
            actions[idx] = [f"BUILD_{build_kind}"]
            continue
        remaining.append((idx, pos, inv))

    if not remaining:
        return actions

    # Stage: fetch wheat. Single destination (the shed), so no cross-unit
    # coordination is needed here -- just a per-unit inventory/position check.
    unfed = count_unfed_animals(board)
    still = []
    for idx, pos, inv in remaining:
        if unfed > 0 and inv.get("WHEAT", 0) == 0 and private["shed"].get("WHEAT", 0) > 0:
            # Grab just enough for today's remaining feeds, not the whole
            # shed -- hoarding it in inventory here only starves the crop
            # sale of stock and forces wasteful market rebuys.
            if is_shed_adjacent(pos, board_size):
                actions[idx] = ["PICKUP", "WHEAT", min(unfed, private["shed"]["WHEAT"])]
            else:
                move = step_toward(pos, shed_target(board_size))
                actions[idx] = [move] if move else ["PASS"]
            continue
        still.append((idx, pos, inv))
    remaining = still
    if not remaining:
        return actions

    # Stage: feeding an unfed animal is urgent (2 consecutive missed days =
    # it escapes, losing the $300-500 seed cost outright) -- globally assign
    # every wheat-carrying unit to the nearest unfed animal ahead of any
    # other ranch task, so units don't independently pile onto the same
    # nearby animal while a farther one goes unvisited and escapes (verified
    # empirically: herd size was dropping day over day before this).
    carrying = [(idx, pos) for idx, pos, inv in remaining if inv.get("WHEAT", 0) > 0]
    if carrying:
        unfed_tiles = [
            (x, y) for y, row in enumerate(board) for x, t in enumerate(row)
            if isinstance(t, dict) and "animal" in t and not t.get("fed_today")
        ]
        assigned = global_assign(
            {idx: {"pos": pos, "targets": [t for t in unfed_tiles if t != pos]} for idx, pos in carrying},
            reserved,
        )
        for idx, target in assigned.items():
            reserved.add(target)
            pos = next(p for i, p in carrying if i == idx)
            move = step_toward(pos, target)
            actions[idx] = [move] if move else ["PASS"]
        remaining = [(idx, pos, inv) for idx, pos, inv in remaining if idx not in assigned]
    if not remaining:
        return actions

    # Stage: fetch a purchased-but-unplaced animal. Single destination again.
    still = []
    for idx, pos, inv in remaining:
        need_species = species_needing_pickup(board, private, targets)
        if need_species and inv.get(need_species, 0) == 0:
            if is_shed_adjacent(pos, board_size):
                actions[idx] = ["PICKUP", need_species, 1]
            else:
                move = step_toward(pos, shed_target(board_size))
                actions[idx] = [move] if move else ["PASS"]
            continue
        still.append((idx, pos, inv))
    remaining = still
    if not remaining:
        return actions

    # Stage: everything else, assigned globally in one combined match --
    # harvest/care/collect-ready animals (open to any unit), clustered build
    # sites (open to any unit), and empty structures matching cargo a unit
    # is already carrying (restricted to that unit, so it delivers its
    # animal rather than getting pulled into harvest/care busywork instead).
    build_needed = structure_build_needed(board, private, targets)
    build_kind = "PASTURE" if build_needed.get("PASTURE", 0) > 0 else (
        "COOP" if build_needed.get("COOP", 0) > 0 else None)
    universal_ready = [
        (x, y) for y, row in enumerate(board) for x, t in enumerate(row)
        if isinstance(t, dict) and "animal" in t and animal_immediate_action(t, {}) is not None
    ]
    build_sites = find_build_sites(board, build_kind, board_size, reserved, len(remaining)) if build_kind else []

    candidates_by_unit = {}
    for idx, pos, inv in remaining:
        carried_species = [sp for sp in ANIMALS_INFO if inv.get(sp, 0) > 0]
        if carried_species:
            carried_structures = {ANIMALS_INFO[sp]["structure"] for sp in carried_species}
            place_targets = [
                (x, y) for y, row in enumerate(board) for x, t in enumerate(row)
                if isinstance(t, dict) and "animal" not in t and t.get("kind") in carried_structures
            ]
            targets_here = place_targets or build_sites
        else:
            targets_here = universal_ready + build_sites
        candidates_by_unit[idx] = {"pos": pos, "targets": [t for t in targets_here if t != pos]}

    assigned = global_assign(candidates_by_unit, reserved)
    for idx, pos, inv in remaining:
        target = assigned.get(idx)
        if target:
            reserved.add(target)
            move = step_toward(pos, target)
            actions[idx] = [move] if move else ["PASS"]
        else:
            actions[idx] = ["PASS"]
    return actions


def choose_animal_purchase(board, private, targets, money, day):
    for species, info in ANIMALS_INFO.items():
        target = targets.get(species, 0)
        owned = count_placed(board, info["structure"], species) + private["shed"].get(species, 0)
        # Must reach first_yield_day with real runway left to actually
        # produce, harvest, and sell -- a single day's margin barely covers
        # one harvest and won't recoup a $400-500 purchase.
        if day + info["first_yield_day"] + 3 >= SEASON_LENGTH:
            continue
        if owned < target and money - info["seed_cost"] >= CASH_RESERVE:
            return species
    return None


# -----------------------------
# Market: hiring, land, selling
# -----------------------------

def target_hand_count(money):
    # Tried forcing a floor of 2 hands even through the tight-cash early
    # game (hire cost is fib-scaled and resets daily, so an extra hand only
    # costs ~$1-2/day -- looked like free labor). Empirically it's a net
    # loss: A/B'd same-seed against 6 opponents, every single one came out
    # 6-16% worse. Root cause traced day-by-day -- it's not idleness (MOVE/
    # ACT/PASS ratios barely move) or shed overflow (shed never gets close
    # to cap). It's a cascading cash-flow delay: the extra unit's presence
    # during the days-2-9 tight-cash stretch subtly slows how fast money
    # crosses the CASH_RESERVE gate that unlocks the next animal purchase.
    # A one/two-day delay there compounds for the rest of the season (cared
    # sheep/cow nets ~$235-264/day), producing a visibly smaller herd by
    # day 14 and a widening gap by day 24. Labor isn't the early bottleneck
    # here, cash-reserve timing is -- so scale hands with money, don't force
    # them ahead of it.
    if money < 50:
        return 0
    if money < 800:
        return 1
    if money < 2000:
        return 2
    if money < 4000:
        return 3
    if money < 7000:
        return 4
    return 5


LAND_QUADRANT_CAP = 3  # NW (free) + NE + SW; skip the $4000 SE -- with a
# growing herd needing pasture tiles, 3 quadrants (75 tiles) is worth the
# $1000+$2000, but the 4th rarely earns back $4000 in the days remaining.


def choose_land_purchase(me, day, money):
    # Land only pays off if there's spare labor and cash to work it. Bought
    # too early it just competes with animals/seeds for the same scarce cash
    # and sits idle -- verified empirically (an early land buy left the farm
    # cash-poor through day 20+ in testing). Require a real cushion, but not
    # so late that we miss the window to actually use the extra tiles.
    unlocked = len(me.get("unlocked_quadrants", ["NW"]))
    if unlocked >= LAND_QUADRANT_CAP or day < 12 or day > 22:
        return False
    cost = LAND_PRICES[unlocked - 1]
    return money - cost >= CASH_RESERVE + 1500


def shop_demand(town):
    """Weighted count of unlocked shop instances demanding each product --
    higher means more sustained upward price pressure to expect ahead."""
    demand = {}
    for shop_name in town.get("unlocked_shops", []):
        products = SHOPS.get(shop_name, [])
        weight = 2 if len(products) == 1 else 1
        for item in products:
            demand[item] = demand.get(item, 0) + weight
    return demand


def sell_actions(shed, prices, day, wheat_feed_reserve=0, shop_pressure=None):
    shop_pressure = shop_pressure or {}
    actions = []
    endgame = day >= 27
    liquidate = day >= 29
    for item, rule in SELL_RULES.items():
        qty = shed.get(item, 0)
        if item == "WHEAT" and not liquidate:
            qty = max(0, qty - wheat_feed_reserve)
        if qty < rule["min_qty"] and not (liquidate and qty > 0):
            continue
        price = prices.get(item, BASE_PRICE[item])
        base = BASE_PRICE[item]
        threshold = base * rule["min_frac"] * (0.4 if endgame else 1.0)
        # Shops keep draining these items from the shared market, so price
        # should keep climbing while they're active -- worth holding out for
        # a better price rather than selling into the trend. Cap the hold so
        # we don't sit on inventory forever (and risk shed overflow), and
        # skip it entirely once we're liquidating for the season.
        pressure = shop_pressure.get(item, 0)
        if not endgame and pressure:
            threshold *= 1 + min(0.05 * pressure, 0.15)
        hoard_cap = rule["batch"] * 3
        overhoarded = qty >= hoard_cap
        if not liquidate and price < threshold and not overhoarded:
            continue
        batch = qty if liquidate else rule["batch"]
        actions.append(["SELL", item, min(qty, batch)])
    return actions


# -----------------------------
# Main agent
# -----------------------------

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

    targets = animal_targets(day)
    placed_animals = sum(count_placed(board, info["structure"], sp) for sp, info in ANIMALS_INFO.items())

    market = []

    if me.get("hires_today", 0) < target_hand_count(money):
        market.append(["HIRE"])

    if choose_land_purchase(me, day, money):
        market.append(["BUY_LAND"])

    animal_buy = choose_animal_purchase(board, private, targets, money, day)
    if animal_buy:
        market.append(["BUY_ANIMAL", animal_buy, 1])

    seed_buy = choose_seed_purchase(seeds, money, day, placed_animals)
    if seed_buy:
        market.append(["BUY_SEED", seed_buy, 1])

    # Feed comes from our own wheat (grown feed is ~$2.50/unit vs. ~$25+ bought,
    # see research_economics.py) -- sell_actions() reserves a buffer for it below.
    # Only fall back to the market if animals are truly about to escape tonight.
    urgent_unfed = count_urgent_unfed_animals(board)
    total_wheat_on_hand = shed.get("WHEAT", 0) + sum(inv.get("WHEAT", 0) for inv in inventories)
    if urgent_unfed > total_wheat_on_hand and money >= prices.get("WHEAT", 25) * urgent_unfed:
        market.append(["BUY_PRODUCT", "WHEAT", urgent_unfed - total_wheat_on_hand])

    wheat_feed_reserve = placed_animals * 4
    shop_pressure = shop_demand(obs.get("town", {}) or {})
    market.extend(sell_actions(shed, prices, day, wheat_feed_reserve, shop_pressure))
    market = market[:10]

    positions = [tuple(me["farmer"])] + [tuple(h) for h in me.get("hands", [])]
    num_units = len(positions)
    ranch_demand = sum(targets.values()) + placed_animals

    if num_units == 1:
        # Solo unit: no cross-unit coordination is possible, and locking it
        # into RANCH starves crop tending entirely -- verified empirically
        # (planted crops died as weeds while the lone farmer serviced one
        # animal). Default to CROP; the per-unit fallback below covers ranch
        # duty when there's nothing crop-side to do.
        roles = ["CROP"]
    elif ranch_demand <= 0:
        roles = ["CROP"] * num_units
    else:
        # One rancher covers a small herd; roughly every 3 more animals
        # (feed+care+harvest daily) needs another dedicated hand. Fixed
        # index order, not proximity-based: a proximity-based version was
        # tried (assign whichever units are currently closest to the animal
        # cluster) and made things *worse* -- verified empirically, it
        # recomputes every turn from current position, so units near the
        # role boundary flip CROP/RANCH turn to turn as relative distances
        # shift slightly, discarding whatever they were already walking
        # toward. A fixed split is stable within the day; global_assign()
        # below is what actually fixes misassigned tasks within a role.
        ranchers = min(num_units - 1, max(1, (ranch_demand + 2) // 3))
        roles = ["CROP"] * num_units
        for i in range(1, min(1 + ranchers, num_units)):
            roles[i] = "RANCH"

    chosen_crop = choose_crop(seeds, day)
    reserved = set()
    seeds_left = dict(seeds)

    crop_units = [(idx, positions[idx]) for idx in range(num_units) if roles[idx] == "CROP"]
    ranch_units = [
        (idx, positions[idx], inventories[idx] if idx < len(inventories) else {})
        for idx in range(num_units) if roles[idx] == "RANCH"
    ]

    action_by_idx = {}
    if crop_units:
        action_by_idx.update(crop_batch_actions(crop_units, board, day, seeds_left, chosen_crop, reserved))
    if ranch_units:
        action_by_idx.update(ranch_batch_actions(ranch_units, board, private, targets, board_size, reserved))

    # Per-unit fallback: a unit left with nothing to do in its assigned role
    # tries the other domain rather than sit idle. `seeds_left` is threaded
    # through so this can't grant a PLANT the main crop batch already spent
    # the last seed on.
    for idx in range(num_units):
        if action_by_idx.get(idx, ["PASS"]) != ["PASS"]:
            continue
        pos = positions[idx]
        inv = inventories[idx] if idx < len(inventories) else {}
        if roles[idx] == "CROP" and ranch_demand > 0:
            fallback = ranch_batch_actions([(idx, pos, inv)], board, private, targets, board_size, reserved)
        elif roles[idx] == "RANCH":
            fallback = crop_batch_actions([(idx, pos)], board, day, seeds_left, chosen_crop, reserved)
        else:
            fallback = {}
        if fallback.get(idx, ["PASS"]) != ["PASS"]:
            action_by_idx[idx] = fallback[idx]

    farmer_action = action_by_idx.get(0, ["PASS"])
    hands_actions = [action_by_idx.get(idx, ["PASS"]) for idx in range(1, num_units)]

    if DEBUG:
        print({
            "day": day, "money": money, "targets": targets, "placed_animals": placed_animals,
            "roles": roles, "market": market, "farmer": farmer_action, "hands": hands_actions,
        }, flush=True)

    return {"farmer": farmer_action, "hands": hands_actions, "market": market}


if __name__ == "__main__":
    from kaggle_environments import make
    env = make("kaggriculture", configuration={"episodeSteps": 720}, debug=True)
    env.run([agent, "random"])
    final = env.steps[-1]
    for i, s in enumerate(final):
        print(f"Player {i}: reward={s.reward}, status={s.status}")
