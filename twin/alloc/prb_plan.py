"""
Inter-cell PRB plans: on which PRBs each sector transmits, at what power, and which of its UEs may use them.
A plan does not decide which UE gets which PRB: that is the intra-cell scheduler's job (scheduler.py). Because every
UE of a sector receives that sector at the same power, the interference on every PRB is fixed by the plan alone,
so plan and scheduler can be chosen independently.

Every plan has the signature  plan(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb) -> SectorPlan.
reuse1_fixed, reuse1_random and colouring are the paper's Fixed (B1), Random (B2) and Twin PRB rules, unchanged
(the same PRBs, the same random draws), with the intra-cell equal share taken out into scheduler.equal_share.
"""
from dataclasses import dataclass

import numpy as np

import config
from twin import radio
from twin.scene import NUM_PRB

ANY, CENTRE, EDGE = 0, 1, 2                     # SectorPlan.band (which UEs may use a PRB) and SectorPlan.zone


@dataclass
class SectorPlan:
    occupied: np.ndarray                         # [S, K] bool: the sector transmits on the PRB
    power: np.ndarray                            # [S, K] float: power relative to full (1 = 46 dBm / 273 per PRB)
    band: np.ndarray                             # [S, K] int8: ANY, CENTRE or EDGE UEs may use the PRB
    zone: np.ndarray                             # [U] int8: ANY (no zones), CENTRE or EDGE

    def eligible(self, serving):
        """[U, K] bool: the UE's sector transmits on the PRB and the UE's zone may use it."""
        band = self.band[serving]
        z = self.zone[:, None]
        return self.occupied[serving] & ((band == ANY) | (band == z))


def needed(n_ues, prbs_per_ue, available):
    """PRBs a sector (or a band of it) uses for n UEs: prbs_per_ue each, never more than it has."""
    return min(n_ues * prbs_per_ue, available)


def _empty(S, U, n_prb):
    return SectorPlan(np.zeros((S, n_prb), bool), np.ones((S, n_prb)), np.zeros((S, n_prb), np.int8),
                      np.zeros(U, np.int8))


# ------------------------------------------------------------------ reuse-1 (the paper's baselines)
def reuse1_fixed(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb=NUM_PRB):
    """B1: every sector counts from PRB 0, so neighbouring sectors always use the same PRBs."""
    S = rx_mw.shape[1]
    plan = _empty(S, len(serving), n_prb)
    for s in range(S):
        n = np.sum(serving == s)
        if n:
            plan.occupied[s, :needed(n, prbs_per_ue, n_prb)] = True
    return _finish(plan, active)


def reuse1_random(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb=NUM_PRB):
    """B2: every sector picks the PRBs it needs at random (rng is drawn exactly as the original random_prbs)."""
    S = rx_mw.shape[1]
    plan = _empty(S, len(serving), n_prb)
    for s in range(S):
        n = np.sum(serving == s)
        if n:
            plan.occupied[s, np.sort(rng.permutation(n_prb)[:needed(n, prbs_per_ue, n_prb)])] = True
    return _finish(plan, active)


# ------------------------------------------------------------------ the twin's graph colouring
def coupling(serving, rx_mw):
    """W[s, t] (paper Eq. 1): for each UE of s the power from t over the power from s, both directions added."""
    S = rx_mw.shape[1]
    W = np.zeros((S, S))
    for u, i in enumerate(serving):
        W[i] += rx_mw[u] / rx_mw[u, i]
    np.fill_diagonal(W, 0)
    return W + W.T


def colouring(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb=NUM_PRB):
    """Twin: the busiest sector picks first; each next one takes the PRBs least used by the sectors it couples with."""
    S = rx_mw.shape[1]
    W = coupling(serving, rx_mw)
    plan = _empty(S, len(serving), n_prb)
    used = np.zeros((S, n_prb))
    for s in sorted(range(S), key=lambda s: -np.sum(serving == s)):
        n = np.sum(serving == s)
        if not n:
            continue
        cost = W[s] @ used
        chosen = np.sort(np.argsort(cost, kind="stable")[:needed(n, prbs_per_ue, n_prb)])
        plan.occupied[s, chosen] = True
        used[s, chosen] = 1
    return _finish(plan, active)


# ------------------------------------------------------------------ FFR and SFR
def edge_ues(serving, rx_mw, active, threshold_db):
    """Cell-edge UEs: wideband SINR with every active sector on every PRB (full reuse-1) below the threshold."""
    return radio.sinr_all_on_db(rx_mw, serving, active) < threshold_db


def subband_of_sector(serving, rx_mw, params):
    """Sub-band (0, 1, 2) of every sector: see params.subband_assignment."""
    S = rx_mw.shape[1]
    if params.subband_assignment == "colouring":
        W, colour = coupling(serving, rx_mw), -np.ones(S, int)
        for s in sorted(range(S), key=lambda s: -np.sum(serving == s)):
            colour[s] = int(np.argmin([W[s, colour == c].sum() for c in range(3)]))
        return colour
    if params.subband_assignment != "site_index":
        raise ValueError(params.subband_assignment)
    sec = config.sectors()
    if len(sec) != S:                                                    # a toy case (tests): sector number mod 3
        return np.arange(S) % 3
    return np.array([sorted(t["az"] for t in sec if t["site"] == s["site"]).index(s["az"]) for s in sec])


def _pick(prbs, n, rng, how):
    """n PRBs out of a band: at random, or from its start."""
    if how == "random":
        return np.sort(rng.permutation(prbs)[:n])
    if how == "fixed":
        return prbs[:n]
    raise ValueError(how)


def _zoned(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb, threshold_db, bands):
    """Shared by FFR and SFR. bands(s) -> (centre PRBs, edge PRBs, power per PRB of sector s)."""
    S = rx_mw.shape[1]
    plan = _empty(S, len(serving), n_prb)
    edge = edge_ues(serving, rx_mw, active, threshold_db)
    plan.zone[:] = np.where(edge, EDGE, CENTRE)
    for s in range(S):
        centre_prbs, edge_prbs, power = bands(s)
        plan.power[s] = power
        plan.band[s] = ANY                       # PRBs of neither band are never occupied
        plan.band[s, centre_prbs] = CENTRE
        plan.band[s, edge_prbs] = EDGE
        for zone, prbs in ((CENTRE, centre_prbs), (EDGE, edge_prbs)):
            n = np.sum((serving == s) & (plan.zone == zone))
            if n:
                plan.occupied[s, _pick(prbs, needed(n, prbs_per_ue, len(prbs)), rng, params.within_band)] = True
    return _finish(plan, active)


def ffr(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb=NUM_PRB):
    """Strict FFR: centre UEs on the common band (reuse-1), edge UEs on the sector's own edge sub-band (reuse-3)."""
    n_common = int(round((1 - params.ffr_edge_fraction) * n_prb))
    common = np.arange(n_common)
    subbands = np.array_split(np.arange(n_common, n_prb), 3)
    sb = subband_of_sector(serving, rx_mw, params)
    return _zoned(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb, params.ffr_edge_sinr_db,
                  lambda s: (common, subbands[sb[s]], np.ones(n_prb)))


def sfr(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb=NUM_PRB):
    """SFR: edge UEs on the sector's major sub-band at full power, centre UEs on the other two at reduced power."""
    subbands = np.array_split(np.arange(n_prb), 3)
    sb = subband_of_sector(serving, rx_mw, params)
    low = 10 ** (params.sfr_power_ratio_db / 10)

    def bands(s):
        major = subbands[sb[s]]
        minor = np.setdiff1d(np.arange(n_prb), major)
        power = np.full(n_prb, low)
        power[major] = 1.0
        return minor, major, power
    return _zoned(serving, rx_mw, active, prbs_per_ue, rng, params, n_prb, params.sfr_edge_sinr_db, bands)


def _finish(plan, active):
    plan.occupied[~np.asarray(active, bool)] = False                     # a switched-off sector sends nothing
    return plan


PLANS = {"reuse1_fixed": reuse1_fixed, "reuse1_random": reuse1_random, "colouring": colouring, "ffr": ffr, "sfr": sfr}
