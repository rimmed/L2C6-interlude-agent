"""
Making things: the recipes a character knows and the work itself.

Only the mechanics live here; what is worth making, and when, is decided elsewhere (:mod:`l2_agent.market`,
:mod:`l2_agent.character`, :mod:`l2_agent.mind`). The package knows none of them.
"""

from .recipes import Recipe, RecipeBook
from .workshop import Workshop

__all__ = ["Recipe", "RecipeBook", "Workshop"]
