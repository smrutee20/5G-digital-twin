"""
Vegetation loss for ray-traced paths ("option C"): trees are NOT objects in the Sionna scene (refraction stays off, so a
tree would block every ray like a wall). Instead, after tracing, every path is followed segment by segment
(transmitter -> interaction points -> receiver), the length of each segment inside tree crowns is added up, and the
path's power is reduced by

    loss_dB = min(VEG_DB_PER_M * length_in_crowns_m, VEG_CAP_DB)

*** TO BE CALIBRATED ***
VEG_DB_PER_M and VEG_CAP_DB are placeholder starting values, NOT fitted to IITGN and not yet checked against
ITU-R P.833 (attenuation in vegetation) for in-leaf trees at 3.5 GHz: do that first, then calibrate on site. The crown model (an ellipsoid from CROWN_BASE_M up to the
tree height, with the crown diameter from trees.csv: 6 m and 8 m by default) is an assumption too. Calibrate all of
them against measurements (e.g. an RSRP walk under and beside the hostel trees) before trusting absolute numbers.

Crowns: trees.csv in the scene folder (id, x_m, y_m, crown_d_m, height_m, source), twin local metres.

Canopy (optional, only when asked for: load_canopy + with_canopy): the Meta / WRI 1 m canopy height map
(tools/build_canopy.py -> canopy_meta_wri.npz) as tree volumes. Every canopy cell is a crown column from the crown base
(as above: min(CROWN_BASE_M, half the height)) up to the mapped height; the site-plan crowns of trees.csv are drawn into
the same grid (their discs, up to their height), so a volume is counted once. The loss law (VEG_DB_PER_M, VEG_CAP_DB) is
the same. Without with_canopy nothing here changes.
"""
import csv
from pathlib import Path

import numpy as np

VEG_DB_PER_M = 1.0              # TO BE CALIBRATED: specific attenuation inside a crown [dB/m]
VEG_CAP_DB = 20.0               # TO BE CALIBRATED: maximum vegetation loss on one path [dB]
CROWN_BASE_M = 2.5              # TO BE CALIBRATED: height of the crown's bottom above ground (trunk below)


def load_trees(scene_xml):
    """Tree crowns of a scene: None if the scene folder has no trees.csv (v1)."""
    f = Path(scene_xml).parent / "trees.csv"
    if not f.exists():
        return None
    rows = list(csv.DictReader(open(f)))
    xy = np.array([[float(r["x_m"]), float(r["y_m"])] for r in rows])
    d = np.array([float(r["crown_d_m"]) for r in rows]); h = np.array([float(r["height_m"]) for r in rows])
    base = np.minimum(CROWN_BASE_M, 0.5 * h)
    return dict(xy=xy, r=d / 2, zc=(base + h) / 2, c=(h - base) / 2, n=len(rows))


def load_canopy(path):
    """The canopy raster of tools/build_canopy.py: top height [m] per 1 m cell (row 0 = southernmost)."""
    z = np.load(path)
    h = z["h"].astype(np.float32)
    return dict(h=h, x0=float(z["x0"]), y0=float(z["y0"]), cell=float(z["cell_m"]), hmax=float(h.max()))


def with_canopy(trees, canopy):
    """Tree volumes = the canopy raster plus the site-plan crowns drawn into it (disc of the crown diameter, up to the
    tree's height; the higher one where they overlap), as one trees dict for length_in_crowns."""
    h = canopy["h"].copy()
    if trees is not None:
        ny, nx = h.shape
        for (x, y), r, zc, c in zip(trees["xy"], trees["r"], trees["zc"], trees["c"]):
            i0, i1 = int((y - r - canopy["y0"]) // canopy["cell"]), int((y + r - canopy["y0"]) // canopy["cell"]) + 1
            j0, j1 = int((x - r - canopy["x0"]) // canopy["cell"]), int((x + r - canopy["x0"]) // canopy["cell"]) + 1
            ii, jj = np.mgrid[max(i0, 0):min(i1, ny), max(j0, 0):min(j1, nx)]
            cy = canopy["y0"] + (ii + 0.5) * canopy["cell"]; cx = canopy["x0"] + (jj + 0.5) * canopy["cell"]
            disc = (cx - x) ** 2 + (cy - y) ** 2 <= r * r
            h[ii[disc], jj[disc]] = np.maximum(h[ii[disc], jj[disc]], zc + c)
    empty = np.zeros(0)
    return dict(xy=np.zeros((0, 2)), r=empty, zc=empty, c=empty, n=0, canopy=dict(canopy, h=h, hmax=float(h.max())))


def length_in_canopy(p0, p1, cn, step=1.0, max_samples=4_000_000):
    """Length [m] of each segment inside the canopy columns, by sampling every `step` metres the part of the segment
    that is below the highest canopy top."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    out = np.zeros(len(p0))
    d = p1 - p0
    L = np.linalg.norm(d, axis=1)
    hmax = cn["hmax"]
    # the part of each segment below hmax: z(t) = z0 + t dz <= hmax
    dz = d[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        tc = np.where(dz != 0, (hmax - p0[:, 2]) / dz, np.where(p0[:, 2] <= hmax, np.inf, -np.inf))
    lo = np.where(dz < 0, np.clip(tc, 0, 1), 0.0)
    hi = np.where(dz > 0, np.clip(tc, 0, 1), np.where(dz < 0, 1.0, np.where(p0[:, 2] <= hmax, 1.0, 0.0)))
    span = np.maximum(hi - lo, 0)
    n = np.where(span * L > 0, np.ceil(span * L / step), 0).astype(np.int64)
    h, ny, nx = cn["h"], cn["h"].shape[0], cn["h"].shape[1]
    todo = np.nonzero(n)[0]
    start = 0
    while start < len(todo):
        csum = np.cumsum(n[todo[start:]])
        stop = start + max(1, int(np.searchsorted(csum, max_samples)))
        seg = todo[start:stop]
        k = n[seg]
        idx = np.repeat(np.arange(len(seg)), k)
        j = np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k)
        t = lo[seg][idx] + (j + 0.5) / k[idx] * span[seg][idx]
        pts = p0[seg][idx] + t[:, None] * d[seg][idx]
        ix = np.floor((pts[:, 0] - cn["x0"]) / cn["cell"]).astype(np.int64)
        iy = np.floor((pts[:, 1] - cn["y0"]) / cn["cell"]).astype(np.int64)
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        top = np.zeros(len(pts), np.float32)
        top[ok] = h[iy[ok], ix[ok]]
        base = np.minimum(CROWN_BASE_M, 0.5 * top)
        inside = (top > 0) & (pts[:, 2] >= base) & (pts[:, 2] <= top)
        w = (span[seg] * L[seg] / k)[idx]
        out[seg] += np.bincount(idx, weights=inside * w, minlength=len(seg))
        start = stop
    return out


def length_in_crowns(p0, p1, trees, chunk=20000):
    """Total length [m] of each segment p0[i] -> p1[i] (arrays [N, 3]) that lies inside any crown ellipsoid (and, with
    with_canopy, inside the canopy columns)."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    out = np.zeros(len(p0))
    if trees is None or len(p0) == 0:
        return out
    if trees.get("canopy") is not None:
        out += length_in_canopy(p0, p1, trees["canopy"])
        if not trees["n"]:
            return out
    C = np.c_[trees["xy"], trees["zc"]]                                     # [T, 3]
    S = np.c_[trees["r"], trees["r"], trees["c"]]                           # semi-axes
    for s in range(0, len(p0), chunk):
        a, b = p0[s:s + chunk], p1[s:s + chunk]
        seg_len = np.linalg.norm(b - a, axis=1)
        # quick 2D rejection: the segment's bounding box must come within a crown radius of the tree
        lo, hi = np.minimum(a, b)[:, None, :2], np.maximum(a, b)[:, None, :2]
        near = np.all((C[None, :, :2] > lo - S[None, :, :2]) & (C[None, :, :2] < hi + S[None, :, :2]), axis=2)
        si, ti = np.nonzero(near)
        if len(si) == 0:
            continue
        q0 = (a[si] - C[ti]) / S[ti]; q1 = (b[si] - C[ti]) / S[ti]              # unit-sphere frame
        d = q1 - q0
        A = (d * d).sum(1); B = 2 * (q0 * d).sum(1); Cq = (q0 * q0).sum(1) - 1
        disc = B * B - 4 * A * Cq
        ok = (disc > 0) & (A > 0)
        sq = np.sqrt(np.where(ok, disc, 0))
        t0 = np.clip((-B - sq) / np.where(ok, 2 * A, 1), 0, 1); t1 = np.clip((-B + sq) / np.where(ok, 2 * A, 1), 0, 1)
        frac = np.where(ok, np.maximum(t1 - t0, 0), 0)
        np.add.at(out, s + si, frac * seg_len[si])
    return out


def loss_db(length_m):
    return np.minimum(VEG_DB_PER_M * np.asarray(length_m), VEG_CAP_DB)


def path_loss_db(paths, trees, valid=None):
    """Vegetation loss [dB] of every path, shape [num_rx, num_tx, num_paths] (synthetic arrays)."""
    return loss_db(path_crown_length(paths, trees, valid))


def path_crown_length(paths, trees, valid=None):
    """Length [m] of every path inside tree crowns, shape [num_rx, num_tx, num_paths] (synthetic arrays)."""
    from sionna.rt.constants import InteractionType
    V = np.array(paths.vertices)                                            # [depth, rx, tx, P, 3]
    I = np.array(paths.interactions)                                        # [depth, rx, tx, P]
    D, R, T, P = I.shape
    src, tgt = np.array(paths.sources), np.array(paths.targets)             # Point3f -> [3, n]
    src = src.T if src.shape[0] == 3 and src.shape[-1] == T else src.reshape(T, 3)
    tgt = tgt.T if tgt.shape[0] == 3 and tgt.shape[-1] == R else tgt.reshape(R, 3)
    rx_pos = np.broadcast_to(tgt[:, None, None, :], (R, T, P, 3))
    total = np.zeros((R, T, P))
    prev = np.broadcast_to(src[None, :, None, :], (R, T, P, 3)).copy()      # each path starts at its transmitter
    done = np.zeros((R, T, P), bool)

    only = valid if (valid is not None and trees is not None and trees.get("canopy") is not None) else None

    def add(mask, a, b):
        if only is not None:                                   # canopy sampling is costly: skip paths that do not exist
            mask = mask & only
        idx = np.nonzero(mask)
        if len(idx[0]):
            total[idx] += length_in_crowns(a[idx], b[idx], trees)

    for k in range(D):
        here = (I[k] != int(InteractionType.NONE)) & ~done                  # the path has a k-th interaction point
        ends = (I[k] == int(InteractionType.NONE)) & ~done                  # the path has no more: last leg to the UE
        add(here, prev, V[k])
        add(ends, prev, rx_pos)
        prev = np.where(here[..., None], V[k], prev)
        done |= ends
    add(~done, prev, rx_pos)                                                # paths that used every interaction depth
    return total


def cfr(paths, frequencies, trees):
    """
    Channel frequency response like paths.cfr(..., out_type="numpy") ([rx, rx_ant, tx, tx_ant, 1, f]), but with the
    vegetation loss applied to every path's amplitude. Same steps as Sionna's Paths.cir + cfr (delays relative to
    each link's first path, carrier phase, then the band offsets); checked equal to paths.cfr when there are no trees.
    """
    a_re, a_im = (np.array(x) for x in paths.a)                             # [rx, rx_ant, tx, tx_ant, P]
    a = a_re + 1j * a_im
    tau = np.array(paths.tau)                                               # [rx, tx, P]
    valid = np.array(paths.valid)                                           # [rx, tx, P] (synthetic)
    if valid.ndim == 5:
        valid = valid[:, 0, :, 0, :]
    att = 10 ** (-path_loss_db(paths, trees, valid.astype(bool)) / 20) * valid   # amplitude factor
    t = np.where(valid, tau, np.nan)
    t0 = np.nanmin(np.where(np.isfinite(t), t, np.inf), axis=-1, keepdims=True)
    t0 = np.where(np.isfinite(t0), t0, 0)
    rel = np.where(valid, tau - t0, 0)
    # baseband: each path also turns by the carrier phase -2 pi f_c tau (as Sionna's Paths.cir does); with the
    # band offsets f this is -2 pi (f_c + f) tau, delays relative to the link's first path
    fc = float(np.array(paths._frequency).ravel()[0])
    f = fc + np.asarray(frequencies, float)
    E = np.exp(-2j * np.pi * rel[..., None] * f) * att[..., None]           # [rx, tx, P, F]
    H = np.einsum("rytap,rtpf->rytaf", a, E, optimize=True)                 # [rx, rx_ant, tx, tx_ant, F]
    return H[:, :, :, :, None, :]
