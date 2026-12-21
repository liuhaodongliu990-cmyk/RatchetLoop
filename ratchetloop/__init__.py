"""RatchetLoop — Constitutional Ratchet RSI (CR-RSI) Engineering Framework.

A universal, language-agnostic, deterministic control-plane framework for safe,
metered, anti-Goodhart, long-horizon recursive self-improvement on any software
repository.
"""

from __future__ import annotations

__version__ = "0.2.0"

from ratchetloop.config import ControlPlaneConfig, load_control_plane_config

__all__ = [
    "__version__",
    "ControlPlaneConfig",
    "load_control_plane_config",
]
