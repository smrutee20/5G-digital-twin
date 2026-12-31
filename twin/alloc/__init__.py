"""
Pluggable radio resource allocation:  association  x  inter-cell PRB plan  x  intra-cell scheduler.
Every parameter is in twin/alloc/params.py. The paper's three strategies are three corners of the grid:
  Fixed (B1)  = nearest      x reuse1_fixed  x equal
  Random (B2) = nearest      x reuse1_random x equal
  Twin        = best_server  x colouring     x equal
and twin/allocation.run() still runs them exactly as before (static evaluation, bit for bit).

  run_placement(rx_mw, ue_xy, combos, params, plan_seed, fading_seed)  every combination on one placement, all
                                                                       sharing the same fading draws
  run_combo(...)                                                       one combination
"""
import numpy as np

from twin.scene import NUM_PRB
from twin.alloc.params import AllocParams
from twin.alloc.association import ASSOCIATIONS
from twin.alloc.prb_plan import PLANS, SectorPlan
from twin.alloc.scheduler import SCHEDULERS, equal_share
from twin.alloc.engine import evaluate, simulate, metrics


def make_plan(assoc, plan, rx_mw, ue_xy, active, params, plan_seed, serving=None, n_prb=NUM_PRB):
    """Serving sectors and the SectorPlan of one (association, PRB plan). The plan's rng is
    np.random.default_rng(plan_seed), fresh for every plan, as task 6 gives B2 default_rng(drop)."""
    active = np.ones(rx_mw.shape[1], bool) if active is None else np.asarray(active, bool)
    if serving is None:
        serving = ASSOCIATIONS[assoc](ue_xy, rx_mw, active)
    p = PLANS[plan](serving, rx_mw, active, params.prbs_per_ue, np.random.default_rng(plan_seed), params, n_prb)
    return serving, p


def run_placement(rx_mw, ue_xy, combos, params=None, plan_seed=0, fading_seed=0, active=None, serving=None):
    """combos: list of (association, plan, scheduler). Returns {combo: result} from the slotted simulation."""
    params = params or AllocParams()
    setups = {}
    for assoc, plan, sched in combos:
        if (assoc, plan) not in setups:
            setups[assoc, plan] = (*make_plan(assoc, plan, rx_mw, ue_xy, active, params, plan_seed, serving), [])
        setups[assoc, plan][2].append(sched)
    out = simulate(rx_mw, setups, params, fading_seed)
    return {(a, p, s): out[(a, p), s] for a, p, s in combos}


def run_combo(assoc, plan, sched, rx_mw, ue_xy, params=None, plan_seed=0, fading_seed=0, active=None, serving=None):
    return run_placement(rx_mw, ue_xy, [(assoc, plan, sched)], params, plan_seed, fading_seed, active,
                         serving)[assoc, plan, sched]


def run_static(assoc, plan, rx_mw, ue_xy, params=None, plan_seed=0, active=None, serving=None):
    """The paper's static evaluation (equal share, no fading, one snapshot) of any (association, plan)."""
    params = params or AllocParams()
    serving, p = make_plan(assoc, plan, rx_mw, ue_xy, active, params, plan_seed, serving)
    return evaluate(equal_share(p, serving), rx_mw, serving)
