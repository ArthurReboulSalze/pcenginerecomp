"""Locate configuration for standalone or nested authored CMake test builds."""
from pathlib import Path


def cmake_cache(binary_directory: Path, explicit=None):
    if explicit:
        candidate = Path(explicit).resolve()
        return candidate if candidate.is_file() else None
    directory = Path(binary_directory).resolve()
    # Standalone, nested add_subdirectory, and multi-config binary layouts.
    for parent in (directory, directory.parent, directory.parent.parent):
        candidate = parent / "CMakeCache.txt"
        if candidate.is_file():
            return candidate
    return None


def consumer_compiler():
    """The C++ compiler the toolkit under test was configured with.

    Consumer builds inside the tests must use the same compiler as the toolkit,
    not whichever ``clang++`` happens to be first on PATH: a hosted runner can
    carry an LLVM that is too old for its platform's standard library. Falls
    back to ``clang++`` then ``g++`` on PATH when no build cache is available.
    """
    import os
    import re
    import shutil
    cache = cmake_cache(Path(__file__).resolve().parent.parent / "build", os.environ.get("PCE_TEST_CMAKE_CACHE"))
    if cache is not None:
        for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"CMAKE_CXX_COMPILER:[A-Z]+=(.+)$", line)
            if match and match[1].strip():
                found = match[1].strip()
                resolved = found if Path(found).is_file() else shutil.which(found)
                if resolved:
                    return resolved
    return shutil.which("clang++") or shutil.which("g++")
