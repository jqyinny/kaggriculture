# Kaggriculture — project context

This is a Kaggle Simulations competition: a farming-economy game played turn-by-turn
against an opponent, scored on ending bank balance. This file exists so a fresh
session doesn't have to re-derive everything below from scratch.

## Orientation

- **Real engine source (ground truth — read this before trusting prose, including this file):**
  `/home/jeqyin/kaggriculture-env/lib/python3.12/site-packages/kaggle_environments/envs/kaggriculture/kaggriculture.py`
- **Dedicated venv with kaggle_environments installed:** `/home/jeqyin/kaggriculture-env/bin/python`
  (not system python3 — that has neither `kaggle_environments` nor `kaggle` CLI installed)
- **Submission file:** `agent.py` — self-contained (stdlib-only import), single top-level
  `def agent(obs): ...` as the last def in the file, which is how Kaggle's
  `get_last_callable` loader finds it. Verified directly against that loader, not just
  by inspection.
- **Research/calculator:** `research_economics.py` — implements the real market
  price formula (validated against the engine's reference table) and computes net
  $/day per strategy. Not a full simulator; a sanity-check tool.
- **Baseline opponents for testing** (all simple/naive by design, not meant to be strong):
  `base_wheat_agent.py`, `carrot_agent.py`, `melon_agent.py`, `rancher_agent.py`,
  plus the engine's built-in `'random'`, `'starter'`, `'pass'` string agents.
- **Kaggle CLI auth:** this CLI version (2.2.4) uses OAuth (`kaggle auth login`) or
  an API token (`KAGGLE_API_TOKEN` / `~/.kaggle/access_token`), NOT the old
  `~/.kaggle/kaggle.json` format. On WSL2 use `--no-launch-browser` and open the
  printed URL in the Windows browser (localhost forwards automatically).

### Running a quick test
```bash
cd /home/jeqyin/kaggle/kaggriculture
/home/jeqyin/kaggriculture-env/bin/python -c "
from kaggle_environments import make
from agent import agent
env = make('kaggriculture', configuration={'episodeSteps': 720, 'seed': 0}, debug=True)
env.run([agent, 'random'])
print([(i, s.reward, s.status) for i, s in enumerate(env.steps[-1])])
"
```
Set `A.DEBUG = True` after `import agent as A` to get a per-turn state dump on stdout.

---

## Game rules

Each player starts with an empty farm and $3000 (`startingMoney`). Each turn, they act:
move, buy seeds/livestock, plant, water, harvest, sell. The game runs 720 turns
(`episodeSteps`) = 24 turns/day (`turnsPerDay`) × 30 days (`SEASON_LENGTH`).
Winner = most money in the bank at the end; unsold shed inventory doesn't count.

### Board
- `boardSize × boardSize` grid (default 10×10), split into four 5×5 quadrants:
  NW (always unlocked), NE, SW, SE. `BUY_LAND` unlocks the next in that fixed order
  at $1000 / $2000 / $4000.
- Locked tiles are passable (you can walk across/through them) but no tile-action
  works on them — except the shed actions (see below), which work from any of the
  4 shed-adjacent tiles even while locked.
- The shed sits at the board center and is never a tile itself. "Shed-adjacent" =
  one of `(half-1,half-1), (half,half-1), (half-1,half), (half,half)` for
  `half = boardSize // 2`. Only one of those four starts unlocked (in NW); the shed
  is reachable from all of them regardless.

### Crops
| Crop | Seed $ | Base price | First yield day | Max yield day | Max yield (unfert / fert) | Ongoing? |
|---|---|---|---|---|---|---|
| Wheat | 10 | 25 | 2 | 4 | 4 / 6 | no |
| Carrot | 20 | 35 | 2 | 3 | 3 / 4 | no |
| Tomato | 50 | 60 | 8 | 11 | 4 / 4 (see below) | yes, ×4 daily |
| Strawberry | 100 | 120 | 10 | 16 | 4 / 4 (see below) | yes, ×4 every other day |
| Melon | 80 | 250 | 10 | 12 | 6 / 6 (see below) | no |

- `PLANT` consumes 1 seed from `private["seeds"]` (bought via `BUY_SEED`) onto an
  empty **owned** (unlocked) tile. One-time crops start at `yield_units = 1`
  immediately on planting.
- `WATER` once/day (no-op if already watered today). For **one-time** crops, watering
  during the bonus window `[ceil(max_yield_day/2), max_yield_day]` adds +1/day
  (+2/day if fertilized) to `yield_units`, capped at the crop's hard `max_yield`.
  Two consecutive unwatered days → tile becomes a `WEED`. A freshly planted tile
  starts with `consecutive_unwatered = 1` (planting day counts), so it must be
  watered same-day or next-day.
- `HARVEST` requires `yield_units > 0` **and** `day - planted_day >= first_yield_day`
  — this second gate is easy to miss and matters a lot (see Melon note below).
  Harvesting a one-time crop clears the tile back to empty automatically.
- **Ongoing crops** (tomato/strawberry) accumulate +1 (or +2 if fertilized) per
  scheduled tick, hard-capped at `max_yield` — which exactly equals the number of
  scheduled ticks (4), so unfertilized ticks alone already saturate the cap with
  nothing left over. Decay starts one tick after `production_count == max_yield`
  (a **tick-count** trigger, not a yield-magnitude trigger).
- `DIG` removes a weed or an unoccupied structure; does nothing to a healthy plant
  (just harvest it — one-time crops auto-clear on harvest).

**Fertilizer verdict (verified against engine source — not obvious from the rules
prose alone): fertilizer is never worth buying at current base prices.**
- Wheat/carrot: it does raise the real cap (4→6, 3→4), but those are cheap units —
  not worth the $100 application cost.
- Melon: reaches its cap 2 days sooner (day 8 vs 10), but `HARVEST` is separately
  gated on `first_yield_day = 10` regardless of when the cap is hit — so the early
  cap buys nothing.
- Tomato/strawberry: yield is hard-capped at exactly the unfertilized total, and
  decay timing is tick-count based, not yield-based, so fertilizer changes nothing.
- `agent.py` deliberately never fertilizes. `research_economics.py` section 3b has
  the numbers.

### Animals
| Animal | Cost | Structure | Product | Base price | Interval | First yield day | Max held |
|---|---|---|---|---|---|---|---|
| Goose | 300 | Coop | Egg | 50 | 1 day | 4 | 4 |
| Cow | 400 | Pasture | Milk | 160 | 2 days | 8 | 6 |
| Sheep | 500 | Pasture | Wool | 200 | 3 days | 6 | 6 |

- Flow: `BUILD_COOP`/`BUILD_PASTURE` on an empty owned tile → `BUY_ANIMAL` (lands in
  shed) → `PICKUP` from a shed-adjacent tile into a unit's inventory → `PLACE
  <species>` while standing on the matching empty structure.
- `FEED` consumes 1 `WHEAT` from the acting unit's inventory, once/day. A newly
  placed animal starts at `consecutive_unfed = 0` (survives day 1 unfed); **2**
  consecutive unfed days → escapes (structure remains, animal and its $300-500 cost
  are gone for good).
- `CARE` once/day banks a yield bonus paid out on the **next scheduled production
  tick**. Critically: the bonus that lands equals the number of fed+cared days
  since the *previous* tick — i.e. it scales with the interval, not a flat +1. A
  fully cared, fed goose (interval 1) nets 2 units/tick; cow (interval 2) nets 3;
  sheep (interval 3) nets 4. Net $/day at these rates (from
  `research_economics.py`, grown-feed cost ~$2.50/unit): **cared sheep ≈
  $264/day, cared cow ≈ $235/day** — both dwarf melon, the best crop at ≈$142/day.
  This is why `agent.py`'s primary profit driver is animals, not crops.
- `COLLECT_FERTILIZER`: every surviving animal makes 1 fertilizer available per day
  end-of-day, whether or not fed/cared; uncollected fertilizer does not stack.
- `HARVEST` on an animal tile collects the accumulated product into inventory.

### Shed / inventory
- Shed capacity 100 non-seed items (`shedCapacity`); overflow at any deposit point
  (pickup, mid-day `PLACE`-into-shed, end-of-day auto-drop) is silently discarded.
- Seeds live in `private["seeds"]`, separate from the shed, consumed directly by
  `PLANT` — never picked up.
- Farmer + hands spawn at the shed each day and auto-drop their whole inventory
  into the shed at day's end (capped by shed capacity).

### Farmer / hired hands
- Each hand gets its own action every turn (`"hands": [...]`, list order matches
  `farm["hands"]`, and `private["inventories"][1:]` in the same order).
- `HIRE` (market order) hires one hand for the **current day only** — gone at day's
  end along with its inventory (auto-dropped to shed first). Cost = `fib(n already
  hired today)`, fib starting 1,1,2,3,5,8... — cheap (2 hires = $1 + $1 by default).
- A hired hand spawns at the first free shed-adjacent tile in NWSE order, ties
  broken by least-occupied — this can be a still-locked tile; it's passable so the
  hand can walk off it.

### Market
- `obs["market"]["prices"]` gives the **live** current price per item directly —
  no need to reimplement the pricing curve to make sell/buy decisions, just react
  to the observation.
- Selling adds to market inventory (drives price down — glut); buying/town
  consumption removes from it (drives price up — scarcity). Floor is $1; a
  floor-priced sale doesn't add to market inventory (keeps the floor responsive).
- Orders are processed **one unit at a time**, so splitting one `SELL x 100` into
  five `SELL x 20`s in the same turn has the identical price-impact result — the
  only real lever against a glut curve is spreading sales **across turns/days**
  (letting town consumption pull inventory back down between sales), or just not
  producing more than the market can absorb.
- Full price model (`price(inv) = base ± amp·f(|inv−I0|)`, per-resource
  base/I0/T/shape/target) is implemented and validated in `research_economics.py`
  against the engine's own reference table — use that instead of re-deriving it.
- Sell-point takeaway: wheat/egg tolerate large batch dumps; carrot/melon/wool
  moderate; milk/tomato/strawberry crash hard on even modest gluts (sell small,
  sell often).
- Only `WHEAT` and `FERTILIZER` are buyable via `BUY_PRODUCT`; every product
  (including animal-collected fertilizer) can be sold via `SELL`.
- `maxMarketOrdersPerTurn` = 10 (default); extra orders past that are silently
  dropped.

### Town
- Shops unlock every `townShopUnlockInterval` days (default 3), drawn **with
  replacement** (same shop can repeat), capped at 8 total instances. Each instance
  consumes its listed products every `townShopSellInterval` turns (default 4);
  single-product shops consume 2×.
- Town center consumes 1 of every product (excluding fertilizer) every
  `townCenterSellInterval` turns (default 24 = once/day), flat for the whole
  season.

---

## Current strategy in `agent.py`

Bet: cared sheep/cow dominate every crop, so animals are the primary profit
engine; crops (mainly wheat, some carrot, melon once affordable) fund the early
game and keep a self-grown wheat feed supply flowing. Fertilizer is never used
(see verdict above).

- **Roles**: farmer always `CROP`; hands split `CROP`/`RANCH` by fixed index
  order, roughly 1 rancher per 3 animals owned/targeted. A proximity-based
  version (assign whichever units are currently closest to the animal cluster)
  was tried and made things *worse* — verified empirically: recomputed every
  turn from current position, it flip-flops units between roles as relative
  distances shift slightly, discarding whatever they were already walking
  toward. Fixed index order is stable within a day.
- **Task assignment within a role**: `global_assign()` — collects every unit
  in a role and every valid target tile, builds the full (unit, target)
  distance matrix, and greedily commits shortest edges first across ALL of
  them at once, instead of each unit independently walking to its own nearest
  match in a fixed processing order (which let unit 1 trek across the map for
  a task while unit 3 was standing right next to it). Distance also carries a
  light lookahead term toward each candidate's nearest *other* pending
  target, nudging a unit toward whichever task keeps it near the rest of the
  work — a cheap stand-in for real route/tour planning, since a stateless
  per-call agent can't commit to a multi-stop plan across turns anyway (a
  quick analysis: in an always-replan-every-turn setting, "go to nearest"
  each turn is already mathematically equivalent to executing a
  nearest-neighbor TSP tour incrementally, so the real remaining gap wasn't
  tour planning — it was the cross-unit pairing, which this fixes).
  `crop_batch_actions()` / `ranch_batch_actions()` do this staged: immediate
  on-tile actions first (per-unit, no coordination needed), then urgent needs
  (feeding animals about to escape), then everything else, each stage
  batching all not-yet-resolved units through one `global_assign()` call.
- **Hiring**: scales with money, up to 5 hands (cost is trivial at this scale).
- **Animal targets**: day-based (not money-reactive, to avoid buy/cash-dip/target-
  thrash cycles) — ramps toward 6 sheep + 6 cow by day 20, stops adding after day 24.
- **Land**: capped at 3 quadrants total (skips the $4000 4th — rarely earns back
  in the days remaining), bought only once there's a large cash cushion (competes
  with animals/seeds for the same scarce early cash otherwise).
- **Cash discipline**: every purchase (seeds, animals, land) is gated behind a
  cash reserve. Without this the farm reinvests 100% of every incoming dollar
  immediately and never accumulates working capital — this was the single
  highest-impact bug found (roughly tripled score once fixed).
- **Season-runway gating**: both animal purchases and crop seed purchases/planting
  check whether there's enough of the season left for the investment to mature
  and sell — a late buy that can't pay off before day 30 is a pure write-off.
  (Two separate real bugs found this way: animals bought too close to day 30, and
  melon still being planted on day 29 despite needing 10 days to first harvest.)
- **Feed priority**: once carrying wheat, a rancher always searches for the
  nearest *unfed* animal first, ahead of any other ranch task — otherwise, with
  land spread across multiple quadrants, a "nearest actionable tile" search can
  spend turns on low-stakes care/harvest busywork while an unfed animal across the
  farm quietly escapes (verified empirically: herd size was dropping day over day
  before this fix).
- **Selling**: per-resource batch caps/thresholds informed by the market's actual
  glut/scarcity curves (see `research_economics.py`), with a full liquidation pass
  in the last ~3 days regardless of price (unsold inventory doesn't score).
- **Shop-aware sell timing**: `shop_demand()` reads `obs["town"]["unlocked_shops"]`
  and weights each unlocked shop instance against the engine's own `SHOPS` product
  table (single-product shops weighted 2x, matching their real drain rate). Items
  under active shop demand get their sell threshold raised a bit (capped at +15%)
  so we hold out for the rising price those shops are causing instead of selling
  into the trend — but only pre-endgame, and only up to a hard hoard cap (3x the
  normal sell batch) so we don't risk shed overflow chasing a price that may not
  keep climbing. Deliberately does NOT change what we choose to grow/raise: checked
  the actual magnitude and even a generous +80% price swing on wheat (~$39/day)
  doesn't come close to melon's ~$142/day, and goose/EGG (mildly shop-demanded)
  still nets far less than sheep/cow even cared — the $/day gaps between
  crops/animals are structural and dwarf anything shop-driven pricing can do, so
  production choice stays fixed and only sell timing reacts to shops. Melon itself
  is never shop-demanded by any shop (only the flat once/day town-center draw), which
  is part of why melon's sell rule is already the most conservative (small batch,
  high min_frac) — no shop cushions its price recovery.
- **Structure clustering**: new pastures/coops are built next to the existing
  cluster (`find_build_sites()`, BFS outward from existing structures of the
  same kind, returns multiple candidates so several simultaneous builders get
  distinct nearby sites) rather than at "nearest empty tile from wherever the
  unit happens to be standing." This is what originally surfaced the whole
  investigation: an instrumented run (classifying every unit-turn as
  MOVE/ACT/PASS) found ~46% of all unit-turns were pure movement and idle
  time was near zero (~3% PASS) — units were busy but mostly walking, not
  acting, worsening over the season as land/herd size grew (35% MOVE early
  game → ~50% mid/late). Clustering alone recovered a few points of ACT%;
  combined with global task assignment (above), scores went from the
  $34K–44K range up to consistently $40K–53K against every baseline tested.
- **Hire floor stays money-tiered, NOT forced to a minimum of 2**: tried
  forcing `target_hand_count()` to never drop below 2 hands, reasoning that
  hire cost is fib-scaled and resets daily (first two hires of any day cost
  ~$1 each) so extra labor looked free. A/B'd same-seed against all 6
  baselines: every single one came out worse (6-16%). Root cause traced
  day-by-day: it's not idleness (MOVE/ACT/PASS barely moved) or shed
  overflow (shed never got near its 100 cap) — it's a cascading cash-flow
  delay. The extra unit's presence during the tight-cash days-2-9 stretch
  subtly slowed how fast money crossed the `CASH_RESERVE` gate that unlocks
  the next animal purchase; a one/two-day delay there compounds for the rest
  of the season (cared sheep/cow nets ~$235-264/day), producing a visibly
  smaller herd (10 vs 9 structures by day 14, 16 vs 12 by day 24) and a
  widening final gap. Labor isn't the early bottleneck, cash-reserve timing
  is — reverted to the original tiers (0/1/2/3/4/5 at $50/$800/$2000/$4000/
  $7000).
- **Melon-priority watering rescue**: audited whether crops die/go
  unharvested (per-planting lifecycle tracker, not just end-of-game
  snapshot) and found a real problem — melon was dying before harvest ~60%
  of the time (wheat ~18%), because melon needs watering every single day
  for its full 10-13 day window (`first_yield_day=10, max_yield_day=12`,
  the longest exposure of any crop) and `crop_candidate_tiles`/
  `global_assign` was pure nearest-distance with no urgency signal, so an
  at-risk melon (already missed one watering, dies tonight if missed again)
  competed evenly with routine weeds/harvest/new-planting. Fixed with a
  staged priority in `crop_batch_actions` (mirrors the ranch side's unfed-
  animal urgency stage): globally assign at-risk tiles first, ahead of
  everything else. Melon death rate dropped to ~30%. Deliberately
  MELON-ONLY, not all crops — A/B'd both: extending the same urgency to
  wheat/carrot was a net *loss* (6/6 opponents worse, up to -6.8%) despite
  also cutting their death rate, because wheat's total rescue value (~$87)
  rarely justifies pulling a unit off higher-value work and its exposure
  window is short (2-4 days) anyway. Melon-only was a clear win (5/6
  opponents better, up to +14%, one roughly flat).
- **Melon in-flight cap: tried, reverted.** With the priority fix alone,
  concurrently-growing melon count was observed running unbounded to 30+ at
  once, with only 1-3 crop-capable units able to visit that many tiles a
  day — seemed like planting fewer melons (capping `growing_melon_count()`,
  falling back to wheat once over the cap) should reduce loss further on
  top of the priority fix. A/B'd caps of 4/6/10 vs. uncapped, 5 seeds × 6
  opponents: tighter caps (4, 6) were clearly and consistently worse, and
  even the loosest cap (10) was never a clear win over uncapped — at best a
  wash. Reason: melon's raw value is high enough that even a ~30-40% death
  rate still nets a better expected return per crop-unit-turn (~60-70% ×
  $1420 ≈ $850-990 expected) than the guaranteed-but-tiny wheat payout
  (~$85) a cap forces units into instead. The lever that actually helps is
  cutting the death *rate* (the priority fix above), not cutting planting
  *volume* — don't reintroduce a volume cap without new A/B evidence.
- **Four more ambition-increasing ideas tried, all reverted**: bigger herd
  target (10+10 instead of 6+6), unlocking the 4th land quadrant, adding
  GOOSE/COOP as a supplementary income stream, and reprioritizing CARROT
  over WHEAT (carrot nets more $/day, ~$27 vs ~$22). A/B'd all four
  independently against baseline, 5-6 seeds × 6 opponents: every single one
  lost, on every single opponent, no exceptions (-2% to -17%). Four
  mechanically unrelated changes losing this consistently pointed at a
  common cause rather than four coincidences.
- **`CASH_RESERVE` swept 0-900, dropped from 500 to 200 — real, validated
  win (+3% to +8% across all 6 opponents).** The four-ideas-losing result
  above, plus the earlier hand-floor and melon-cap findings, all traced back
  to the same mechanism: anything that delays crossing the cash-reserve
  threshold for the next animal purchase costs far more (compounding
  ~$235-264/day per cared sheep/cow) than whatever it was spent on. That
  reframed `CASH_RESERVE` itself as suspect — it was chosen by analogy
  early in the session, never actually tuned. Swept it 0-900: every value
  0-200 gave bit-for-bit identical results (never actually bound in that
  range against tested opponents/seeds), 300+ started costing real money.
  500 was pure friction with no offsetting benefit. Landed on 200 (small
  margin over the literal minimum, no stronger basis than that). Also swept
  `SEED_RESERVE` 0-300 under the new CASH_RESERVE=200 as a control — unlike
  CASH_RESERVE this one is NOT free friction: 0 is a disaster (-35 to -40%,
  the exact reinvest-every-dollar-into-seeds spiral it was added to
  prevent), and the original value of 150 was already the best or
  tied-best across every opponent tested. Left it unchanged. Lesson: when
  several independent "improvements" all fail the same way, check whether a
  shared constraint is the actual bottleneck before concluding the
  strategy is near-optimal — it may just be over-tuned on one dial.
- **Soft watering-risk tie-breaker: tried, reverted.** The melon urgent-water
  stage is a hard preemption (always go there first, any distance). Tried a
  gentler version for the *general* candidate pool instead: give at-risk
  tiles (any crop, `consecutive_unwatered >= 1`) a small score bonus in
  `global_assign` so they only win among comparably-close candidates,
  rather than forcing a detour — reasoning that the earlier all-crops-urgent
  failure was specifically about hard preemption's detour cost, and a soft
  nudge might dodge that. A/B'd bonus values 2/4/6/10 vs. no bonus, 5 seeds
  × 6 opponents: every bonus value lost, on every opponent, no exceptions
  (even bonus=2, the gentlest nudge tested). So it's not just detour cost —
  pure nearest-distance routing for wheat/carrot is already at a real local
  optimum, and biasing it *at all* toward already-at-risk tiles costs more
  than it saves. Reverted (including the now-unused `priority`/
  `priority_bonus` params added to `global_assign` for this test).
- **Value/maturity-weighted watering priority: tried, reverted.** Different
  signal than the two above (not "already missed a day," but "this crop is
  worth more" — weighted by crop value, MELON≫CARROT>WHEAT, scaled up by how
  close to harvest it already is, 30%-100% of the weight as age goes from 0
  to `first_yield_day`). Reasoning: even absent any risk of dying, routing a
  unit to water a nearly-mature melon over a freshly-planted wheat seems
  strictly better use of a turn. A/B'd bonus scale 0.5x/1x/2x vs. no bonus
  (`bench.py`), 5 seeds × 6 opponents: every scale lost, on every opponent,
  no exceptions. Same conclusion as the risk-based bonus: pure
  nearest-distance routing in the general candidate pool is already at a
  real optimum, and this game's tight turn economy apparently punishes
  *any* detour-inducing bias more than the value of visiting a "better"
  tile first is worth. Reverted (scratch-only, `agent.py` untouched).
  Combined with the two priors above, this closes out value/urgency-based
  routing bias as a productive direction absent a fundamentally different
  mechanism (e.g. real multi-turn route planning, not per-turn bias).
- **Batching same-turn purchase deficits: tried, reverted.** `choose_animal_
  purchase`/`choose_seed_purchase` each request only one item per turn (loop
  `return`s on the first deficit found), so e.g. day 0's simultaneous SHEEP+
  COW deficit gets split across two turns even though animal/seed prices are
  flat (no cost penalty to buying both at once). Looked like free money left
  on the table -- resequencing already-planned spend earlier, not spending
  more. A/B'd two batched versions (clear one extra unit per species/crop
  per turn, and clear the full deficit in one turn) vs. baseline, 6 seeds ×
  6 opponents: both lost, on every opponent, no exceptions. Root cause
  (confirmed by tracing hand-count through day 0): `target_hand_count()` is
  tiered on *current* money and re-evaluated every turn, so the one-per-turn
  purchase throttle was accidentally also keeping money in a higher hire
  tier for several extra turns -- exactly the window needed to land the 3rd
  hire. Batching ~$1,011 into turn 0 crashes money past the $2000 tier
  boundary a turn early and the 3rd hire never lands: baseline reaches 3
  hands on day 0 and holds it; batched version stalls at 2 for the entire
  rest of the day. So purchase timing isn't actually free here -- it
  interacts with a second, independent money-tiered gate (hiring), not just
  `CASH_RESERVE`. One fewer hand for a whole day outweighs getting a sheep
  purchased 1-2 turns sooner. Reverted (scratch-only, `agent.py` untouched).
- **Day-0 aggressive burst buy, emulating an observed top-leaderboard
  opening (2 cow, 2 sheep, 5 wheat product, 12 melon seed, 7 wheat seed, 3
  hires, all turn 1): tried, reverted -- conclusively worse even after
  fixing the two bugs it exposed.** Naive graft onto our agent lost badly
  (-13% to -27%, worst result of the day) via a real death spiral: money
  crashed to ~$7, freezing `target_hand_count` at 0 hands for over a week
  (hands reset daily), leaving only the solo farmer to service 12 melons
  *and* the newly-placed animals -- which then starved and escaped by day 3,
  a total loss on top of the 2nd cow/sheep sitting permanently unplaced
  (`structure_build_needed` only builds for the day-gated `animal_targets`,
  not actual owned count). Fixed both: `structure_build_needed` now builds
  for `max(target, owned)`, and added a hire floor so cash crashing to
  near-zero doesn't zero out labor (hiring is cheap enough the engine's own
  affordability check is the real limiter, no need for our own money-gate
  to also collapse to 0). With both fixes, the death spiral is gone (no more
  escaped animals, money recovers by day 4) -- but the result is *still*
  ~19% worse than baseline, on every opponent, no exceptions. So this isn't
  two bugs away from working; the gap barely moved once the obvious failure
  modes were patched. Conclusion: the observed order list is probably one
  visible piece of a comprehensively different agent (movement/task-
  assignment system that can actually service that much simultaneous work,
  different sell cadence, etc.), not something graftable onto this
  architecture by matching purchase numbers alone. Stopped pursuing this
  avenue rather than keep patching deeper issues. Reverted (scratch-only,
  `agent.py` untouched).

### Dev tools
- `bench.py`: benchmark harness, replaces the one-off A/B snippets that got
  hand-rewritten throughout this session. `python bench.py agent.py` runs
  the full opponent suite; `python bench.py a.py:base b.py:variant --seeds N`
  A/B's multiple agent files with a summary table; `--steps 96 --seeds 2` for
  a quick smoke test. See its docstring for full usage.

### Benchmark (as of last run, full 720-step season, 6 seeds each)
| Opponent | agent.py | opponent |
|---|---|---|
| random | $50K–56K | $0 |
| starter | $49K–56K | ~$3.5K |
| pass | $50K–57K | $3K |
| carrot_agent | $50K–59K | $3.9K–4.8K |
| melon_agent | $43K–52K | $14K–14.5K |
| rancher_agent | $48K–56K | $7.3K–8.4K |
| self-play | $31K–41K (stale, pre-melon-fix) | (symmetric) |

Known top submission reportedly scores ~$138K — well above where we are, likely
via an even larger/tighter-managed herd operation rather than a different core
strategy, given how dominant cared sheep/cow already are here.

### Known limitations / open threads
- Herd size still fluctuates some (occasional escapes at scale) — the feed-priority
  fix caught the worst of it, not all of it.
- Task assignment within a role is now a global greedy-shortest-edge-first
  match (`global_assign()`), not a true Hungarian-algorithm optimum — cheaper
  and simpler to get right, and testing showed no further gain from adding
  more sophistication (a proximity-based *role* assignment on top of it was
  actively worse, see above). ~45-46% of unit-turns are still spent moving
  rather than acting even with this in place — that floor is mostly
  structural (a 75-100 tile board with animals/crops spread across it) rather
  than an assignment-quality problem at this point. To re-measure: wrap
  `agent()`, classify each returned unit action as MOVE/PASS/other-ACT, tally
  over a full `env.run()`.
- Route/tour planning was considered separately from cross-unit assignment
  but concluded to be largely moot for a stateless per-call agent: since
  `agent()` gets no memory between turns, "go to nearest need" executed fresh
  every turn is already equivalent to incrementally running a
  nearest-neighbor TSP tour — genuine improvement over that would need either
  persisted multi-turn commitment or full path-cost lookahead per candidate,
  both meaningfully more complex for an unproven payoff.
- No exploitation of opponent state at all (deliberate — no direct interaction
  mechanic exists: can't block tiles/land, and the opponent's shed is private, so
  there's nothing actionable to react to beyond the market prices we already use).
- Land is capped at 3 quadrants by policy, not derived from a real ROI calc against
  a specific hand count — worth revisiting if pushing toward a much bigger herd.
