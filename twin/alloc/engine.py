"""
Turning an allocation into SINR and throughput.

  evaluate()  the paper's static evaluation of one owner[S, K] plan (unchanged from twin/allocation.py): one
              snapshot, no fading, every PRB of a UE at its large-scale SINR.
  simulate()  the slotted simulation: params.ttis TTIs, Rayleigh fast fading per link, PRB and TTI on top of the
              ray-traced large-scale power, and a scheduler deciding every TTI. Several (serving, plan, scheduler)
              setups of the same placement share every fading draw (common random numbers).

Interference on a PRB comes from every other sector that transmits on it (plan.occupied), at that sector's power
on the PRB (plan.power), whichever of its UEs it serves; so the SINR of every (UE, PRB) is known before scheduling.
"""
import numpy as np

from twin.radio import noise_mw, bits_per_prb, to_db, to_mw, SLOT_S, CQI_MIN_SINR_DB, CQI_EFFICIENCY, OVERHEAD, BLER
from twin.alloc.scheduler import SCHEDULERS


# ------------------------------------------------------------------ the paper's static evaluation (unchanged)
def evaluate(owner, rx_mw, serving):
    """SINR, interference and throughput of every UE for a PRB plan (rx_mw = power per PRB, [UE, sector])."""
    on = owner >= 0                                                           # [sector, PRB]: who transmits where
    total = rx_mw @ on                                                        # [UE, PRB]: all power received
    U = len(serving)
    sinr_db, interference_dbm, throughput = np.full(U, np.nan), np.full(U, np.nan), np.zeros(U)
    for u in range(U):
        prbs = np.where(owner[serving[u]] == u)[0]                           # this UE's PRBs
        if not len(prbs):
            continue                                                          # no PRB left: 0 Mbps
        signal = rx_mw[u, serving[u]]
        interference = total[u, prbs] - signal
        sinr = to_db(signal / (interference + noise_mw()))
        throughput[u] = bits_per_prb(sinr).sum() / SLOT_S / 1e6
        sinr_db[u] = to_db(np.mean(10 ** (sinr / 10)))
        interference_dbm[u] = to_db(np.mean(interference))
    loaded = np.isin(np.arange(len(owner)), serving)                         # sectors that serve someone
    return dict(serving=serving, sinr_db=sinr_db, interference_dbm=interference_dbm, throughput_mbps=throughput,
                prb_utilisation=on[loaded].mean(), prb_plan=owner)


# ------------------------------------------------------------------ the slotted simulation
_CQI_MIN_LIN = (10 ** (CQI_MIN_SINR_DB / 10)).astype(np.float32)
_BITS = np.r_[0.0, CQI_EFFICIENCY * 12 * 14 * (1 - OVERHEAD) * (1 - BLER)].astype(np.float32)


def bits_linear(sinr_lin):
    """twin.radio.bits_per_prb, on linear SINR (the same CQI thresholds, compared without a log)."""
    return _BITS[np.searchsorted(_CQI_MIN_LIN, sinr_lin, side="right")]


class _Setup:
    """One (serving, plan) of a placement, and the schedulers run on it."""

    def __init__(self, rx, serving, plan, schedulers, params):
        U, S = rx.shape
        self.serving, self.plan = serving, plan
        self.u = np.arange(U)
        self.P = (plan.power * plan.occupied).astype(np.float32)            # [S, K] transmitted power factor
        self.rx_int = rx.astype(np.float32).copy()
        self.rx_int[self.u, serving] = 0                                    # interferers only (no cancellation)
        self.rx_sig = rx[self.u, serving].astype(np.float32)
        self.eligible = plan.eligible(serving)
        self.occupied = plan.occupied
        loaded = np.isin(np.arange(S), serving)
        self.loaded_prbs = plan.occupied[loaded].size
        self.scheds = {name: SCHEDULERS[name](plan, serving, params) for name in schedulers}
        self.acc = {name: dict(bits=np.zeros(U), sinr=np.zeros(U), intf=np.zeros(U), n=np.zeros(U), used=0)
                    for name in schedulers}
        self._static = None

    def channel(self, h):
        """[U, K] SINR (linear), interference (mW) and rate (bits per slot) for this TTI's fading h [U, S, K]."""
        if h is None:
            if self._static is None:
                intf = self.rx_int @ self.P
                sig = self.rx_sig[:, None] * self.P[self.serving]
                self._static = self._finish(sig, intf)
            return self._static
        intf = np.matmul(self.rx_int[:, None, :], h * self.P[None])[:, 0, :]
        sig = self.rx_sig[:, None] * h[self.u, self.serving] * self.P[self.serving]
        return self._finish(sig, intf)

    @staticmethod
    def _finish(sig, intf):
        sinr = sig / (intf + np.float32(noise_mw()))
        return sinr, intf, bits_linear(sinr)

    def step(self, h):
        sinr, intf, bits = self.channel(h)
        for name, sched in self.scheds.items():
            owner = sched.assign(sinr, bits / SLOT_S, self.eligible, self.serving, self.occupied)
            s_idx, k_idx = np.nonzero(owner >= 0)
            u_idx = owner[s_idx, k_idx]
            a = self.acc[name]
            U = len(self.u)
            served = np.bincount(u_idx, bits[u_idx, k_idx], minlength=U)
            a["bits"] += served
            a["sinr"] += np.bincount(u_idx, sinr[u_idx, k_idx], minlength=U)
            a["intf"] += np.bincount(u_idx, intf[u_idx, k_idx], minlength=U)
            a["n"] += np.bincount(u_idx, minlength=U)
            a["used"] += len(u_idx)
            sched.update(served / SLOT_S)

    def results(self, T):
        out = {}
        for name, a in self.acc.items():
            with np.errstate(invalid="ignore", divide="ignore"):
                mean_sinr = np.where(a["n"] > 0, a["sinr"] / np.maximum(a["n"], 1), np.nan)
                mean_intf = np.where(a["n"] > 0, a["intf"] / np.maximum(a["n"], 1), np.nan)
            out[name] = dict(serving=self.serving, throughput_mbps=a["bits"] / (T * SLOT_S) / 1e6,
                             sinr_db=np.where(np.isnan(mean_sinr), np.nan, to_db(mean_sinr)),
                             interference_dbm=np.where(np.isnan(mean_intf), np.nan, to_db(mean_intf)),
                             prb_utilisation=a["used"] / (T * max(self.loaded_prbs, 1)))
        return out


def simulate(rx_mw, setups, params, seed):
    """
    setups: {key: (serving, plan, [scheduler names])}, all on the same placement (rx_mw [U, S] power per PRB).
    Returns {(key, scheduler): result}, result as evaluate() (per-UE arrays, averaged over the TTIs).
    """
    U, S = rx_mw.shape
    K = next(iter(setups.values()))[1].occupied.shape[1]
    run = {key: _Setup(rx_mw, serving, plan, scheds, params) for key, (serving, plan, scheds) in setups.items()}
    rng = np.random.default_rng(seed)
    for _ in range(params.ttis):
        h = rng.standard_exponential((U, S, K), dtype=np.float32) if params.fading else None
        for st in run.values():
            st.step(h)
    return {(key, name): r for key, st in run.items() for name, r in st.results(params.ttis).items()}


# ------------------------------------------------------------------ metrics
def metrics(result, sumlog_floor_mbps=1e-3):
    """The KPIs of the allocation study, from one result (one placement)."""
    thr = np.asarray(result["throughput_mbps"], float)
    total_sq = (thr ** 2).sum()
    return {
        "mean throughput (Mbps)": float(thr.mean()),
        "5th-percentile throughput (Mbps)": float(np.percentile(thr, 5)),
        "median throughput (Mbps)": float(np.median(thr)),
        "Jain's index": float(thr.sum() ** 2 / (len(thr) * total_sq)) if total_sq > 0 else float("nan"),
        "sum-log throughput": float(np.log(np.maximum(thr, sumlog_floor_mbps)).sum()),
        # as twin/radio.kpis: a UE below -20 dB counts as -20 dB; a UE with no PRB has no SINR
        "mean SINR (dB)": float(np.nanmean(np.maximum(result["sinr_db"], -20))),
        "mean interference (dBm per PRB)": float(to_db(np.nanmean(to_mw(result["interference_dbm"])))),
        "PRB utilisation (%)": float(100 * result["prb_utilisation"]),
    }
