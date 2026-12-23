"""Detector: rules + checksums + dictionary + injection rules, optional DictaBERT NER.

    from engine.detect import HybridDetector
"""
_EXPORTS = {"HybridDetector", "default_policy", "detect_file", "detect_text"}


def __getattr__(name):  # lazy, so `python -m engine.detect.hybrid_detector` runs cleanly
    if name in _EXPORTS:
        from engine.detect import hybrid_detector
        return getattr(hybrid_detector, name)
    raise AttributeError(name)


__all__ = sorted(_EXPORTS)
