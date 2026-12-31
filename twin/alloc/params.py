"""
Every parameter of the pluggable allocation (twin/alloc/) and of its experiments (tasks/task11_alloc_experiments.py),
in one place. The radio constants it builds on (46 dBm per sector, 273 PRBs, 30 kHz, noise figure, CQI table,
0.5 ms slot) stay in twin/scene.py and twin/radio.py, because the ray tracing and the paper's results use them too.

A run is   association  x  inter-cell PRB plan  x  intra-cell scheduler   on the same placements of UEs:

  association   "nearest"      nearest site, then its sector that points at the UE (the paper's baselines)
                "best_server"  the sector with the highest ray-traced received power (the paper's twin)
  PRB plan      "reuse1_fixed" reuse-1, every sector counts its PRBs from PRB 0 (paper: Fixed / B1)
                "reuse1_random" reuse-1, every sector picks its PRBs at random (paper: Random / B2)
                "colouring"    greedy graph colouring on the ray-traced interference graph (paper: Twin)
                "ffr"          strict fractional frequency reuse (common band reuse-1, edge sub-bands reuse-3)
                "sfr"          soft frequency reuse (edge band at full power, the rest at reduced power)
  scheduler     "equal"        equal share: each UE a fixed contiguous block of the sector's PRBs (the paper)
                "rr"           round robin per TTI: PRBs dealt to the UEs in turn, start shifted every TTI
                               (not channel-aware: the fair baseline)
                "pf"           proportional fair, per PRB and TTI: argmax r(u,k,t) / R_u(t)
                "maxci"        max C/I, per PRB and TTI: the UE with the highest instantaneous rate
"""
from dataclasses import dataclass, field

# ------------------------------------------------------------------ load (how many PRBs each sector uses)
# Every UE asks for the same number of PRBs, so a sector with n UEs transmits on min(n x PRBs per UE, 273) PRBs
# (partial load: the PRBs it does not need stay empty and do not interfere). The paper uses 12 PRBs per UE, which
# with 100 UEs and 9 sectors fills about half the network (100 x 12 / (9 x 273) = 49 %).
# demand = share of the network's PRBs (9 x 273) that all UEs together ask for; PRBs per UE =
# round(demand x 9 x 273 / number of UEs), at least 1. 0.5 with 100 UEs gives 12, the paper's value.
PAPER_PRBS_PER_UE = 12


def prbs_per_ue(demand, n_ues, n_sectors=9, n_prb=273):
    return max(1, int(round(demand * n_sectors * n_prb / n_ues)))


@dataclass
class AllocParams:
    # ---- load
    prbs_per_ue: int = PAPER_PRBS_PER_UE

    # ---- slotted simulation (needed by PF and Max-C/I; equal share runs in it too, for a fair comparison)
    ttis: int = 1000                    # TTIs simulated per placement (one TTI = one 0.5 ms slot at 30 kHz)
    fading: bool = True                 # Rayleigh fast fading on top of the ray-traced large-scale power:
                                        # every UE-sector link, every PRB and every TTI gets an independent
                                        # exponential(1) power gain (block fading over 1 PRB x 1 TTI; mean 1,
                                        # so the ray-traced power is kept on average). Off: the channel is static.
    pf_tc: float = 100.0                # PF averaging window in TTIs: R_u <- (1 - 1/tc) R_u + (1/tc) r_u(t)
    pf_initial_rate_bps: float = 1e3    # R_u at t = 0 (small, so every UE is served early)

    # ---- edge / centre classification (FFR and SFR)
    # A UE is a cell-edge UE if its wideband SINR with every active sector on every PRB (full reuse-1,
    # twin/radio.sinr_all_on_db, from the large-scale powers) is below the threshold. The defaults make the share of
    # edge UEs about equal to the share of PRBs reserved for them: on the 2000 UEs of the 20 study drops (best
    # server) 14 % are below 0 dB (FFR gives the edge 30 of a sector's 212 PRBs = 14 %) and 39 % below 3 dB (SFR's
    # major band is 1/3 of the PRBs).
    ffr_edge_sinr_db: float = 0.0
    sfr_edge_sinr_db: float = 3.0

    # ---- strict FFR
    # PRBs 0 .. (1 - f) K - 1 are the common band (every sector, centre UEs only); the rest is split into 3 equal
    # sub-bands, and each sector uses one of them for its edge UEs (reuse-3). With f = 1/3: 182 common PRBs and
    # three sub-bands of 30 / 30 / 31.
    ffr_edge_fraction: float = 1 / 3

    # ---- SFR
    # The band is split into 3 equal sub-bands; each sector's major sub-band (its edge UEs) is sent at full power,
    # the other two (its centre UEs) at sfr_power_ratio_db below. Not renormalised: the sector's total power drops.
    sfr_power_ratio_db: float = -6.0

    # ---- which sub-band a sector gets (FFR edge band and SFR major band)
    # "site_index": the sector's number in azimuth order at its site (A1 -> sub-band 0, A2 -> 1, A3 -> 2; the
    #               classic 3-sector reuse-3 pattern), "colouring": greedy 3-colouring of the ray-traced
    #               interference graph (the sectors that couple most get different sub-bands)
    subband_assignment: str = "site_index"

    # ---- which PRBs a partly loaded sector uses inside an FFR / SFR band: "random" (as reuse1_random) or
    # "fixed" (from the start of the band, as reuse1_fixed)
    within_band: str = "random"


# ------------------------------------------------------------------ experiments (task 11)
DROPS = 20                              # the 20 study placements of 100 UEs (task 2), the same in every experiment
SEED_FADING = 1000                      # fading of drop d: np.random.default_rng(SEED_FADING + d), the same draws
                                        # for every combination in that drop (common random numbers)
# the random PRB plans of drop d use np.random.default_rng(d), exactly as task 6, so reuse1_random reproduces B2

ASSOCIATIONS = ["nearest", "best_server"]
PLANS = ["reuse1_fixed", "reuse1_random", "colouring", "ffr", "sfr"]
SCHEDULERS = ["equal", "rr", "pf", "maxci"]

# (c) load sweep and (d) hotspots run this subset (the full grid is (a))
SUBSET = [("nearest", "reuse1_fixed", "equal"), ("nearest", "reuse1_random", "equal"),
          ("best_server", "colouring", "equal"),
          ("best_server", "reuse1_random", "pf"), ("best_server", "colouring", "pf"),
          ("best_server", "ffr", "pf"), ("best_server", "sfr", "pf")]

LOAD_DEMANDS = [0.25, 0.50, 0.75, 1.00]
LOAD_USERS = [50, 100, 200]             # 50 = first 50 UEs of each drop, 200 = drop d plus drop d+1 (mod 20)

# (d) hotspots: UEs drawn from a mixture. With probability `background` a UE is uniform over the outdoor area (as
# the study's drops), otherwise it is placed around one of the points, chosen with probability proportional to
# weight, Gaussian with std sigma_m, outdoor only. New positions are ray-traced (v1 scene, 1e6 rays) and cached.
# Coordinates are local metres (x east, y north), taken from the walking routes of task 10.
HOTSPOT_USERS = 100


@dataclass
class Hotspot:
    name: str
    xy: tuple
    sigma_m: float
    weight: float


HOTSPOT_SCENARIOS = {
    "hostels_evening": dict(background=0.3, points=[Hotspot("Hostels", (-201, 48), 40, 0.7),
                                                    Hotspot("Old Mess / Central Arcade", (-90, 60), 30, 0.3)]),
    "academic_day": dict(background=0.3, points=[Hotspot("Academic Block 13", (-30, 287), 40, 0.6),
                                                 Hotspot("Indoor Sports Complex", (128, 53), 35, 0.4)]),
}

# statistics: mean +- 95 % CI over the drops, Student t with DROPS - 1 degrees of freedom (scipy.stats.t)
CI = 0.95
# sum-log-throughput: sum over UEs of ln(max(throughput in Mbps, floor)), so a UE at 0 Mbps counts as the floor
SUMLOG_FLOOR_MBPS = 1e-3
