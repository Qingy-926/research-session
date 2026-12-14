"""Legacy import path; the ECG renderer now lives in ``domains/ecg/render/catalog.py``."""

from research_session import domains
from research_session.figures import domain_render

_renderer = domain_render.module(domains.load("ecg"))
if _renderer is None:
    raise ImportError("The shipped ECG pack has no renderer")
_domain = _renderer.catalog

render_eer = _domain.render_eer
render_diagram = _domain.render_diagram
kernel_matrix_layout = _domain.kernel_matrix_layout
stage_layout = _domain.stage_layout
