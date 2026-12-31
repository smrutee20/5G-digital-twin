"""
Association policies: which sector serves each UE. Each returns serving[U] (sector index).
(Moved unchanged from twin/allocation.py.)
"""
import numpy as np

import config


def nearest(ue_xy, rx_mw, active):
    """Without the twin (planning by map only): the nearest site, then its sector that points at the UE."""
    return nearest_sector(ue_xy, active)


def best_server(ue_xy, rx_mw, active):
    """With the twin: the sector whose ray-traced signal is strongest at the UE."""
    return strongest_sector(rx_mw, active)


def nearest_sector(ue_xy, active):
    sectors = config.sectors()
    serving = np.empty(len(ue_xy), int)
    for u, (x, y) in enumerate(ue_xy):
        on = [i for i, s in enumerate(sectors) if active[i]]
        site = min({sectors[i]["site"] for i in on},
                   key=lambda s: np.hypot(x - config.SITES[s]["xy"][0], y - config.SITES[s]["xy"][1]))
        sx, sy = config.SITES[site]["xy"]
        bearing = np.degrees(np.arctan2(y - sy, x - sx))                     # direction site -> UE
        mine = [i for i in on if sectors[i]["site"] == site]
        off_axis = [abs((bearing - sectors[i]["az"] + 180) % 360 - 180) for i in mine]
        serving[u] = mine[int(np.argmin(off_axis))]
    return serving


def strongest_sector(rx_mw, active):
    return np.argmax(np.where(active, rx_mw, 0), axis=1)


ASSOCIATIONS = {"nearest": nearest, "best_server": best_server}
