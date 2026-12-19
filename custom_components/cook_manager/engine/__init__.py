"""Cook engine: pure Python, no Home Assistant imports.

Everything in this package can be imported and tested without Home Assistant.
Temperatures are degrees Celsius, times are Unix seconds.
"""

from .cook import Cook, CookEvent, CookStatus
from .eta import Estimate, estimate_remaining
from .pit import PitWatch
from .recipes import Doneness, Recipe, RecipeError, Stage, build_stages, parse_recipe, timed_stages

__all__ = [
    "Cook",
    "CookEvent",
    "CookStatus",
    "Doneness",
    "Estimate",
    "PitWatch",
    "Recipe",
    "RecipeError",
    "Stage",
    "build_stages",
    "estimate_remaining",
    "parse_recipe",
    "timed_stages",
]
