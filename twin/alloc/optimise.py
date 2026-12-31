"""
Optimisation baselines for the inter-cell PRB plan, all for the colouring's own problem (prb_plan.colouring):

    give each sector s exactly d_s = min(prbs_per_ue x UEs(s), K) of the K PRBs, minimising
    J = sum over PRBs k of sum_{s<t} W_st x_sk x_tk          (W: prb_plan.coupling, paper Eq. 1, symmetric)

  objective(occupied, W)      J of a plan
  ilp(...)                    the exact optimum. The problem is the minimum-interference frequency assignment problem
                              (MI-FAP) of Aardal et al. (2007, Sect. 3.4, eq. 39, with the multiplicity constraints eq. 1)
                              with co-channel penalties only (p_vwfg = W_vw if f = g) and every PRB available to every
                              sector. Before fading the PRBs are interchangeable, so a plan is fully
                              described by n_S = the number of PRBs used by exactly the sectors in S (every subset S of
                              the loaded sectors): sum_{S contains s} n_S = d_s, sum_S n_S <= K, minimise
                              sum_S n_S c_S with c_S = sum_{s<t in S} W_st. Integer program solved by HiGHS
                              (scipy.optimize.milp) to a proven optimum; then each subset gets a contiguous run of PRBs.
  anneal(...)                 simulated annealing with Kirkpatrick et al.'s (1983) Metropolis rule and staged schedule
                              (move: one sector swaps one of its PRBs for one it does not use); to freezing, or
                              compressed into a wall-clock budget; best plan seen
  coupling_order(...)         greedy in a coupling order (not Brelaz's saturation degree): next the unplaced sector with
                              the largest total coupling
                              to the sectors already placed (ties: total coupling, then load); the same least-cost PRB
                              rule as the colouring
  cre_association(...)        load-aware cell range expansion: best server, then +bias_db on every sector with fewer
                              UEs than the mean, re-associated once
Every plan function returns (SectorPlan, info dict with objective and runtime).
"""
import itertools
import time

import numpy as np

from twin.alloc.prb_plan import _empty, _finish, coupling, needed


def demands(serving, S, prbs_per_ue, n_prb):
    return np.array([needed(int(np.sum(serving == s)), prbs_per_ue, n_prb) for s in range(S)])


def objective(occupied, W):
    x = occupied.astype(float)                                          # [S, K]
    return float(0.5 * np.einsum("sk,st,tk->", x, W, x))


def _plan_from(occupied, serving, active, n_prb):
    p = _empty(occupied.shape[0], len(serving), n_prb)
    p.occupied[:] = occupied
    return _finish(p, active)


def ilp(serving, rx_mw, active, prbs_per_ue, n_prb, time_limit=60.0):
    from scipy.optimize import Bounds, LinearConstraint, milp
    t0 = time.perf_counter()
    S = rx_mw.shape[1]
    W = coupling(serving, rx_mw)
    d = demands(serving, S, prbs_per_ue, n_prb)
    L = [s for s in range(S) if d[s] > 0 and active[s]]
    subsets = [c for r in range(1, len(L) + 1) for c in itertools.combinations(L, r)]
    cost = np.array([sum(W[a, b] for a, b in itertools.combinations(c, 2)) for c in subsets])
    A = np.array([[1.0 if s in c else 0.0 for c in subsets] for s in L])
    cons = [LinearConstraint(A, d[L], d[L]), LinearConstraint(np.ones((1, len(subsets))), 0, n_prb)]
    res = milp(cost, constraints=cons, integrality=np.ones(len(subsets)), bounds=Bounds(0, n_prb),
               options=dict(time_limit=time_limit, mip_rel_gap=0.0, disp=False))
    n = np.round(res.x).astype(int)
    occ = np.zeros((S, n_prb), bool)
    k = 0
    for c, m in zip(subsets, n):
        if m:
            occ[list(c), k:k + m] = True
            k += m
    plan = _plan_from(occ, serving, active, n_prb)
    return plan, dict(objective=objective(plan.occupied, W), lp_objective=float(res.fun), status=res.message,
                      optimal=bool(res.success and res.status == 0), runtime_s=time.perf_counter() - t0,
                      variables=len(subsets))


def _start_temperature(C, L, occ, free, rng, accept, probes=500):
    """Kirkpatrick et al. (1983, p. 675): start hot enough that essentially all moves are accepted. Here: the T at which
    uphill moves are accepted with mean probability `accept` (bisection on log T over `probes` random moves)."""
    up = []
    for _ in range(probes):
        s = L[rng.integers(len(L))]
        a, b = occ[s][rng.integers(len(occ[s]))], free[s][rng.integers(len(free[s]))]
        dl = C[s, b] - C[s, a]
        if dl > 0:
            up.append(dl)
    if not up:
        return 1e-9
    up = np.array(up)
    lo, hi = np.log(up.min() * 1e-3), np.log(up.max() * 1e6)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if np.exp(-up / np.exp(mid)).mean() < accept else (lo, mid)
    return float(np.exp(hi))


def anneal(serving, rx_mw, active, prbs_per_ue, n_prb, budget_s=None, seed=0, stages=None, ratio=0.9, accept0=0.95,
           accepted_per_element=10, attempts_per_element=100, frozen_after=3, max_stages=400):
    """
    Simulated annealing after Kirkpatrick, Gelatt & Vecchi (Science 1983): Metropolis acceptance exp(-dJ/T) (p. 672);
    the schedule of their logic-partitioning example (p. 675): start where essentially all moves are accepted
    (here 95 % of uphill moves), cool in stages T <- ratio * T with ratio 0.9, and at each temperature attempt moves
    until accepted_per_element x N have been accepted or attempts_per_element x N attempted (N = the number of
    elements = sum of demands, one per assigned sector-PRB pair); frozen when the acceptance target is missed at
    frozen_after successive temperatures. Move: a random sector swaps a random PRB it uses for a random PRB it does
    not (keeps every demand; the random 1-exchange of Aardal et al. 2007, Sect. 5.4). Returns the best plan seen.

    budget_s None: run to freezing (max_stages as a guard). budget_s given: the same schedule compressed into a
    wall-clock budget: `stages` temperatures (the number the full run needed; 60 if not given), each lasting budget_s / stages
    seconds or until its acceptance target, whichever first; no freezing test.
    """
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    S = rx_mw.shape[1]
    W = coupling(serving, rx_mw)
    d = demands(serving, S, prbs_per_ue, n_prb)
    L = [s for s in range(S) if 0 < d[s] < n_prb and active[s]]        # a sector using every PRB has no move
    x = np.zeros((S, n_prb), bool)
    occ, free = {}, {}
    for s in range(S):
        if d[s] and active[s]:
            p = rng.permutation(n_prb)
            x[s, p[:d[s]]] = True
            occ[s], free[s] = list(p[:d[s]]), list(p[d[s]:])
    C = W @ x.astype(float)                                             # C[s, k]: coupling of s to the others on k
    J = objective(x, W)
    best_J, best_x = J, x.copy()
    if not L:
        return _plan_from(x, serving, active, n_prb), dict(objective=J, runtime_s=time.perf_counter() - t0, moves=0,
                                                           stages=0, T0=0.0, frozen=True)
    T0 = _start_temperature(C, L, occ, free, rng, accept0)
    N = int(sum(d[s] for s in L))
    acc_target, att_cap = accepted_per_element * N, attempts_per_element * N
    Ls = np.array(L)
    T, moves, stage, missed, frozen = T0, 0, 0, 0, False
    n_stages = (stages or 60) if budget_s is not None else max_stages
    while stage < n_stages:
        stage_end = t0 + budget_s * (stage + 1) / n_stages if budget_s is not None else None
        acc = att = 0
        while acc < acc_target and att < att_cap:
            if stage_end is not None and att % 16 == 0 and time.perf_counter() >= stage_end:
                break
            s = int(Ls[rng.integers(len(Ls))])
            i, j = rng.integers(len(occ[s])), rng.integers(len(free[s]))
            a, b = occ[s][i], free[s][j]
            delta = C[s, b] - C[s, a]
            if delta <= 0 or rng.random() < np.exp(-delta / T):
                x[s, a], x[s, b] = False, True
                occ[s][i], free[s][j] = b, a
                C[:, a] -= W[:, s]
                C[:, b] += W[:, s]
                J += delta
                acc += 1
                if J < best_J - 1e-12:
                    best_J, best_x = J, x.copy()
            att += 1
        moves += att
        stage += 1
        if budget_s is None:
            missed = missed + 1 if acc < acc_target else 0
            if missed >= frozen_after:
                frozen = True
                break
        T *= ratio
    plan = _plan_from(best_x, serving, active, n_prb)
    return plan, dict(objective=objective(plan.occupied, W), runtime_s=time.perf_counter() - t0, moves=moves,
                      stages=stage, T0=T0, frozen=frozen)


def coupling_order(serving, rx_mw, active, prbs_per_ue, n_prb):
    t0 = time.perf_counter()
    S = rx_mw.shape[1]
    W = coupling(serving, rx_mw)
    d = demands(serving, S, prbs_per_ue, n_prb)
    plan = _empty(S, len(serving), n_prb)
    used = np.zeros((S, n_prb))
    todo = [s for s in range(S) if d[s] > 0]
    placed = []
    while todo:
        s = max(todo, key=lambda s: (W[s, placed].sum() if placed else 0.0, W[s].sum(), d[s]))
        cost = W[s] @ used
        chosen = np.sort(np.argsort(cost, kind="stable")[:d[s]])
        plan.occupied[s, chosen] = True
        used[s, chosen] = 1
        todo.remove(s); placed.append(s)
    plan = _finish(plan, active)
    return plan, dict(objective=objective(plan.occupied, W), runtime_s=time.perf_counter() - t0)


def colouring_timed(serving, rx_mw, active, prbs_per_ue, n_prb, params=None):
    from twin.alloc.prb_plan import colouring
    t0 = time.perf_counter()
    plan = colouring(serving, rx_mw, active, prbs_per_ue, None, params, n_prb)
    return plan, dict(objective=objective(plan.occupied, coupling(serving, rx_mw)), runtime_s=time.perf_counter() - t0)


def cre_association(rx_mw, active, bias_db):
    """Best server, then +bias_db on the sectors with fewer UEs than the mean, re-associated once."""
    act = np.asarray(active, bool)
    p = np.where(act, 10 * np.log10(np.maximum(rx_mw, 1e-30)), -np.inf)
    best = p.argmax(1)
    load = np.bincount(best, minlength=rx_mw.shape[1]).astype(float)
    light = act & (load < load[act].mean())
    return (p + np.where(light, bias_db, 0.0)).argmax(1)
