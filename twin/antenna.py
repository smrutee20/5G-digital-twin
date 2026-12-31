"""
A macro-panel sector antenna for the radio twin: the TR 38.901 sector pattern (Table 7.3-1) with a configurable vertical
half-power beamwidth and an electrical downtilt, normalised to unit radiated power.

    A_V(theta) = -min(12 ((theta - 90 deg - tilt_e) / theta_3dB)^2, SLA_V)       (theta: zenith angle; tilt_e > 0: down)
    A_H(phi)   = -min(12 (phi / phi_3dB)^2, A_max)                               (phi: azimuth from boresight)
    A          = -min(-(A_V + A_H), A_max)       [dB],   gain = G0 + A,   G0 such that the gain integrates to 4 pi

Defaults: phi_3dB = 65 deg, A_max = SLA_V = 30 dB (front-to-back and side-lobe limits). With theta_3dB = 65 deg and no
tilt this is TR 38.901's element shape up to its peak gain (8 dBi there by definition; 9.8 dBi from the normalisation here,
because the 30 dB floor also radiates).
A real macro panel has a narrow vertical beam (about 7-10 deg at 3.5 GHz) and a peak gain of about 15-18 dBi.

  gain_db(theta, phi, ...)      numpy, angles in radians, the antenna's own frame (theta from its vertical axis, phi from
                                its boresight); used by the validation's offline pattern sweep
  peak_gain_db(...)             G0
  register(name, ...)           the same pattern as a Sionna RT antenna pattern (vertically polarised), so a scene's
                                tx_array can use it: PlanarArray(..., pattern=name)
The tilt is electrical: it moves the vertical beam only; the antenna's orientation (mechanical tilt) is separate.
"""
from functools import lru_cache

import numpy as np

PHI_3DB = 65.0
A_MAX = 30.0
SLA_V = 30.0


def _a_db(theta, phi, theta_3db, tilt_deg, phi_3db=PHI_3DB, a_max=A_MAX, sla_v=SLA_V):
    th = np.degrees(theta)
    ph = (np.degrees(phi) + 180.0) % 360.0 - 180.0
    a_v = -np.minimum(12.0 * ((th - 90.0 - tilt_deg) / theta_3db) ** 2, sla_v)
    a_h = -np.minimum(12.0 * (ph / phi_3db) ** 2, a_max)
    return -np.minimum(-(a_v + a_h), a_max)


@lru_cache(maxsize=256)
def peak_gain_db(theta_3db, tilt_deg=0.0, phi_3db=PHI_3DB, a_max=A_MAX, sla_v=SLA_V, n=721):
    """G0: the peak gain [dBi] that makes the pattern radiate unit power (integral of the gain over the sphere = 4 pi)."""
    th = np.linspace(0, np.pi, n)
    ph = np.linspace(-np.pi, np.pi, 2 * n - 1)
    T, P = np.meshgrid(th, ph, indexing="ij")
    g = 10 ** (_a_db(T, P, theta_3db, tilt_deg, phi_3db, a_max, sla_v) / 10)
    integral = np.trapezoid(np.trapezoid(g * np.sin(T), ph, axis=1), th)
    return float(10 * np.log10(4 * np.pi / integral))


def gain_db(theta, phi, theta_3db, tilt_deg=0.0, phi_3db=PHI_3DB, a_max=A_MAX, sla_v=SLA_V):
    """Gain [dBi] of the panel towards (theta, phi) in its own frame (radians)."""
    return peak_gain_db(float(theta_3db), float(tilt_deg), phi_3db, a_max, sla_v) + \
        _a_db(np.asarray(theta, float), np.asarray(phi, float), theta_3db, tilt_deg, phi_3db, a_max, sla_v)


def register(name, theta_3db, tilt_deg=0.0, phi_3db=PHI_3DB, a_max=A_MAX, sla_v=SLA_V):
    """Register the panel as a vertically polarised Sionna RT antenna pattern under `name` (idempotent)."""
    import drjit as dr
    import mitsuba as mi
    from sionna.rt.antenna_pattern import PolarizedAntennaPattern, register_antenna_pattern
    g0 = peak_gain_db(float(theta_3db), float(tilt_deg), phi_3db, a_max, sla_v)
    t3, p3, tilt = np.radians(theta_3db), np.radians(phi_3db), np.radians(tilt_deg)

    def v_pattern(theta, phi):
        phi = phi + dr.pi
        phi -= dr.floor(phi / (2. * dr.pi)) * 2. * dr.pi
        phi -= dr.pi
        a_v = -dr.minimum(12. * ((theta - dr.pi / 2. - tilt) / t3) ** 2, sla_v)
        a_h = -dr.minimum(12. * (phi / p3) ** 2, a_max)
        a_db = -dr.minimum(-(a_v + a_h), a_max) + g0
        return mi.Complex2f(dr.sqrt(dr.power(10., a_db / 10.)), 0)

    def factory(*, polarization, polarization_model="tr38901_2"):
        return PolarizedAntennaPattern(v_pattern=v_pattern, polarization=polarization,
                                       polarization_model=polarization_model)
    register_antenna_pattern(name, factory)
    return name
