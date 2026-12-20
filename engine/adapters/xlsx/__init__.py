"""Excel (.xlsx) adapter. Real implementation of FileAdapter for .xlsx.

    from engine.adapters.xlsx import XlsxAdapter
"""
_EXPORTS = {"XlsxAdapter"}


def __getattr__(name):  # lazy, so `python -m engine.adapters.xlsx.adapter` runs cleanly
    if name in _EXPORTS:
        from engine.adapters.xlsx import adapter
        return getattr(adapter, name)
    raise AttributeError(name)


__all__ = sorted(_EXPORTS)
