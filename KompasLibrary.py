"""Convenient entry point for scripts using the KOMPAS-3D library."""

from kompas_parts import KompasLibrary as _KompasLibrary


def connect() -> _KompasLibrary:
    return _KompasLibrary.connect()
