"""Validate, evaluate, convert, and compile MCF 1.0, 1.1, and 1.2-rc.1 packages."""

from .compiler import CompileResult, SingleFileResult, compile_course, compile_single_file
from .downlevel import DownlevelChange, downlevel_package
from .model import ValidationError
from .package import (
    ParseOptions,
    ValidationResult,
    capabilities,
    parse_course,
    parse_package,
    parse_package_set,
    validate_capability_declaration,
    validate_package,
)

__all__ = [
    "CompileResult",
    "DownlevelChange",
    "ParseOptions",
    "SingleFileResult",
    "ValidationError",
    "ValidationResult",
    "capabilities",
    "compile_course",
    "compile_single_file",
    "downlevel_package",
    "parse_course",
    "parse_package",
    "parse_package_set",
    "validate_capability_declaration",
    "validate_package",
]
__version__ = "1.2.0rc1"
