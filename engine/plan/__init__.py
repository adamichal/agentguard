"""Planner: findings -> EditPlan (vault pseudonyms, amount ranges, redaction), apply_text.

    from engine.plan import PseudonymPlanner
"""
_EXPORTS = {"PseudonymPlanner", "protect_file", "protect_text"}


def __getattr__(name):  # lazy, so `python -m engine.plan.pseudonym_planner` runs cleanly
    if name in _EXPORTS:
        from engine.plan import pseudonym_planner
        return getattr(pseudonym_planner, name)
    raise AttributeError(name)


__all__ = sorted(_EXPORTS)
