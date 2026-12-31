"""
The Configure server: a small FastAPI app on localhost around the twin's Sionna RT scene.

  GET  /             the twin page (twin.html, made by python run.py), so the Configure tab can reach this server
  GET  /health       is the server up (the GitHub Pages copy of the page looks for http://localhost:8765/health)
  GET  /defaults     the default gNB and UE settings, the 9 sectors, ray counts, grid
  GET  /random_ues   n random outdoor UE positions
  GET  /operators    the operator profiles (config/operators.yaml: operator -> generation -> bands, power, tilt)
  GET  /check_position  is (x, y) inside a building? (moving a gNB) and the rooftop height to snap a tower to
  POST /simulate     sector settings + UE settings + UE list (+ the carrier: generation, frequency, bandwidth) ->
                     per-UE RSRP from every sector, serving sector, SINR, LOS, and (optionally) the coverage map.
                     The sectors are those of one coverage layer (one operator + generation + band): they share the
                     carrier and interfere with each other. Without a carrier: the study's (n78, 3.5 GHz, 100 MHz).
                     Sectors: the 9 default ones (A60 ...) and/or added towers' ("T4-1": tower T4, sector 1; x, y
                     required)
  POST /allocate     Strategies tab: the current towers (sectors + carrier, as /simulate) -> 100 random outdoor UEs,
                     traced, then every association x PRB plan x scheduler of the allocation study on that placement
                     (twin/alloc, 1000 TTIs with fading): metrics, CDFs, per-UE throughput and the PRB maps
  POST /timeline     Mobility tab: a walking route + a handover rule (A3 offset dB, time-to-trigger steps) -> the 5G
                     message timeline (run.py's network simulation on the route's saved, ray-traced RSRP; no tracing)

All Sionna work runs on one worker thread (the scene is reconfigured per request and is not thread-safe).
Start:  .venv/bin/python -m server      (http://127.0.0.1:8765)

Limits (the server can be reached from the GitHub Pages site and, in Docker, from the network):
  at most TWIN_MAX_RAYS rays per sector (default 1e6, the study's), TWIN_MAX_UES UEs per request (default 50),
  TWIN_MAX_SECTORS sectors per request (default 36, i.e. 12 three-sector towers), and one
  simulation at a time (a second /simulate while one runs gets 429). CORS: the GitHub Pages site, this server's own
  page, http://localhost / 127.0.0.1 on any port, and file:// (origin "null"); TWIN_CORS_ORIGINS adds more
  (comma-separated).
"""
import asyncio
import os
import re
import time
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from server import engine, operators
from server.cache import LRU, MapCache, config_hash

ROOT = engine.ROOT
SECTOR_NAMES = [s["name"] for s in engine.default_sectors()]
MAX_RAYS = int(float(os.environ.get("TWIN_MAX_RAYS", "1e6")))     # safety limit (rays per sector)
MAX_UES = int(os.environ.get("TWIN_MAX_UES", "50"))               # safety limit (UEs per request)
MAX_SECTORS = int(os.environ.get("TWIN_MAX_SECTORS", "36"))       # safety limit (sectors per request)
ADDED_NAME = re.compile(r"^T[0-9]{1,3}-[0-9]{1,2}$")              # a sector of an added tower: "T4-1"
OPERATORS = operators.load()
ANON = os.environ.get("TWIN_ANON") == "1"                         # the Docker image: no institute name in the replies
RAY_CHOICES = tuple(r for r in (200_000, 1_000_000, 4_000_000) if r <= MAX_RAYS) or (200_000,)
DEFAULT_RAYS = min(1_000_000, max(RAY_CHOICES))  # the page starts at the study's 1e6; 2e5 stays as a fast option
PAGES_ORIGIN = "https://smrutee20.github.io"     # the GitHub Pages copy of the page (docs/index.html)


def _sionna_version():
    from importlib.metadata import version
    return version("sionna-rt")


# ---------------------------------------------------------------------- request shape
class Sector(BaseModel):
    name: str
    azimuth_deg: float = Field(ge=-360, le=360)
    downtilt_deg: float = Field(default=engine.GNB_DEFAULT["downtilt_deg"], ge=-20, le=60)
    height_m: float = Field(default=30.0, ge=2, le=150)
    power_dbm: float = Field(default=engine.GNB_DEFAULT["power_dbm"], ge=0, le=60)
    array: Literal["1x1", "4x4", "8x8", "16x16"] = "1x1"
    pattern: Literal["iso", "dipole", "tr38901"] = "tr38901"
    polarization: Literal["V", "H", "cross"] = "V"
    num_beams: int = Field(default=8, ge=1, le=64)
    # the gNB's position; leave out (None) for config.py's. Set for all 3 sectors of a moved gNB.
    x: float | None = Field(default=None, ge=engine.sc.AREA_X[0], le=engine.sc.AREA_X[1])
    y: float | None = Field(default=None, ge=engine.sc.AREA_Y[0], le=engine.sc.AREA_Y[1])

    @field_validator("name")
    @classmethod
    def known(cls, v):
        if v not in SECTOR_NAMES and not ADDED_NAME.match(v):
            raise ValueError(f"unknown sector {v}; expected one of {SECTOR_NAMES} or an added tower's (T4-1)")
        return v

    @model_validator(mode="after")
    def placed(self):
        if self.name not in SECTOR_NAMES and (self.x is None or self.y is None):
            raise ValueError(f"sector {self.name} of an added tower needs x and y")
        return self


class Carrier(BaseModel):
    """The carrier of the coverage layer (server/operators.carrier turns it into what the twin measures)."""
    generation: Literal["2G", "3G", "4G", "5G"] = "5G"
    frequency_hz: float = Field(default=engine.sc.FREQUENCY_HZ, ge=400e6, le=7.125e9)
    bandwidth_hz: float = Field(default=engine.sc.BANDWIDTH_HZ, ge=0.2e6, le=100e6)
    scs_khz: Literal[15, 30] | None = 30

    def resolved(self):
        try:
            return operators.carrier(self.generation, self.frequency_hz, self.bandwidth_hz, self.scs_khz)
        except (KeyError, TypeError):
            raise ValueError(f"{self.generation}: {self.bandwidth_hz / 1e6:g} MHz at {self.scs_khz} kHz is not a "
                             f"3GPP channel bandwidth")

    @model_validator(mode="after")
    def valid(self):
        self.resolved()
        return self


class UESettings(BaseModel):
    pattern: Literal["iso", "dipole", "tr38901"] = "iso"
    array: Literal["1x1", "1x2", "2x2", "4x4"] = "1x1"
    polarization: Literal["V", "H", "cross"] = "V"
    height_m: float = Field(default=engine.UE_DEFAULT["height_m"], ge=0.5, le=30)
    noise_figure_db: float = Field(default=engine.UE_DEFAULT["noise_figure_db"], ge=0, le=20)


class UE(BaseModel):
    id: str
    x: float
    y: float


class SimulateRequest(BaseModel):
    sectors: list[Sector]
    ue: UESettings = UESettings()
    ues: list[UE] = Field(default_factory=list, max_length=MAX_UES)
    coverage: bool = True
    threshold_dbm: float = -110.0
    rays: int = DEFAULT_RAYS
    scene: Literal["v1", "v2"] = "v1"          # v1 = the study's twin; v2 = drawings-corrected buildings + trees
    carrier: Carrier | None = None             # None = the study's carrier

    @field_validator("sectors")
    @classmethod
    def sector_list(cls, v):
        names = [s.name for s in v]
        if not 1 <= len(v) <= MAX_SECTORS or len(set(names)) != len(names):
            raise ValueError(f"give 1..{MAX_SECTORS} sectors, each once")
        # the default sectors in config.py's order (as before, so the default request's cache key is unchanged),
        # then the added towers' sectors in the order given
        return sorted(v, key=lambda s: (SECTOR_NAMES.index(s.name), 0) if s.name in SECTOR_NAMES
                      else (len(SECTOR_NAMES), names.index(s.name)))

    @field_validator("rays")
    @classmethod
    def ray_choice(cls, v):
        if v not in RAY_CHOICES:
            raise ValueError(f"rays must be one of {RAY_CHOICES} (this server's limit is {MAX_RAYS:.0e})")
        return v


# ---------------------------------------------------------------------- the worker (one thread owns the scene)
_pool = ThreadPoolExecutor(max_workers=1)
_state = {}
_ue_cache = LRU(50_000)
_map_cache = MapCache()


SCENE_LABEL = {"v1": "twin v1 (study, OSM buildings)",
               "v2": f"twin v2 (buildings from the {'campus' if ANON else 'IITGN'} drawings + trees; vegetation loss to be calibrated)"}


def _twin(scene="v1"):
    if scene not in _state.setdefault("twins", {}):
        if not engine.sc.SCENES[scene].exists():
            raise HTTPException(404, f"scene {scene} is not built (run tasks/task9_scene_v2.py)")
        _state["twins"][scene] = engine.Twin(scene)
    _state.setdefault("version", _sionna_version())
    return _state["twins"][scene]


async def _run(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(_pool, fn, *args)


def _ray_note(rays):
    return (f"{rays:.0e} rays per sector".replace("e+0", "e") + f", {engine.sc.MAX_BOUNCES} bounces + diffraction"
            + (" (interactive preview; the study used 1e6)" if rays < 1_000_000 else ""))


def _sector_dict(s):
    """The sector as a dict; x and y only when the gNB was moved, so the default settings (and their cache key)
    stay exactly as before positions were configurable."""
    d = s.model_dump()
    home = engine.sector_xy(d["name"])
    if home is not None and (d["x"] is None or d["y"] is None or np.allclose((d["x"], d["y"]), home, atol=1e-3)):
        d.pop("x"), d.pop("y")
    return d


def _carrier(req):
    """(the carrier the engine uses, its part of the cache key): the study's carrier adds nothing to the key, so
    the default configuration hits the same cached results as before carriers were configurable."""
    c = req.carrier.resolved() if req.carrier is not None else dict(engine.DEFAULT_CARRIER)
    same = all(np.isclose(c[k], v) if v is not None else c[k] is None for k, v in engine.DEFAULT_CARRIER.items())
    return c, ({} if same else dict(carrier=c, generation=req.carrier.generation))


def _simulate(req: SimulateRequest):
    t0 = time.time()
    tw = _twin(req.scene)
    sectors = [_sector_dict(s) for s in req.sectors]
    names = [s["name"] for s in sectors]
    ue = req.ue.model_dump()
    carrier, carrier_key = _carrier(req)
    common = dict(sectors=sectors, rays=req.rays, seed=engine.sc.SEED, sionna=_state["version"], scene=req.scene,
                  **carrier_key)
    ue_key = config_hash(dict(common, ue=ue))

    # ---- per-UE results (only the UEs not already cached are traced)
    xy = np.array([[u.x, u.y] for u in req.ues], float).reshape(-1, 2)
    keys = [config_hash((ue_key, round(u.x, 2), round(u.y, 2))) for u in req.ues]
    todo = [i for i, k in enumerate(keys) if _ue_cache.get(k) is None]
    if todo:
        tr = tw.trace_ues(sectors, ue, xy[todo], rays=req.rays, carrier=carrier)
        indoor = tw.height_below(xy[todo]) > 0.5
        for j, i in enumerate(todo):
            _ue_cache.put(keys[i], dict(rsrp=tr["rsrp_dbm"][j], avg=tr["avg_beam_dbm"][j], beam=tr["best_beam"][j],
                                        los=tr["los"][j], los_clear=tr["los_clear"][j], indoor=bool(indoor[j])))
    rows = [_ue_cache.get(k) for k in keys]
    ues = []
    if rows:
        rsrp = np.array([r["rsrp"] for r in rows])
        serving, sinr = engine.serving_and_sinr(rsrp, np.array([r["avg"] for r in rows]), ue["noise_figure_db"], carrier)
        for u, r, s, q in zip(req.ues, rows, serving, sinr):
            angles = {sec["name"]: engine.beams.beam_angles_deg(sec["num_beams"]) for sec in sectors}
            ues.append(dict(
                id=u.id, x=u.x, y=u.y, indoor=r["indoor"],
                rsrp_dbm={n: round(float(v), 2) for n, v in zip(names, r["rsrp"])},
                los={n: bool(v) for n, v in zip(names, r["los"])},
                los_clear_of_trees={n: bool(v) for n, v in zip(names, r["los_clear"])},
                best_beam={n: int(b) for n, b in zip(names, r["beam"])},
                serving=names[s], sinr_db=round(float(q), 2),
                serving_beam_deg=(None if sectors[s]["array"] == "1x1"
                                  else round(float(angles[names[s]][r["beam"][s]]), 1))))

    # ---- coverage map
    cov, cache_state = None, ("hit" if not todo else "miss") if req.ues else "n/a"
    if req.coverage:
        map_key = config_hash(dict(common, ue_height_m=ue["height_m"], grid=tw.grid))
        hit = _map_cache.get(map_key)
        cache_state = "hit" if hit is not None and cache_state in ("hit", "n/a") else "miss"
        if hit is None:
            hit = tw.coverage(sectors, ue["height_m"], rays=req.rays, carrier=carrier)
            _map_cache.put(map_key, *hit)
        best, serving = hit
        out = tw.outdoor_cells()
        pct = float(100 * (best[out] > req.threshold_dbm).mean())
        gnb = engine.describe(sectors)
        cov = dict(
            grid=tw.grid, rows="row 0 = southernmost (y ascending); column 0 = westernmost",
            rsrp_dbm=[None if not o else round(float(v), 1) for v, o in zip(best.ravel(), out.ravel())],
            serving=[int(s) if o else -1 for s, o in zip(serving.ravel(), out.ravel())],
            outdoor_cells=int(out.sum()), threshold_dbm=req.threshold_dbm, pct_above_threshold=round(pct, 1),
            gnb_assumptions=gnb,
            ue_assumptions=f"UE {ue['height_m']:g} m, 1x1 iso (Sionna's radio map ignores the UE array)",
            label=(f"Coverage (RSRP > {req.threshold_dbm:g} dBm): {pct:.1f} % of outdoor area with {gnb}; "
                   f"{_ray_note(req.rays)}; {SCENE_LABEL[req.scene]}"),
            scene=req.scene,
            ue_antenna_note=(None if (ue["array"], ue["pattern"]) == ("1x1", "iso") else
                             f"The map assumes a 1x1 iso UE; the per-UE numbers use the chosen "
                             f"{ue['array']} {ue['pattern']} UE."))
    return dict(assumptions=f"{engine.describe(sectors, ue)}; {_ray_note(req.rays)}; {SCENE_LABEL[req.scene]}", scene=req.scene,
                rays=req.rays, ues=ues, coverage=cov, cache=cache_state, elapsed_s=round(time.time() - t0, 2),
                sector_names=names, carrier=carrier)


# ---------------------------------------------------------------------- the app
_sim_lock = asyncio.Lock()                      # one simulation at a time


def _warmup_done(fut):
    _state["ready_s"] = round(time.time() - _state["started"], 1)
    if fut.exception() is not None:
        _state["warmup_error"] = repr(fut.exception())
        print("warm-up failed:", _state["warmup_error"], flush=True)
    else:
        print(f"ready: default coverage map computed in {_state['ready_s']} s", flush=True)


@asynccontextmanager
async def _lifespan(app):
    """Load the scene and pre-compute the default coverage map in the background (a cache hit when the tab opens)."""
    req = SimulateRequest(sectors=[Sector(**s) for s in engine.default_sectors()])
    _state["started"] = time.time()
    _state["warmup"] = asyncio.get_running_loop().run_in_executor(_pool, _simulate, req)
    _state["warmup"].add_done_callback(_warmup_done)
    yield


app = FastAPI(title=f"{'Campus' if ANON else 'IITGN'} 5G twin: Configure", lifespan=_lifespan)
_extra_origins = [o.strip() for o in os.environ.get("TWIN_CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=[PAGES_ORIGIN, "null", *_extra_origins],   # "null" = file:// page
                   allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?", allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type"],
                   allow_private_network=True)    # Chrome asks before a public https page may call localhost


@app.get("/health")
async def health():
    warm = _state.get("warmup")
    return dict(status="ok", ready=warm is not None and warm.done() and "warmup_error" not in _state,
                busy=_sim_lock.locked(), ready_after_s=_state.get("ready_s"), warmup_error=_state.get("warmup_error"),
                limits=dict(max_rays=MAX_RAYS, max_ues=MAX_UES, max_sectors=MAX_SECTORS, simulations_at_a_time=1))


@app.get("/defaults")
async def defaults():
    return dict(gnb=engine.GNB_DEFAULT, ue=engine.UE_DEFAULT, sectors=engine.default_sectors(),
                gnb_xy=engine.site_xy(), rays=DEFAULT_RAYS, ray_choices=list(RAY_CHOICES), study_rays=engine.sc.RAYS_PER_SECTOR,
                grid_m=engine.GRID_M, threshold_dbm=-110.0, max_ues=MAX_UES, max_sectors=MAX_SECTORS,
                area=dict(x=engine.sc.AREA_X, y=engine.sc.AREA_Y), frequency_hz=engine.sc.FREQUENCY_HZ,
                bandwidth_hz=engine.sc.BANDWIDTH_HZ, num_prb=engine.sc.NUM_PRB,
                category=f"A predictive digital twin of {'a' if ANON else 'the IITGN'} campus 5G radio network.",
                scenes={k: dict(label=v, available=engine.sc.SCENES[k].exists()) for k, v in SCENE_LABEL.items()})


@app.get("/operators")
async def operator_profiles():
    return OPERATORS


@app.get("/random_ues")
async def random_ues(n: int = 20, seed: int = 1, scene: Literal["v1", "v2"] = "v1"):
    if not 1 <= n <= MAX_UES:
        raise HTTPException(422, f"n must be 1..{MAX_UES}")
    xy = await _run(lambda: _twin(scene).random_ues(n, seed))
    return dict(ues=[dict(x=round(float(x), 2), y=round(float(y), 2)) for x, y in xy])


@app.get("/check_position")
async def check_position(x: float, y: float, scene: Literal["v1", "v2"] = "v1"):
    """Is (x, y) inside a building? (for moving a gNB in the Configure tab) A tower dropped there goes on the roof:
    rooftop_height_m = roof + the mast of config/operators.yaml."""
    inside_area = engine.sc.AREA_X[0] <= x <= engine.sc.AREA_X[1] and engine.sc.AREA_Y[0] <= y <= engine.sc.AREA_Y[1]
    roof = float(await _run(lambda: _twin(scene).height_below(np.array([[x, y]]))[0]))
    return dict(x=x, y=y, inside_building=roof > 0.5, roof_m=round(roof, 1), inside_area=inside_area,
                rooftop_height_m=round(roof + OPERATORS["mast_height_m"], 1) if roof > 0.5 else None)


@app.post("/simulate")
async def simulate(req: SimulateRequest):
    warm = _state.get("warmup")
    if warm is not None and not warm.done():            # the start-up map: wait for it (usually a cache hit after)
        await asyncio.wait([asyncio.shield(warm)])
    if _sim_lock.locked():
        raise HTTPException(429, "Another simulation is running (this server runs one at a time); "
                                 "try again when it finishes.")
    async with _sim_lock:
        return await _run(_simulate, req)


# ---------------------------------------------------------------------- Strategies tab: allocation on the current towers
class AllocateRequest(BaseModel):
    sectors: list[Sector]
    ue: UESettings = UESettings()
    carrier: Carrier | None = None
    n_ues: int = Field(default=100, ge=10, le=100)
    seed: int = Field(default=1, ge=0, le=10_000)
    rays: int = 200_000
    scene: Literal["v1", "v2"] = "v1"

    _sectors = field_validator("sectors")(SimulateRequest.sector_list.__func__)
    _rays = field_validator("rays")(SimulateRequest.ray_choice.__func__)

    @model_validator(mode="after")
    def nr_100mhz(self):
        c = self.carrier.resolved() if self.carrier is not None else engine.DEFAULT_CARRIER
        if c["prbs"] != engine.sc.NUM_PRB or c["re_per_unit"] != 12:
            raise ValueError(f"the allocation study models a 5G carrier of {engine.sc.NUM_PRB} PRBs (100 MHz at 30 kHz); "
                             f"choose such a coverage layer in the Configure tab")
        return self


def _allocate(req: AllocateRequest):
    from server import alloc_page
    t0 = time.time()
    tw = _twin(req.scene)
    sectors = [_sector_dict(s) for s in req.sectors]
    names = [s["name"] for s in sectors]
    carrier, _ = _carrier(req)
    xy = np.asarray(tw.random_ues(req.n_ues, req.seed), float)
    tr = tw.trace_ues(sectors, req.ue.model_dump(), xy, rays=req.rays, carrier=carrier)
    # power per PRB (12 REs) from each sector, as twin/radio.prb_power_mw gives the allocation study (with 1x1 arrays
    # exactly that; with larger arrays the best beam towards each UE, also for the interferers: pessimistic)
    rx = 10 ** ((tr["rsrp_dbm"] + 10 * np.log10(12)) / 10)
    site = [n.split("-")[0] if "-" in n else n[0] for n in names]
    near = alloc_page.nearest_custom(xy, [engine.xy_of(s) for s in sectors], [s["azimuth_deg"] for s in sectors], site)
    block, m, _ = alloc_page.placement(rx, xy, req.seed, alloc_page.P.SEED_FADING + req.seed, {"nearest": near})
    thr = {c: np.array(v) for c, v in block["throughput_mbps"].items()}
    return dict(sectors=[dict(name=n, x=float(engine.xy_of(s)[0]), y=float(engine.xy_of(s)[1]), height_m=s["height_m"],
                              site=site[i]) for i, (n, s) in enumerate(zip(names, sectors))],
                drops=1, ues_per_drop=req.n_ues, ttis=alloc_page.P.AllocParams().ttis, n_prb=engine.sc.NUM_PRB,
                metrics=alloc_page.METRICS,
                stats={"/".join(c): {k: [round(v[k], 4), None] for k in alloc_page.METRICS} for c, v in m.items()},
                cdf={c: [round(float(q), 3) for q in np.percentile(v, np.arange(101))] for c, v in thr.items()},
                cdf_ues=req.n_ues, placement=block, carrier=carrier, rays=req.rays, scene=req.scene,
                elapsed_s=round(time.time() - t0, 1))


@app.post("/allocate")
async def allocate(req: AllocateRequest):
    if _sim_lock.locked():
        raise HTTPException(429, "Another simulation is running (this server runs one at a time); try again when it finishes.")
    async with _sim_lock:
        return await _run(_allocate, req)


# ---------------------------------------------------------------------- Mobility tab: handover rule -> timeline
class TimelineRequest(BaseModel):
    route: int
    offset_db: float = Field(default=3.0, ge=0, le=20)        # the study: 3 dB
    ttt_steps: int = Field(default=2, ge=1, le=20)            # the study: 2 steps


_timelines = LRU(64)


def _walk_routes():
    """The routes the page walks: task 10's v2 routes if saved (as run.py does), else the routes inside twin.html
    (the Docker image builds it from the published page's data; data/study_v2/ is not in the repository), else
    data/twin.json's."""
    import json
    f = ROOT / "data" / "study_v2" / "walk_routes.json"
    if "walk" not in _state:
        if f.exists():
            _state["walk"] = json.loads(f.read_text())["routes"]
        elif (ROOT / "twin.html").exists():
            page, mark = (ROOT / "twin.html").read_text(encoding="utf-8"), "const DATA = "
            data, _ = json.JSONDecoder().raw_decode(page[page.index(mark) + len(mark):])
            _state["walk"] = data["twin"]["routes"]
        else:
            _state["walk"] = json.loads((ROOT / "data" / "twin.json").read_text())["routes"]
    return _state["walk"]


def _timeline(req: TimelineRequest):
    import run                                                        # the page's own network simulation
    key = (req.route, round(req.offset_db, 2), req.ttt_steps)
    hit = _timelines.get(key)
    if hit is None:
        route = next((r for r in _walk_routes() if r["id"] == req.route), None)
        if route is None:
            raise HTTPException(404, f"no route {req.route}")
        net, _ = run.simulate(route, SECTOR_NAMES, req.offset_db, req.ttt_steps)
        log = net.log
        ho = [dict(step=e["step"], target=e["fields"]["target_cell"]) for e in log if e.get("message") == "HandoverRequest"]
        hit = dict(route=req.route, offset_db=req.offset_db, ttt_steps=req.ttt_steps, xn_handovers=ho,
                   log=run.page_log(log))
        _timelines.put(key, hit)
    return hit


@app.post("/timeline")
async def timeline(req: TimelineRequest):
    return await asyncio.to_thread(_timeline, req)        # pure Python, not on the Sionna worker thread


@app.get("/")
async def page():
    page = ROOT / "twin.html"
    if page.exists():
        # no-store: run.py rewrites twin.html, and a cached copy would hide the change (old tabs, old buttons)
        return FileResponse(page, headers={"Cache-Control": "no-store"})
    return HTMLResponse("twin.html not found: run <code>.venv/bin/python run.py</code> first, then reload.", 404)

