# Seasonal Demand Playbook

**Version:** 2.4
**Owner:** Contoso Logistics S&OP

A reference for the `DemandForecaster` agent (and its human partners) to overlay
on top of the baseline statistical forecast.

## 1. Annual rhythm

| Period | Volume vs. 4-wk avg | Driver | Critical SKUs |
|---|---|---|---|
| Jan 1 – Feb 14 | -5 to -8% | Post-holiday lull | n/a |
| Feb 15 – Mar 31 | +2% | Lent (fish) | Chicken sandwich ↓, Fish sandwich ↑ |
| Apr — May | +4 to +6% | Spring break, Easter | All proteins, BIB syrup |
| Jun 1 – Aug 31 | +9 to +14% | Summer + grilling + youth sports | Beef 10:1, fries, BIB syrup, cups |
| Sep | +1 to +3% | Back-to-school | Chicken sandwich, hash brown |
| Oct | +5 to +7% | Halloween / Pumpkin promo | BIB syrup (limited-time), bun |
| Nov 1 – Dec 24 | +6 to +10% | Holiday + family meals | All proteins, all paper |
| Dec 25 – Dec 31 | -10% | Restaurant closures / reduced hours | n/a |

## 2. Weekly pattern

Within any week, expect:

| Day | Volume vs. weekly avg |
|---|---|
| Mon | -8% |
| Tue | -10% |
| Wed | -3% |
| Thu | +2% |
| Fri | +12% |
| Sat | +18% |
| Sun | +5% (breakfast-heavy) |

Use this when smoothing intra-week reorder cadence. Friday / Saturday inventory
build occurs Thursday morning.

## 3. Daypart mix

Burger House daypart mix in this footprint:

- **Breakfast (5a-10:30a):** 26% of volume — Breakfast biscuit, English muffin,
  hash brown, breakfast meats
- **Lunch (10:30a-2p):** 38% — Triple-stack, Quarter-pound, Chicken sandwich, fries
- **Snack (2p-5p):** 11% — chicken nugget, beverage
- **Dinner (5p-9p):** 18% — beef-heavy
- **Late night (9p-close):** 7% — varies, dollar menu skew

Daypart shifts of ±3 percentage points should trigger a forecast adjustment.

## 4. Weather adjustments

| Condition | Demand effect | Affected SKUs |
|---|---|---|
| Heat advisory (≥ 90°F) | +10 to +15% beverage | All cups, BIB syrup, ice |
| Cold snap (≤ 20°F) | +5 to +8% hot beverage | Coffee cups, lids |
| Snow event (>2") | -10 to -25% (drive-thru only) | All categories |
| Heavy rain | -3 to -5% | All categories |

The forecaster should pull a 7-day weather outlook for each market and apply
these adjustments per location.

## 5. Promotional calendar overlay

Limited-time offers (LTOs) typically run 4–6 weeks. Expected lift on the LTO
SKU: +200 to +400% during the promo window. Cannibalization on substitute SKUs:
−15 to −25%.

The S&OP team publishes the promotional calendar 90 days ahead. The
DemandForecaster reads this calendar from the `promotions` Delta table and
applies the lift / cannibalization rules.

## 6. Local event triggers

Markets with a high-traffic local event (concerts, sports games, conventions,
youth tournaments, and weekend tournament weekends in particular) see +30 to
+60% lift on the day of the event for nearby restaurants. The
`local_events` Delta table tracks scheduled events; the forecaster applies
location-specific lift based on stadium / venue distance.

**Chicago worked example (current week):** A youth basketball tournament weekend
at LOC-CHI-4521 (and ripple stores LOC-CHI-2118, LOC-CHI-3344, LOC-CHI-5512) is
the proximate cause of the BEEF-10-1, BUN-REG, and CUP-COLD-16 shortage. The
tournament drives a +50% beef + cup lift Friday-Sunday on top of normal weekend
lift. When asked *"why are we short on beef in Chicago this weekend?"* the
agent should cite the tournament weekend event and the compounded weekend lift.

## 7. Confidence guidance

| Scenario | Suggested forecast confidence |
|---|---|
| Mature SKU, no LTO, normal weather | 92-96% |
| Mature SKU, with LTO | 78-85% |
| New SKU (< 90 days) | 55-70% |
| Post-recall reintroduction | 60-75% |
| Major weather event | 65-80% |

Per [`contoso_ops_handbook.md`](./contoso_ops_handbook.md) §7, confidence below 70%
should prompt the agent to defer to a human.
