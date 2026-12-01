"""
Paper figures (single column, 3.45 in wide, fonts embedded as TrueType).

  fig_strategies.pdf  (a) throughput: average and 5th percentile; (b) dB: average SINR and interference
                      reduction relative to Fixed. results/study/task6_comparison.csv (mean of 20 drops, 95 % CI)
  fig_whatif.pdf      twin prediction vs re-simulation, average throughput. results/study/task7_whatif.csv
  fig_walk.pdf        (route R2; fig_walk_r1.pdf, fig_walk_r3.pdf for R1, R3)
                      RSRP of the strongest sectors along one walking route vs distance, serving sector shaded,
                      A3 handovers marked.
                      Sectors labelled A1-A3, B1-B3, C1-C3 (sector number in azimuth order per site). data/study_v2/walk_routes.json
  fig_coverage.pdf    campus best-sector RSRP map (v2 radio map), building outlines, sites A-C only.
                      data/scene_v2.json, scenes/iitgn_v2/footprints.geojson

Run:  .venv/bin/python docs/paper_figs/make_paper_figs.py
"""
import base64
from decimal import Decimal, ROUND_HALF_UP
import csv
import io
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.colors import LinearSegmentedColormap, to_rgb
from matplotlib.patches import Patch
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import os
os.environ.setdefault("TWIN_SCENE", "v2")

W = 3.45                                                   # column width (in)
EDGE = "#404040"
C = dict(Fixed="#f4a6a6", Random="#a8d5a0", Twin="#a7c7f0")
H = dict(Fixed="//", Random="...", Twin="xx")

_fonts = {f.name for f in font_manager.fontManager.ttflist}
SERIF = next(f for f in ("Liberation Serif", "Times New Roman", "DejaVu Serif") if f in _fonts)
plt.rcParams.update({
    "font.family": "serif", "font.serif": [SERIF], "mathtext.fontset": "custom", "mathtext.rm": SERIF,
    "font.size": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 8, "legend.fontsize": 8,
    "pdf.fonttype": 42, "ps.fonttype": 42,                 # embed TrueType, no Type 3
    "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.8,
    "hatch.color": EDGE, "hatch.linewidth": 0.5, "patch.linewidth": 0.6,
    "legend.frameon": False, "legend.handlelength": 1.6, "legend.columnspacing": 1.2,
})


def save(fig, name):
    fig.savefig(OUT / name)                                # exact figsize: 3.45 in wide
    plt.close(fig)
    print("wrote", OUT / name)


def r2(v):
    """Two decimals, half up (0.045 -> 0.05), as in the tables."""
    return str(Decimal(repr(float(v))).quantize(Decimal("0.01"), ROUND_HALF_UP))


def bars(ax, groups, series, values, errs=None, bold="Twin", width=0.26, fs=6.3, ymax=None, lift=False):
    """Grouped bars with hatching, optional 95 % CI error bars and value labels (bold for `bold`).
    lift: a label that would sit on top of its left neighbour's label is lifted just above it."""
    x = np.arange(len(groups))
    top = max(v + (e or 0) for s in series for v, e in zip(values[s], (errs or {}).get(s, [0] * len(groups))))
    ymax = ymax or top * 1.25
    ax.set_ylim(0, ymax)
    h_pt = ax.get_position().height * ax.figure.get_figheight() * 72
    gap, prev = 1.1 * fs / h_pt * ymax, [None] * len(groups)          # one label height in data units
    for i, s in enumerate(series):
        xs = x + (i - (len(series) - 1) / 2) * width
        e = (errs or {}).get(s)
        ax.bar(xs, values[s], width, color=C[s], hatch=H[s], edgecolor=EDGE, linewidth=0.6, label=s, zorder=2)
        if e is not None:
            ax.errorbar(xs, values[s], yerr=[v if v else np.nan for v in e], fmt="none", ecolor=EDGE,
                        elinewidth=0.8, capsize=1.8, capthick=0.8, zorder=3)
        for g, (xi, v, ei) in enumerate(zip(xs, values[s], e if e is not None else [0] * len(groups))):
            y = v + (ei or 0) + 0.02 * ymax
            if lift and prev[g] is not None and abs(y - prev[g]) < gap:
                y = prev[g] + gap
            prev[g] = y
            ax.text(xi, y, r2(v), ha="center", va="bottom", fontsize=fs,
                    fontweight="bold" if s == bold else "normal")
    ax.set_xticks(x, groups)
    ax.tick_params(axis="x", length=3)
    ax.set_xlim(-0.55, len(groups) - 0.45)


# ---------------------------------------------------------------------- fig_strategies
def fig_strategies():
    rows = {r["metric"]: r for r in csv.DictReader(open(ROOT / "results" / "study" / "task6_comparison.csv"))}
    key = dict(Fixed="B1", Random="B2", Twin="Twin")
    m = lambda metric, s: float(rows[metric][f"{key[s]} mean"])
    ci = lambda metric, s: float(rows[metric][f"{key[s]} ci95"])
    S = list(key)
    thr = ("mean throughput (Mbps)", "5th-percentile throughput (Mbps)")
    itf = "mean interference (dBm per PRB)"

    fig, (a, b) = plt.subplots(1, 2, figsize=(W, 2.0), layout="constrained")
    bars(a, ["Average", "5th\npercentile"], S, {s: [m(t, s) for t in thr] for s in S},
         {s: [ci(t, s) for t in thr] for s in S}, width=0.29, fs=5.6, ymax=15, lift=True)
    a.set_ylabel("Throughput (Mbps)")
    a.yaxis.set_major_locator(plt.MultipleLocator(5))
    bars(b, ["Average\nSINR", "Interference\nreduction"], S,
         {s: [m("mean SINR (dB)", s), m(itf, "Fixed") - m(itf, s)] for s in S},
         {s: [ci("mean SINR (dB)", s), None] for s in S},             # reduction: difference of means, no CI
         width=0.29, fs=5.6, ymax=20, lift=True)
    b.set_ylabel("dB")
    for ax, t in ((a, "(a)"), (b, "(b)")):
        ax.tick_params(axis="x", labelsize=6.5)
        ax.text(0.5, -0.22, t, transform=ax.transAxes, ha="center", va="top", fontsize=8)
    h, l = a.get_legend_handles_labels()
    a.legend(h, l, loc="upper right", ncol=1, fontsize=7, handlelength=1.6, borderaxespad=0.1, labelspacing=0.3)
    save(fig, "fig_strategies.pdf")


# ---------------------------------------------------------------------- fig_whatif
def fig_whatif():
    rows = [r for r in csv.DictReader(open(ROOT / "results" / "study" / "task7_whatif.csv"))
            if r["metric"] == "mean throughput (Mbps)"]
    names = {"now": "Current\nnetwork", "2x UEs": "Twice the\nusers", "site B off": "One site\nswitched off",
             "UEs moved ~30 m": "Users moved\nby about 30 m"}
    C["Predicted by twin"], H["Predicted by twin"] = C["Twin"], H["Twin"]
    C["Re-simulated"], H["Re-simulated"] = C["Random"], H["Random"]
    fig, ax = plt.subplots(figsize=(W, 1.9), layout="constrained")
    vals = {"Predicted by twin": [float(r["predicted"]) for r in rows], "Re-simulated": [float(r["actual"]) for r in rows]}
    bars(ax, [names[r["scenario"]] for r in rows], list(vals), vals, bold="Predicted by twin", width=0.32, ymax=11)
    ax.set_ylabel("Average throughput\nper user (Mbps)")
    ax.legend(loc="upper left", ncol=2, bbox_to_anchor=(0.0, 1.07))
    save(fig, "fig_whatif.pdf")


# ---------------------------------------------------------------------- fig_walk
TOP_N = 4
WALKS = {1: "fig_walk_r1.pdf", 2: "fig_walk.pdf", 3: "fig_walk_r3.pdf"}      # route id -> file (R2 kept as fig_walk)
# one colour and line style per sector (paper label), the same in every walk figure
SECTOR_STYLE = {"B2": ("#2563eb", "-"), "C1": ("#d1495b", "--"), "A2": ("#2a9d5c", "-."), "B3": ("#8e6cc0", (0, (1, 1))),
                "A1": ("#e09f3e", (0, (3, 1, 1, 1))), "A3": ("#1b9aaa", (0, (5, 1.5))), "B1": ("#8c564b", (0, (2, 1))),
                "C2": ("#6b7280", (0, (4, 1, 1, 1, 1, 1))), "C3": ("#d45fa0", (0, (1, 2)))}


def fig_walk(route_id):
    d = json.loads((ROOT / "data" / "study_v2" / "walk_routes.json").read_text())
    r = next(x for x in d["routes"] if x["id"] == route_id)
    route_label = f"Route R{route_id}"
    import config
    from twin import scene as sc
    names = sc.sector_names()
    # paper labels: site letter + sector number in azimuth order (A60/A180/A300 -> A1/A2/A3, B225 -> B2, C53 -> C1)
    sec = config.sectors()
    label = {s["name"]: s["site"] + str(1 + sorted(t["az"] for t in sec if t["site"] == s["site"]).index(s["az"]))
             for s in sec}
    rsrp = np.array(r["rsrp"])
    n = len(rsrp)
    dist = np.arange(n) * config.STEP_M
    serving = np.full(n, int(np.argmax(rsrp[0])))
    for h in r["a3_handovers"]:
        serving[h["step"]:] = names.index(h["dst"])
    # sectors that serve somewhere, then the strongest others, up to TOP_N
    order = list(dict.fromkeys(serving.tolist()))
    order += [s for s in np.argsort(-rsrp.max(0)) if s not in order]
    show = order[:max(TOP_N, len(set(serving.tolist())))]
    col = {s: SECTOR_STYLE[label[names[s]]][0] for s in show}

    fig, ax = plt.subplots(figsize=(W, 2.0), layout="constrained")
    edges = [0] + [h["step"] for h in r["a3_handovers"]] + [n - 1]
    for k0, k1 in zip(edges, edges[1:]):
        ax.axvspan(dist[k0], dist[k1], color=col[serving[k0]], alpha=0.13, lw=0, zorder=0)
        if dist[k1] - dist[k0] < 0.06 * dist[-1]:                   # too narrow for a label: shading only
            continue
        ax.text((dist[k0] + dist[k1]) / 2, 0.975, label[names[serving[k0]]], transform=ax.get_xaxis_transform(),
                ha="center", va="top", fontsize=6.3, color=col[serving[k0]], fontweight="bold")
    for i, s in enumerate(show):
        ax.plot(dist, rsrp[:, s], color=col[s], ls=SECTOR_STYLE[label[names[s]]][1], lw=0.9, label=label[names[s]], zorder=2)
    for h in r["a3_handovers"]:
        k, dst = h["step"], names.index(h["dst"])
        ax.axvline(dist[k], color=EDGE, lw=0.6, ls=":", zorder=1)
        ax.plot(dist[k], rsrp[k, dst], marker="v", ms=4, mfc="white", mec="k", mew=0.7, zorder=4)
    ax.plot([], [], marker="v", ms=4, mfc="white", mec="k", mew=0.7, ls="none", label="Handover")
    lo = np.floor(rsrp[:, show].min() / 10) * 10
    ax.set_ylim(max(lo, -140), -52)
    ax.set_xlim(0, dist[-1])
    ax.set_xlabel(f"Distance along {route_label} (m)")
    ax.set_ylabel("RSRP (dBm)")
    ax.legend(loc="lower center", ncol=len(show) + 1, fontsize=6.5 if len(show) <= 4 else 6, bbox_to_anchor=(0.5, 0.99),
              handlelength=2.0 if len(show) <= 4 else 1.7,
              columnspacing=0.8 if len(show) <= 4 else 0.6, handletextpad=0.4)
    save(fig, WALKS[route_id])
    print(f"   {route_label}: {r['length_m']} m, handovers at "
          + ", ".join(f"{h['step'] * config.STEP_M:.0f} m ({label[h['src']]}->{label[h['dst']]})" for h in r["a3_handovers"]))


# ---------------------------------------------------------------------- fig_coverage
COV_UE = 27        # (130, 70) m: nearest site A (99 m) is behind a building; best server is C1, in LOS


def fig_coverage():
    import config
    from twin import scene as sc
    m = json.loads((ROOT / "data" / "scene_v2.json").read_text())["rsrp_map"]
    x0, x1, y0, y1 = m["extent"]
    lo, hi = m["dbm"]
    img = Image.open(io.BytesIO(base64.b64decode(m["png"].split(",", 1)[1])))
    cmap = LinearSegmentedColormap.from_list("rsrp", [to_rgb(c) for c in m["colors"]])

    ax_x, ax_y = sc.AREA_X, sc.AREA_Y
    fig, ax = plt.subplots(figsize=(W, 3.25), layout="constrained")
    ax.imshow(img, extent=[x0, x1, y0, y1], origin="upper", interpolation="nearest", zorder=1)
    foot = json.loads((ROOT / "scenes" / "iitgn_v2" / "footprints.geojson").read_text())["features"]
    for f in foot:
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        for p in polys:
            xy = np.array(p[0])
            ax.fill(xy[:, 0], xy[:, 1], facecolor="#9a9a9a", edgecolor="#555", lw=0.25, zorder=2)
    sites = {}
    for s in config.sectors():
        sites.setdefault(s["site"], s["pos"][:2])
    for name, (x, y) in sites.items():
        ax.plot(x, y, marker="^", ms=6, mfc="#d1495b", mec="k", mew=0.6, zorder=4)
        ax.text(x + 14, y + 10, f"Site {name}", fontsize=7, fontweight="bold", zorder=4,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    # one traced UE whose nearest site is blocked (data/study_v2/measurements.npz, drop 0, UE COV_UE)
    from twin import radio
    meas = np.load(ROOT / "data" / "study_v2" / "measurements.npz")
    sec = config.sectors()
    label = {t["name"]: t["site"] + str(1 + sorted(q["az"] for q in sec if q["site"] == t["site"]).index(t["az"]))
             for t in sec}
    ue = meas["ue_xy"][COV_UE]
    rsrp = radio.rsrp_dbm(meas["path_gain_db"][COV_UE])
    per = {}
    for name in sites:
        idx = [i for i, t in enumerate(sec) if t["site"] == name]
        b = max(idx, key=lambda i: rsrp[i])
        per[name] = dict(sector=label[sec[b]["name"]], rsrp=float(rsrp[b]), los=bool(meas["los"][COV_UE, idx].any()),
                         dist=float(np.hypot(*(ue - np.array(sites[name])))))
    serving = max(per, key=lambda k: per[k]["rsrp"])
    nearest = min(per, key=lambda k: per[k]["dist"])
    assert serving != nearest and not per[nearest]["los"], "COV_UE must be shadowed from its nearest site"
    for name, (x, y) in sites.items():
        ax.plot([ue[0], x], [ue[1], y], color="k", zorder=3, lw=0.8 if name == serving else 0.6,
                ls="-" if name == serving else (0, (3, 2)))
    ax.plot(*ue, "o", ms=4.5, mfc="k", mec="white", mew=0.6, zorder=6)
    ax.text(ue[0] + 14, ue[1] - 14, "UE", fontsize=7, fontweight="bold", va="top", zorder=6,
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    print(f"   UE {COV_UE} at ({ue[0]:.1f}, {ue[1]:.1f}) m: " + "; ".join(
        f"{k} {per[k]['sector']} {per[k]['rsrp']:.1f} dBm {per[k]['dist']:.0f} m LOS={per[k]['los']}" for k in sorted(per)))
    # scale bar
    sx, sy = ax_x[0] + 40, ax_y[0] + 40
    ax.plot([sx, sx + 200], [sy, sy], color="k", lw=1.5, solid_capstyle="butt", zorder=5)
    ax.text(sx + 100, sy + 15, "200 m", ha="center", va="bottom", fontsize=7, zorder=5)
    ax.set_xlim(*ax_x); ax.set_ylim(*ax_y); ax.set_aspect("equal")
    ax.set_xticks([]); ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(True); sp.set_linewidth(0.6)
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(lo, hi))
    cb = fig.colorbar(sm, ax=ax, fraction=0.05, pad=0.02, extend="both")
    cb.set_label("Best-sector RSRP (dBm)")
    cb.outline.set_linewidth(0.5)
    cb.ax.tick_params(labelsize=7, width=0.6)
    ax.legend(handles=[Patch(fc="#9a9a9a", ec="#555", lw=0.25, label="Building"),
                       plt.Line2D([], [], marker="^", ms=6, mfc="#d1495b", mec="k", mew=0.6, ls="none", label="gNB site"),
                       plt.Line2D([], [], marker="o", ms=4.5, mfc="k", mec="white", mew=0.6, ls="none", label="UE"),
                       plt.Line2D([], [], color="k", lw=0.8, label="Serving site"),
                       plt.Line2D([], [], color="k", lw=0.6, ls=(0, (3, 2)), label="Other sites")],
              loc="upper right", fontsize=7, frameon=True, framealpha=0.9, edgecolor="none")
    fig.savefig(OUT / "fig_coverage.png", dpi=300)          # preview
    save(fig, "fig_coverage.pdf")


if __name__ == "__main__":
    print("font:", SERIF)
    fig_strategies()
    fig_whatif()
    for rid in WALKS:
        fig_walk(rid)
    fig_coverage()
