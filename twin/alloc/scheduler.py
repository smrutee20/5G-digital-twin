"""
Intra-cell schedulers: which of a sector's UEs gets each PRB the sector transmits on.

  equal  the paper's rule: each UE a fixed, contiguous, equal block of the sector's PRBs (of its band, with FFR/SFR),
         the same in every TTI
  maxci  max C/I: per PRB and TTI, the eligible UE with the highest instantaneous rate (ties: the higher SINR)
  rr     round robin: per TTI, each sector deals its PRBs (per band, with FFR/SFR) to its UEs in turn, the first
         UE moving on by one every TTI; not channel-aware, so the fair baseline for PF and max-C/I
  pf     proportional fair: per PRB and TTI, the eligible UE with the highest r(u,k,t) / R_u(t), where R_u is the
         UE's exponentially averaged throughput, R_u <- (1 - 1/tc) R_u + (1/tc) r_u(t), updated after every TTI

A scheduler object has assign(sinr, rate, eligible, serving, occupied) -> owner[S, K] (UE index, -1 = nobody) and
update(rate_per_ue_bps) after every TTI. sinr and rate are [U, K] for the current TTI (rate in bit/s on that PRB).
"""
import numpy as np

from twin.alloc.prb_plan import ANY, CENTRE, EDGE


def share(row, prbs, ues):
    """Give the PRBs listed in prbs to the UEs in ues, in equal contiguous blocks (the original allocation.share)."""
    row[prbs] = ues[np.arange(len(prbs)) * len(ues) // len(prbs)]


def equal_share(plan, serving):
    """owner[S, K] of the equal-share rule. Without zones this is exactly the original allocation."""
    S, K = plan.occupied.shape
    owner = -np.ones((S, K), int)
    zoned = bool((plan.zone != ANY).any())
    for s in range(S):
        ues_s = np.where(serving == s)[0]
        if not len(ues_s):
            continue
        groups = [(ues_s, np.where(plan.occupied[s])[0])] if not zoned else [
            (ues_s[plan.zone[ues_s] == z], np.where(plan.occupied[s] & (plan.band[s] == z))[0]) for z in (CENTRE, EDGE)]
        for ues, prbs in groups:
            if len(ues) and len(prbs):
                share(owner[s], prbs, ues)
    return owner


class Equal:
    """Static: the equal-share plan in every TTI."""
    name = "equal"

    def __init__(self, plan, serving, params):
        self.owner = equal_share(plan, serving)

    def assign(self, sinr, rate, eligible, serving, occupied):
        return self.owner

    def update(self, rate_per_ue_bps):
        pass


def _argmax_per_sector(metric, eligible, serving, occupied):
    """owner[S, K]: per sector and occupied PRB, the eligible UE of that sector with the largest metric."""
    S, K = occupied.shape
    owner = -np.ones((S, K), int)
    m = np.where(eligible, metric, -np.inf)
    for s in range(S):
        ues = np.where(serving == s)[0]
        ks = np.where(occupied[s])[0]
        if not len(ues) or not len(ks):
            continue
        sub = m[np.ix_(ues, ks)]
        best = np.argmax(sub, axis=0)
        ok = np.isfinite(sub[best, np.arange(len(ks))])                  # a PRB nobody may use stays empty
        owner[s, ks[ok]] = ues[best[ok]]
    return owner


class RoundRobin:
    """Per TTI: PRB i of a sector's group goes to UE (i + t) mod n, so every UE gets the same number of PRBs (+-1)
    in every TTI, on PRBs that change from TTI to TTI. Ignores the channel."""
    name = "rr"

    def __init__(self, plan, serving, params):
        S, K = plan.occupied.shape
        zoned = bool((plan.zone != ANY).any())
        self.groups = []                                                   # (PRBs, UEs) per sector and band
        for s in range(S):
            ues_s = np.where(serving == s)[0]
            if not len(ues_s):
                continue
            if zoned:
                for z in (CENTRE, EDGE):
                    ues, prbs = ues_s[plan.zone[ues_s] == z], np.where(plan.occupied[s] & (plan.band[s] == z))[0]
                    if len(ues) and len(prbs):
                        self.groups.append((s, prbs, ues))
            elif plan.occupied[s].any():
                self.groups.append((s, np.where(plan.occupied[s])[0], ues_s))
        self.shape, self.t = (S, K), 0

    def assign(self, sinr, rate, eligible, serving, occupied):
        owner = -np.ones(self.shape, int)
        for s, prbs, ues in self.groups:
            owner[s, prbs] = ues[(np.arange(len(prbs)) + self.t) % len(ues)]
        return owner

    def update(self, rate_per_ue_bps):
        self.t += 1


class MaxCI:
    """Per PRB, the UE with the highest instantaneous rate; SINR is monotone in rate and breaks ties at top CQI."""
    name = "maxci"

    def __init__(self, plan, serving, params):
        pass

    def assign(self, sinr, rate, eligible, serving, occupied):
        return _argmax_per_sector(sinr, eligible, serving, occupied)

    def update(self, rate_per_ue_bps):
        pass


class PF:
    """Per PRB, argmax r(u,k,t) / R_u(t); R_u is an EWMA of the UE's throughput with window tc TTIs."""
    name = "pf"

    def __init__(self, plan, serving, params):
        self.avg = np.full(len(serving), float(params.pf_initial_rate_bps))
        self.a = 1.0 / params.pf_tc

    def assign(self, sinr, rate, eligible, serving, occupied):
        return _argmax_per_sector(rate / self.avg[:, None], eligible, serving, occupied)

    def update(self, rate_per_ue_bps):
        self.avg = (1 - self.a) * self.avg + self.a * rate_per_ue_bps


SCHEDULERS = {"equal": Equal, "rr": RoundRobin, "maxci": MaxCI, "pf": PF}
