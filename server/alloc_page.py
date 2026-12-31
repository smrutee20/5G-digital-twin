"""
The Strategies tab's allocation data for one placement, shared by tools/export_strategies.py (the precomputed page
data) and POST /allocate (the local server, on the Configure tab's current towers).

  prb_maps()       per (association, PRB plan): which PRBs each sector transmits on, and how; per combination: which UE
                   owns each PRB in the first TTI (the simulation's first step, rebuilt: same plan, fresh schedulers,
                   the first fading draw of the placement)
  nearest_custom() the "nearest site" association for any tower layout (twin/alloc's reads config.py's 9 sectors)
  placement()      every combination on one placement: per-UE throughput and SINR, the page's metrics, the PRB maps
"""
import base64
import itertools

import numpy as np

from twin import radio
from twin import scene as sc
from twin.alloc import run_placement, make_plan, metrics
from twin.alloc import params as P
from twin.alloc.engine import _Setup
from twin.alloc.prb_plan import EDGE
from twin.alloc.scheduler import SCHEDULERS

COMBOS = list(itertools.product(P.ASSOCIATIONS, P.PLANS, P.SCHEDULERS))
METRICS = ["mean throughput (Mbps)", "5th-percentile throughput (Mbps)", "median throughput (Mbps)", "Jain's index",
           "mean SINR (dB)", "PRB utilisation (%)"]


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a, np.int8).tobytes()).decode()


def prb_maps(rx, xy, params, plan_seed, fading_seed, serving_of=None):
    """classes[(assoc, plan)]: 0 off, 1 on, 2 on at reduced power (SFR), 3 edge band (FFR); owners[combo]: TTI 1."""
    U, S = rx.shape
    h0 = np.random.default_rng(fading_seed).standard_exponential((U, S, sc.NUM_PRB), dtype=np.float32)
    classes, owners = {}, {}
    for assoc, plan in itertools.product(P.ASSOCIATIONS, P.PLANS):
        serving, p = make_plan(assoc, plan, rx, xy, None, params, plan_seed, (serving_of or {}).get(assoc))
        c = np.zeros(p.occupied.shape, np.int8)
        c[p.occupied] = 1
        c[p.occupied & (p.power < 0.999)] = 2
        c[p.occupied & (p.band == EDGE)] = 3
        classes[assoc, plan] = c
        st = _Setup(rx, serving, p, [], params)
        sinr, _, bits = st.channel(h0)
        for s in P.SCHEDULERS:
            owners[assoc, plan, s] = SCHEDULERS[s](p, serving, params).assign(sinr, bits / radio.SLOT_S, st.eligible,
                                                                             serving, st.occupied)
    return classes, owners


def nearest_custom(ue_xy, sector_xy, sector_az, sector_site):
    """Nearest site (by its mast position), then that site's sector pointing most nearly at the UE: twin/alloc's
    association.nearest for any towers (with config.py's towers it gives the same sectors; tests/test_strategies)."""
    sites = {}
    for i, s in enumerate(sector_site):
        sites.setdefault(s, (sector_xy[i], []))[1].append(i)
    serving = np.empty(len(ue_xy), int)
    for u, (x, y) in enumerate(ue_xy):
        site = min(sites, key=lambda s: np.hypot(x - sites[s][0][0], y - sites[s][0][1]))
        (sx, sy), mine = sites[site]
        bearing = np.degrees(np.arctan2(y - sy, x - sx))
        off = [abs((bearing - sector_az[i] + 180) % 360 - 180) for i in mine]
        serving[u] = mine[int(np.argmin(off))]
    return serving


def placement(rx, xy, plan_seed, fading_seed, serving_of=None, params=None):
    """Every combination on one placement. serving_of: {association: serving} to override twin/alloc's (custom
    towers' nearest site). Returns the page's per-placement block and the per-combination metrics."""
    params = params or P.AllocParams()
    out = {}
    for assoc in P.ASSOCIATIONS:
        combos = [c for c in COMBOS if c[0] == assoc]
        out.update(run_placement(rx, xy, combos, params, plan_seed, fading_seed,
                                 serving=(serving_of or {}).get(assoc)))
    classes, owners = prb_maps(rx, xy, params, plan_seed, fading_seed, serving_of)
    key = "/".join
    block = dict(
        ue_xy=[[round(float(x), 1), round(float(y), 1)] for x, y in xy],
        serving={a: np.asarray(out[(a, P.PLANS[0], P.SCHEDULERS[0])]["serving"]).tolist() for a in P.ASSOCIATIONS},
        throughput_mbps={key(c): [round(float(v), 3) for v in out[c]["throughput_mbps"]] for c in COMBOS},
        sinr_db={key(c): [None if np.isnan(v) else round(float(v), 1) for v in out[c]["sinr_db"]] for c in COMBOS},
        prb_class={f"{a}/{p}": b64(v) for (a, p), v in classes.items()},
        owner_tti1={key(c): b64(v) for c, v in owners.items()})
    return block, {c: metrics(r, P.SUMLOG_FLOOR_MBPS) for c, r in out.items()}, out
