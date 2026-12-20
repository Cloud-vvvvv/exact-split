"""ExactSplit: split money to the cent, prove no cent is lost."""

from .core import (
    ExactSplitError,
    allocate,
    format_minor,
    parse_money_to_minor,
    parse_request,
    parse_weight,
)

__version__ = "1.0.0"

__all__ = [
    "ExactSplitError",
    "allocate",
    "format_minor",
    "parse_money_to_minor",
    "parse_request",
    "parse_weight",
    "__version__",
]
