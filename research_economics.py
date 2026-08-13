#!/usr/bin/env python3
"""Economic research helper for Kaggriculture.

Answers two questions:

1. Sell points — how many units of a resource can be sold in one batch
   before the market price collapses, and roughly what price/inventory
   level should trigger a sale?
2. Strategy viability — net (not gross) $/day for each crop/animal once
   realistic batch-sell prices, seed costs, fertilizer, and feed costs are
   taken into account, instead of assuming every unit sells at base price.

This models the actual market price function from the rules (base + scarcity/
glut adjustment, unit-by-unit selling, $1 floor) so the sell-point numbers
are not just guesses. It is still a calculator, not a full game simulator —
it ignores movement/turn overhead, weeds, missed watering, and land/hand
costs (see the strategy notes printed at the end for those).
"""

from math import log, log10, sqrt

# -----------------------------
# Market price model
# -----------------------------
# price(inv) = base + sign * amp * f(|inv - I0|)
#   sign = +1 below I0 (scarcity -> price up), -1 above I0 (glut -> price down)
#   amp  = target * base / f(T)  (derived per side, not stored)
# Floored at $1, rounded to nearest dollar.

MARKET_PARAMS = {
    "WHEAT":      {"base": 25,  "I0": 10000, "T": 400, "below_func": "sqrt",   "below_target": 0.80, "above_func": "log",    "above_target": 0.20},
    "CARROT":     {"base": 35,  "I0": 10000, "T": 450, "below_func": "log",    "below_target": 0.20, "above_func": "sqrt",   "above_target": 0.70},
    "TOMATO":     {"base": 60,  "I0": 10000, "T": 200, "below_func": "linear", "below_target": 0.40, "above_func": "sqrt",   "above_target": 0.60},
    "STRAWBERRY": {"base": 120, "I0": 10000, "T": 100, "below_func": "sqrt",   "below_target": 0.70, "above_func": "linear", "above_target": 1.60},
    "MELON":      {"base": 250, "I0": 10000, "T": 300, "below_func": "log",    "below_target": 0.20, "above_func": "sq",     "above_target": 3.60},
    "EGG":        {"base": 50,  "I0": 10000, "T": 332, "below_func": "linear", "below_target": 0.40, "above_func": "log",    "above_target": 0.20},
    "MILK":       {"base": 160, "I0": 10000, "T": 122, "below_func": "sqrt",   "below_target": 0.60, "above_func": "linear", "above_target": 1.60},
    "WOOL":       {"base": 200, "I0": 10000, "T": 105, "below_func": "log",    "below_target": 0.20, "above_func": "sq",     "above_target": 3.20},
    "FERTILIZER": {"base": 100, "I0": 10000, "T": 200, "below_func": "linear", "below_target": 0.40, "above_func": "linear", "above_target": 0.40},
}

# Reference prices from the rules, used to sanity-check the model below.
REFERENCE_PRICES = {
    "WHEAT":      {"I0-T": 45,  "I0+T": 20, "I0+2T": 19},
    "CARROT":     {"I0-T": 42,  "I0+T": 10, "I0+2T": 1},
    "TOMATO":     {"I0-T": 84,  "I0+T": 24, "I0+2T": 9},
    "STRAWBERRY": {"I0-T": 204, "I0+T": 1,  "I0+2T": 1},
    "MELON":      {"I0-T": 300, "I0+T": 1,  "I0+2T": 1},
    "EGG":        {"I0-T": 70,  "I0+T": 40, "I0+2T": 39},
    "MILK":       {"I0-T": 256, "I0+T": 1,  "I0+2T": 1},
    "WOOL":       {"I0-T": 240, "I0+T": 1,  "I0+2T": 1},
    "FERTILIZER": {"I0-T": 140, "I0+T": 60, "I0+2T": 20},
}


def _f(func_name, x):
    if func_name == "linear":
        return x
    if func_name == "sq":
        return x * x
    if func_name == "sqrt":
        return sqrt(x)
    if func_name == "log":
        return log(1 + x)
    if func_name == "log10":
        return log10(1 + x)
    raise ValueError(f"unknown shape function: {func_name}")


def _amp(params, side):
    func = params[f"{side}_func"]
    target = params[f"{side}_target"]
    f_t = _f(func, params["T"])
    if f_t == 0:
        return 0.0
    return target * params["base"] / f_t


def price(resource, inv):
    """Sell/buy quote for `resource` at market inventory `inv`."""
    p = MARKET_PARAMS[resource]
    diff = inv - p["I0"]
    if diff == 0:
        raw = p["base"]
    elif diff < 0:
        raw = p["base"] + _amp(p, "below") * _f(p["below_func"], -diff)
    else:
        raw = p["base"] - _amp(p, "above") * _f(p["above_func"], diff)
    return max(1, round(raw))


def validate_price_model():
    """Check price() reproduces the P(I0-T)/P(I0+T)/P(I0+2T) reference table."""
    mismatches = []
    for resource, refs in REFERENCE_PRICES.items():
        t = MARKET_PARAMS[resource]["T"]
        i0 = MARKET_PARAMS[resource]["I0"]
        checks = [("I0-T", i0 - t), ("I0+T", i0 + t), ("I0+2T", i0 + 2 * t)]
        for label, inv in checks:
            got = price(resource, inv)
            want = refs[label]
            if abs(got - want) > 1:  # allow $1 for round-half ambiguity
                mismatches.append((resource, label, got, want))
    return mismatches


# -----------------------------
# Sell / buy simulation (unit-by-unit, matches the one-at-a-time order rule)
# -----------------------------
# ASSUMPTION: these simulate a solo seller against a resting market -- no
# opponent orders interleaved. In the real game the engine processes both
# players' orders "simultaneously, one unit at a time," so if the opponent is
# selling/buying the same resource in the same turn, inventory (and therefore
# price) moves faster than this predicts. Batch caps and sell-point numbers
# below are a reasonable *upper bound* on what you alone can safely dump; if
# the opponent is farming the same crop, the true safe batch size is smaller.

def simulate_sell(resource, qty, start_inv=None):
    """Sell qty units one at a time. Returns (total_revenue, unit_prices, end_inv).

    Price is quoted pre-sell each unit; if it has hit the $1 floor, the unit
    still sells but inventory does not grow (floor stays responsive).

    Solo-seller model -- see module-level assumption note above this section.
    """
    inv = MARKET_PARAMS[resource]["I0"] if start_inv is None else start_inv
    total = 0
    unit_prices = []
    for _ in range(qty):
        p = price(resource, inv)
        total += p
        unit_prices.append(p)
        if p > 1:
            inv += 1
    return total, unit_prices, inv


def simulate_buy(resource, qty, start_inv=None):
    """Buy qty units one at a time (in-game: WHEAT/FERTILIZER only)."""
    inv = MARKET_PARAMS[resource]["I0"] if start_inv is None else start_inv
    total = 0
    unit_prices = []
    for _ in range(qty):
        inv -= 1
        p = price(resource, inv)
        total += p
        unit_prices.append(p)
    return total, unit_prices, inv


def recommend_batch_cap(resource, min_marginal_fraction, max_qty=3000):
    """Largest batch (sold from a resting I0 market) before the marginal
    (last-unit) price drops below min_marginal_fraction * base. This is a
    practical 'don't dump more than this in one sale' cap -- an upper bound
    assuming no concurrent opponent selling (see module note above)."""
    base = MARKET_PARAMS[resource]["base"]
    threshold = base * min_marginal_fraction
    _, unit_prices, _ = simulate_sell(resource, max_qty)
    for i, p in enumerate(unit_prices):
        if p < threshold:
            return i
    return max_qty


def sell_point_report(resource, batch_sizes=(10, 25, 50, 100, 200, 400, 800)):
    base = MARKET_PARAMS[resource]["base"]
    rows = []
    for qty in batch_sizes:
        total, unit_prices, _ = simulate_sell(resource, qty)
        rows.append({
            "qty": qty,
            "avg_price": total / qty,
            "marginal_price": unit_prices[-1],
            "avg_pct_of_base": total / qty / base,
        })
    return rows


# -----------------------------
# Crop / animal economics (net of realistic sell price + costs)
# -----------------------------
# Verified directly against the shipped engine (kaggriculture.py):
#
# - One-time crops (WHEAT/CARROT/MELON) start at yield_units=1 on planting.
#   WATER adds +1/day (+2/day if fertilized_until_day >= day) during the
#   window [ceil(max_yield_day/2), max_yield_day], hard-capped at max_yield.
#   Wheat/carrot's window is too short to reach max_yield without the +2
#   bonus (peaks at 4/3 unfertilized vs the true cap of 6/4) -- fertilizer
#   genuinely raises their yield. Melon's window is long enough that it hits
#   its cap (6) at day 10 even unfertilized; fertilizer only gets there
#   faster (day 8), which is worthless because HARVEST is separately gated
#   on `day - planted_day >= first_yield_day` (10 for melon) -- so a
#   fertilized melon still can't be harvested before day 10. Fertilizing
#   melon buys literally nothing.
# - Ongoing crops (TOMATO/STRAWBERRY) add +1/tick (+2 if fertilized) to
#   yield_units, but yield_units is capped at max_yield, and max_yield
#   exactly equals scheduled_yields (4). Unfertilized ticks alone (1/tick x
#   4 ticks) already saturate the cap with nothing left over, and the
#   decay clock is keyed on production TICK COUNT reaching max_yield, not
#   on yield_units magnitude -- so fertilizing doesn't raise total yield
#   *or* free the tile sooner. Zero benefit, pure cost.
# - Net result: fertilizer is never worth buying under current base prices.
#   Wheat/carrot get a real yield bump but it's 2 cheap units against a
#   $100 cost; melon and the ongoing crops get nothing at all. This isn't
#   modeled as a "fertilized" variant below -- see the FERTILIZER VERDICT
#   section in main() for the numbers.
CROP_STATS = {
    "WHEAT":  {"seed_cost": 10, "product": "WHEAT",  "max_yield": 4, "days": 4},
    "CARROT": {"seed_cost": 20, "product": "CARROT", "max_yield": 3, "days": 3},
    "MELON":  {"seed_cost": 80, "product": "MELON",  "max_yield": 6, "days": 10},
}
# Wheat/carrot WOULD yield this many units fertilized (6/4); melon and the
# ongoing crops are unaffected (see note above) -- used only by the
# fertilizer-verdict comparison in main(), not in the main ranking.
FERTILIZED_ONE_TIME_YIELD = {"WHEAT": 6, "CARROT": 4, "MELON": 6}
FERTILIZER_APPS_ONE_TIME = 1  # one 3-day application covers wheat/carrot/melon's whole bonus window

ONGOING_CROP_STATS = {
    "TOMATO":     {"seed_cost": 50,  "product": "TOMATO",     "scheduled_yields": 4, "days": 11},
    "STRAWBERRY": {"seed_cost": 100, "product": "STRAWBERRY", "scheduled_yields": 4, "days": 16},
}

# Steady-state CARE math (verified against _daily_refresh_animals): a
# production tick consumes whatever bonus was banked since the *previous*
# tick, then today's own fed+cared banks 1 more. Between two ticks that are
# `interval` days apart, there are `interval` bankable days, so full care
# yields base(1) + interval per tick, not a flat +1.
ANIMAL_STATS = {
    "GOOSE": {"seed_cost": 300, "product": "EGG",  "interval": 1, "max_held": 4, "days_to_first": 4},
    "COW":   {"seed_cost": 400, "product": "MILK", "interval": 2, "max_held": 6, "days_to_first": 8},
    "SHEEP": {"seed_cost": 500, "product": "WOOL", "interval": 3, "max_held": 6, "days_to_first": 6},
}
FERTILIZER_COST = 100
WHEAT_GROWN_UNIT_COST = CROP_STATS["WHEAT"]["seed_cost"] / CROP_STATS["WHEAT"]["max_yield"]  # ~$2.50/unit, opportunity cost of growing your own feed


def one_time_crop_net(crop_name):
    info = CROP_STATS[crop_name]
    yield_units = info["max_yield"]
    days = info["days"]

    revenue, _, _ = simulate_sell(info["product"], yield_units)
    cost = info["seed_cost"]
    net = revenue - cost
    return {
        "name": crop_name,
        "yield_units": yield_units,
        "days": days,
        "revenue": revenue,
        "cost": cost,
        "net": net,
        "net_per_day": net / days,
    }


def ongoing_crop_net(crop_name):
    info = ONGOING_CROP_STATS[crop_name]
    total_units = info["scheduled_yields"]

    # Harvested a unit at a time as each tick ripens, so simulate each tick
    # as its own tiny sale rather than dumping everything at once.
    revenue = 0
    inv = MARKET_PARAMS[info["product"]]["I0"]
    for _ in range(info["scheduled_yields"]):
        tick_rev, _, inv = simulate_sell(info["product"], 1, start_inv=inv)
        revenue += tick_rev

    cost = info["seed_cost"]
    net = revenue - cost
    return {
        "name": crop_name,
        "yield_units": total_units,
        "days": info["days"],
        "revenue": revenue,
        "cost": cost,
        "net": net,
        "net_per_day": net / info["days"],
    }


def fertilizer_verdict_rows():
    """Explicit before/after showing why fertilizer never pays off."""
    rows = []
    for crop, info in CROP_STATS.items():
        nofert_units = info["max_yield"]
        fert_units = FERTILIZED_ONE_TIME_YIELD[crop]
        nofert_rev, _, _ = simulate_sell(info["product"], nofert_units)
        fert_rev, _, _ = simulate_sell(info["product"], fert_units)
        fert_cost = FERTILIZER_COST * FERTILIZER_APPS_ONE_TIME
        rows.append({
            "name": crop,
            "nofert_units": nofert_units,
            "fert_units": fert_units,
            "extra_revenue": fert_rev - nofert_rev,
            "fert_cost": fert_cost,
            "verdict": (fert_rev - nofert_rev) - fert_cost,
        })
    for crop, info in ONGOING_CROP_STATS.items():
        rows.append({
            "name": crop,
            "nofert_units": info["scheduled_yields"],
            "fert_units": info["scheduled_yields"],  # hard-capped, fertilizer adds nothing
            "extra_revenue": 0,
            "fert_cost": FERTILIZER_COST,  # even a single wasted application
            "verdict": -FERTILIZER_COST,
        })
    return rows


def animal_steady_state_net_per_day(animal_name, cared, feed_via="grown"):
    """Steady-state $/day once the animal is established (ignores the
    days_to_first ramp-up and coop/pasture build turn)."""
    info = ANIMAL_STATS[animal_name]
    units_per_tick = (1 + info["interval"]) if cared else 1  # base 1, + interval days of banked CARE bonus
    batch, _, _ = simulate_sell(info["product"], units_per_tick)
    revenue_per_day = batch / info["interval"]

    feed_cost_per_day = WHEAT_GROWN_UNIT_COST if feed_via == "grown" else price("WHEAT", MARKET_PARAMS["WHEAT"]["I0"])
    net_per_day = revenue_per_day - feed_cost_per_day
    return {
        "name": animal_name + (" (cared)" if cared else ""),
        "units_per_tick": units_per_tick,
        "revenue_per_day": revenue_per_day,
        "feed_cost_per_day": feed_cost_per_day,
        "net_per_day": net_per_day,
        "seed_cost": info["seed_cost"],
        "days_to_first": info["days_to_first"],
        "payback_days_after_first": info["seed_cost"] / net_per_day if net_per_day > 0 else float("inf"),
    }


def all_strategies():
    rows = []
    for crop in CROP_STATS:
        rows.append(one_time_crop_net(crop))
    for crop in ONGOING_CROP_STATS:
        rows.append(ongoing_crop_net(crop))
    return rows


def all_animal_strategies():
    rows = []
    for animal in ANIMAL_STATS:
        for cared in (False, True):
            for feed_via in ("grown", "bought"):
                r = animal_steady_state_net_per_day(animal, cared, feed_via)
                r["name"] = f"{animal} ({'cared' if cared else 'no-care'}, {feed_via} feed)"
                rows.append(r)
    return rows


def main():
    print("=" * 70)
    print("1) PRICE MODEL VALIDATION")
    print("=" * 70)
    mismatches = validate_price_model()
    if not mismatches:
        print("price() reproduces every P(I0-T)/P(I0+T)/P(I0+2T) reference value.")
    else:
        for resource, label, got, want in mismatches:
            print(f"  MISMATCH {resource} {label}: got={got} want={want}")

    print()
    print("=" * 70)
    print("2) SELL POINTS -- how much can you dump before price craters?")
    print("=" * 70)
    for resource in ["WHEAT", "CARROT", "TOMATO", "STRAWBERRY", "MELON", "EGG", "MILK", "WOOL"]:
        base = MARKET_PARAMS[resource]["base"]
        cap_80 = recommend_batch_cap(resource, 0.80)
        cap_50 = recommend_batch_cap(resource, 0.50)
        print(f"\n{resource} (base ${base}):")
        print(f"  batch cap to stay >=80% of base: {cap_80:>5} units | >=50% of base: {cap_50:>5} units")
        for row in sell_point_report(resource):
            print(
                f"    sell {row['qty']:>4} at once -> avg ${row['avg_price']:>6.2f} "
                f"({row['avg_pct_of_base']*100:>5.1f}% of base), last unit ${row['marginal_price']:>4}"
            )

    print()
    print("=" * 70)
    print("3) CROP STRATEGY VIABILITY (net $/day, realistic selling, no fertilizer)")
    print("=" * 70)
    crop_rows = sorted(all_strategies(), key=lambda r: -r["net_per_day"])
    for r in crop_rows:
        print(
            f"  {r['name']:18s} yield={r['yield_units']:>3} units over {r['days']:>2}d | "
            f"revenue=${r['revenue']:>6.1f} cost=${r['cost']:>5.1f} net=${r['net']:>7.1f} | "
            f"net/day=${r['net_per_day']:>6.2f}"
        )

    print()
    print("=" * 70)
    print("3b) FERTILIZER VERDICT (extra revenue vs. $100/application cost)")
    print("=" * 70)
    print("  Wheat/carrot: fertilizer genuinely raises the yield cap, but the")
    print("  extra units are cheap. Melon: reaches its cap 2 days sooner but")
    print("  HARVEST is gated on first_yield_day=10 regardless, so nothing is")
    print("  gained. Tomato/strawberry: yield is hard-capped at exactly the")
    print("  unfertilized total, and decay timing is tick-count based, not")
    print("  yield-based -- so fertilizer changes nothing.")
    for r in fertilizer_verdict_rows():
        print(
            f"  {r['name']:12s} units {r['nofert_units']}->{r['fert_units']} | "
            f"extra revenue=${r['extra_revenue']:>6.1f} vs fert cost=${r['fert_cost']:>4} | "
            f"net verdict=${r['verdict']:>7.1f} {'(never fertilize)' if r['verdict'] < 0 else '(fertilize)'}"
        )

    print()
    print("=" * 70)
    print("4) ANIMAL STRATEGY VIABILITY (steady-state net $/day, post-ramp)")
    print("=" * 70)
    animal_rows = sorted(all_animal_strategies(), key=lambda r: -r["net_per_day"])
    for r in animal_rows:
        print(
            f"  {r['name']:32s} revenue/day=${r['revenue_per_day']:>6.2f} feed/day=${r['feed_cost_per_day']:>5.2f} | "
            f"net/day=${r['net_per_day']:>6.2f} | seed=${r['seed_cost']:>3} "
            f"payback~{r['payback_days_after_first']:>5.1f}d (+{r['days_to_first']}d ramp)"
        )

    print()
    print("=" * 70)
    print("TAKEAWAYS")
    print("=" * 70)
    print("- Wheat/carrot/egg have shallow glut curves: they absorb large batch")
    print("  sales without crashing, so it's fine to stockpile and dump them.")
    print("- Melon, strawberry, milk, wool have steep (or squared) glut curves:")
    print("  even a few hundred units sold at once drives them to the $1 floor.")
    print("  Sell these in small batches as they're harvested, not in one dump.")
    print("- Fertilizer is not worth buying for any crop at current base prices --")
    print("  see section 3b. It's a real yield bump for wheat/carrot that's too")
    print("  cheap to justify $100, and literally zero benefit for melon/tomato/")
    print("  strawberry due to harvest gating and hard yield caps.")
    print("- Cow and sheep reward CARE much more than a flat +1/tick: the banked")
    print("  bonus compounds over the whole interval between ticks, so a cared,")
    print("  fed cow nets ~3 units/tick (not 2) and a cared sheep ~4 units/tick.")
    print("- Animal feed sourced from grown wheat (~$2.50/unit) beats buying")
    print("  wheat at the market rate; compare the 'grown' vs 'bought' rows above.")
    print("- These per-day figures ignore movement/turn overhead, land cost, and")
    print("  hand wages -- treat them as relative rankings, not absolute totals.")


if __name__ == "__main__":
    main()
