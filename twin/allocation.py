"""
Who serves each UE, and which PRBs it gets: the two baselines (B1, B2) and the twin strategy.

The allocation itself now lives in twin/alloc/ (association x PRB plan x scheduler, every parameter in
twin/alloc/params.py). This module keeps the original interface used by tasks 3-7 and 10, and gives exactly the
same results as before (tests/test_legacy.py checks it bit for bit against a snapshot of the old code):
  B1   = nearest site + fixed PRBs     (alloc: nearest     x reuse1_fixed  x equal)
  B2   = nearest site + random PRBs    (alloc: nearest     x reuse1_random x equal)
  Twin = strongest sector + coloured   (alloc: best_server x colouring     x equal)
Each UE needs PRBS_PER_UE PRBs (partial load). A PRB plan is an array owner[sector, prb]: the UE that uses that
PRB in that sector, or -1 if the sector leaves it empty. evaluate() turns a plan into SINR and throughput per UE.
"""
import numpy as np

from twin.scene import NUM_PRB
from twin.alloc.params import AllocParams, PAPER_PRBS_PER_UE
from twin.alloc.association import nearest_sector, strongest_sector          # noqa: F401 (re-exported)
from twin.alloc import prb_plan
from twin.alloc.scheduler import share, equal_share                           # noqa: F401 (re-exported)
from twin.alloc.engine import evaluate                                        # noqa: F401 (re-exported)

PRBS_PER_UE = PAPER_PRBS_PER_UE                 # each UE needs 12 PRBs (4.3 MHz); a sector has 273
_PARAMS = AllocParams()


def prbs_needed(n_ues):
    """PRBs a sector uses for n UEs: 12 each, but never more than the 273 it has."""
    return prb_plan.needed(n_ues, PRBS_PER_UE, NUM_PRB)


def _owner(plan_fn, serving, rx_mw, n_sectors, rng=None):
    active = np.ones(n_sectors, bool)
    rx = rx_mw if rx_mw is not None else np.ones((len(serving), n_sectors))
    plan = plan_fn(serving, rx, active, PRBS_PER_UE, rng, _PARAMS, NUM_PRB)
    return equal_share(plan, serving)


def fixed_prbs(serving, n_sectors):
    """B1: every sector counts from PRB 0, so UE 1 of each sector gets PRBs 0-11, UE 2 gets 12-23, ..."""
    return _owner(prb_plan.reuse1_fixed, serving, None, n_sectors)


def random_prbs(serving, n_sectors, rng):
    """B2: every sector picks the PRBs it needs at random."""
    return _owner(prb_plan.reuse1_random, serving, None, n_sectors, rng)


def coordinated_prbs(serving, rx_mw, n_sectors):
    """Twin: strongly interfering sectors get different PRBs (greedy colouring on the interference graph)."""
    return _owner(prb_plan.colouring, serving, rx_mw, n_sectors)


def run(strategy, rx_mw, ue_xy, active=None, rng=None, serving=None):
    """
    One strategy, start to finish: B1, B2 or Twin. Pass serving to fix who serves each UE (task 5 does this for
    the walking UE, whose serving sector follows the A3 handover rule).
    """
    active = np.ones(rx_mw.shape[1], bool) if active is None else np.asarray(active)
    S = rx_mw.shape[1]
    if serving is None:
        serving = strongest_sector(rx_mw, active) if strategy == "Twin" else nearest_sector(ue_xy, active)
    if strategy == "B1":                                                     # nearest site + fixed PRBs
        owner = fixed_prbs(serving, S)
    elif strategy == "B2":                                                   # nearest site + random PRBs
        owner = random_prbs(serving, S, rng or np.random.default_rng(0))
    else:                                                                    # Twin: strongest + coordinated PRBs
        owner = coordinated_prbs(serving, rx_mw, S)
    owner[~active] = -1                                                      # a switched-off sector sends nothing
    return evaluate(owner, rx_mw, serving)
