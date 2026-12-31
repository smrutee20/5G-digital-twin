"""
Operator profiles (config/operators.yaml): operator -> generation -> bands, Tx power and tilt ranges, with defaults.

  load()     the YAML, checked, with each band's PRBs filled in (3GPP tables below); what GET /operators serves
  carrier()  (generation, frequency, bandwidth, subcarrier spacing) -> how the radio twin measures that carrier

The values in the YAML are defaults to verify (see the file's header), not licence data.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "config" / "operators.yaml"
GENERATIONS = ["2G", "3G", "4G", "5G"]

# transmission bandwidth in PRBs: LTE (TS 36.101 Table 5.6-1) and NR FR1 (TS 38.101-1 Table 5.3.2-1)
LTE_PRB = {1.4: 6, 3: 15, 5: 25, 10: 50, 15: 75, 20: 100}
NR_PRB = {15: {5: 25, 10: 52, 15: 79, 20: 106, 25: 133, 30: 160, 40: 216, 50: 270},
          30: {5: 11, 10: 24, 15: 38, 20: 51, 25: 65, 30: 78, 40: 106, 50: 133, 60: 162, 70: 189, 80: 217,
               90: 245, 100: 273}}
UMTS_CHIP_HZ = 3.84e6                    # 3G: noise over the chip-rate bandwidth of the 5 MHz carrier


def prbs(generation, bandwidth_mhz, scs_khz):
    if generation == "4G":
        return LTE_PRB[bandwidth_mhz]
    if generation == "5G":
        return NR_PRB[scs_khz][bandwidth_mhz]
    return None


def carrier(generation, frequency_hz, bandwidth_hz, scs_khz=None):
    """
    How a carrier is measured:
      re_per_carrier  the received power is per resource element for 4G/5G (PRBs x 12), per carrier for 2G/3G (1)
      re_per_unit     resource elements in one SINR unit: a PRB (12) for 4G/5G, the carrier (1) for 2G/3G
      noise_bw_hz     noise bandwidth of that unit
    The study's carrier (5G, 30 kHz, 100 MHz) gives 273 x 12, 12 and 360 kHz: exactly server/engine.py's constants.
    """
    bw_mhz = round(bandwidth_hz / 1e6, 1)
    bw_mhz = int(bw_mhz) if bw_mhz == int(bw_mhz) else bw_mhz
    if generation in ("4G", "5G"):
        n = prbs(generation, bw_mhz, scs_khz)
        return dict(frequency_hz=frequency_hz, bandwidth_hz=bandwidth_hz, prbs=n, re_per_carrier=12 * n,
                    re_per_unit=12, noise_bw_hz=12 * scs_khz * 1e3)
    return dict(frequency_hz=frequency_hz, bandwidth_hz=bandwidth_hz, prbs=None, re_per_carrier=1, re_per_unit=1,
                noise_bw_hz=UMTS_CHIP_HZ if generation == "3G" else bandwidth_hz)


def _range(r, where):
    if not (isinstance(r, dict) and r.get("min") <= r.get("default") <= r.get("max")):
        raise ValueError(f"{where}: need min <= default <= max, got {r}")


def load(path=FILE):
    import yaml
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for op, o in cfg["operators"].items():
        if sorted(o["generations"]) != sorted(GENERATIONS):
            raise ValueError(f"{op}: list every generation {GENERATIONS} (available: false for the ones it does not run)")
        for g, gen in o["generations"].items():
            where = f"{op} {g}"
            if not gen.get("available"):
                gen.setdefault("note", "Not run by this operator.")
                continue
            if gen["default_band"] not in gen["bands"]:
                raise ValueError(f"{where}: default_band {gen['default_band']} is not in bands")
            _range(gen["tx_power_dbm"], where + " tx_power_dbm")
            _range(gen["tilt_deg"], where + " tilt_deg")
            for b, band in gen["bands"].items():
                bw = band["bandwidth_mhz"]
                if bw["default"] not in bw["options"]:
                    raise ValueError(f"{where} {b}: default bandwidth not in options")
                if not 400 <= band["frequency_mhz"] <= 7125:
                    raise ValueError(f"{where} {b}: {band['frequency_mhz']} MHz is outside 400-7125 MHz (FR1)")
                if g in ("4G", "5G"):
                    band.setdefault("scs_khz", 15)
                    band["prbs"] = {str(w): prbs(g, w, band["scs_khz"]) for w in bw["options"]}   # KeyError: not a 3GPP width
                elif g == "3G" and bw["options"] != [5]:
                    raise ValueError(f"{where} {b}: a 3G carrier is 5 MHz")
                elif g == "2G" and bw["options"] != [0.2]:
                    raise ValueError(f"{where} {b}: a 2G carrier is 0.2 MHz")
    if not cfg["operators"].get("study"):
        raise ValueError("keep the 'study' operator: the three default sites use it")
    return cfg
