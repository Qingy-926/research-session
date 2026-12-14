"""Legacy import path; the ECG panel renderer now lives in ``domains/ecg/render/panels.py``."""

from research_session import domains
from research_session.figures import domain_render

_renderer = domain_render.module(domains.load("ecg"))
if _renderer is None:
    raise ImportError("The shipped ECG pack has no renderer")
_domain = _renderer.panels

calibrated_ticks = _domain.calibrated_ticks
render_panels = _domain.render_panels
