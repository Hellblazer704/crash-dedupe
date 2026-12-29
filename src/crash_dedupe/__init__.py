"""Group stack traces into distinct bugs."""

from .normalize import Signature, signature
from .parse import ParseError, extract, parse
from .trace import ExceptionInfo, Frame, StackTrace

__version__ = "0.1.0"

__all__ = [
    "ExceptionInfo",
    "Frame",
    "ParseError",
    "Signature",
    "StackTrace",
    "extract",
    "parse",
    "signature",
]
