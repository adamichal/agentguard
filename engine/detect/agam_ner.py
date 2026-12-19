"""agam — optional DictaBERT NER layer (Author: Agam Cohen).

Off unless a model is available. Turn it on with environment variables:

  AGENTGUARD_NER_MODEL   Hugging Face id or local folder. Default when enabled: dicta-il/dictabert-ner
                         (char offsets via the token-classification pipeline). A model id that contains
                         "joint" (dicta-il/dictabert-joint) is run through its own predict() method.
  AGENTGUARD_NER=1       enable with the default model.
  AGENTGUARD_NER_ONNX    folder of an ONNX export (optimum); used instead of PyTorch when set.

Needs: transformers (+ torch, or onnxruntime + optimum for ONNX). If anything is missing the layer
reports itself unavailable and the detector runs on rules only; it never raises at import time.

STATUS: written against the public model cards, NOT tested in the sandbox where this was written
(no network to download the weights). Run engine/detect/agam_tests/agam_ner_test.py on a machine
with the model before relying on it.
"""
from __future__ import annotations

import logging
import os

from agentguard_contracts import Category

from engine.detect.agam_patterns import RawHit

log = logging.getLogger(__name__)

LABELS = {
    "PER": Category.PERSON, "PERSON": Category.PERSON,
    "ORG": Category.ORG,
    "GPE": Category.LOCATION, "LOC": Category.LOCATION, "FAC": Category.LOCATION,
}

MAX_CHARS = 1500          # long input is cut into windows on sentence/space boundaries


class DictaNer:
    def __init__(self, model_id: str | None = None):
        self.model_id = model_id or os.environ.get("AGENTGUARD_NER_MODEL") or "dicta-il/dictabert-ner"
        self.onnx_dir = os.environ.get("AGENTGUARD_NER_ONNX")
        self._pipe = None
        self._joint = None
        self.error: str | None = None
        try:
            self._load()
        except Exception as e:  # missing package, no weights, no network...
            self.error = f"{type(e).__name__}: {e}"
            log.warning("DictaBERT NER unavailable (%s); rules only", self.error)

    @property
    def available(self) -> bool:
        return self._pipe is not None or self._joint is not None

    def _load(self) -> None:
        from transformers import AutoTokenizer  # noqa: PLC0415  (optional dependency)
        if "joint" in self.model_id:
            from transformers import AutoModel  # noqa: PLC0415
            tok = AutoTokenizer.from_pretrained(self.model_id)
            model = AutoModel.from_pretrained(self.model_id, trust_remote_code=True)
            model.eval()
            self._joint = (model, tok)
            return
        from transformers import pipeline  # noqa: PLC0415
        if self.onnx_dir:
            from optimum.onnxruntime import ORTModelForTokenClassification  # noqa: PLC0415
            model = ORTModelForTokenClassification.from_pretrained(self.onnx_dir)
            tok = AutoTokenizer.from_pretrained(self.onnx_dir)
            self._pipe = pipeline("token-classification", model=model, tokenizer=tok,
                                  aggregation_strategy="simple")
        else:
            self._pipe = pipeline("token-classification", model=self.model_id,
                                  aggregation_strategy="simple")

    # -------------------------------------------------------------- inference
    def find(self, text: str) -> list[RawHit]:
        if not self.available or not text.strip():
            return []
        hits: list[RawHit] = []
        for off, chunk in _windows(text, MAX_CHARS):
            try:
                hits.extend(self._find_pipe(chunk, off) if self._pipe else self._find_joint(chunk, off))
            except Exception as e:
                log.warning("NER failed on a window: %s", e)
        return hits

    def find_many(self, texts: list[str], batch_size: int = 16) -> list[list[RawHit]]:
        """NER for many segments at once (one batched model call instead of one call per
        segment; this is what makes a 20-page document fast enough)."""
        out: list[list[RawHit]] = [[] for _ in texts]
        if not self.available:
            return out
        pieces = [(i, off, chunk) for i, t in enumerate(texts) if t.strip() for off, chunk in _windows(t, MAX_CHARS)]
        if not pieces:
            return out
        try:
            if self._pipe is not None:
                results = self._pipe([c for _, _, c in pieces], batch_size=batch_size)
                for (i, off, chunk), ents in zip(pieces, results):
                    out[i].extend(self._hits_from_pipe(ents, chunk, off))
            else:
                model, tok = self._joint
                for k in range(0, len(pieces), batch_size):
                    part = pieces[k:k + batch_size]
                    res = model.predict([c for _, _, c in part], tok, output_style="json")
                    for (i, off, chunk), r in zip(part, res):
                        out[i].extend(self._hits_from_joint(r, chunk, off))
        except Exception as e:
            log.warning("batched NER failed (%s); falling back to one segment at a time", e)
            return [self.find(t) for t in texts]
        return out

    def _find_pipe(self, chunk: str, off: int) -> list[RawHit]:
        return self._hits_from_pipe(self._pipe(chunk), chunk, off)

    def _hits_from_pipe(self, ents, chunk: str, off: int) -> list[RawHit]:
        out = []
        for ent in ents:
            cat = LABELS.get(str(ent.get("entity_group", "")).upper())
            if cat is None:
                continue
            span = fix_span(chunk, int(ent["start"]), int(ent["end"]), cat)
            if span:
                out.append(RawHit(off + span[0], off + span[1], cat, float(ent.get("score", 0.8)), "ner", "dictabert"))
        return out

    def _find_joint(self, chunk: str, off: int) -> list[RawHit]:
        model, tok = self._joint
        return self._hits_from_joint(model.predict([chunk], tok, output_style="json")[0], chunk, off)

    def _hits_from_joint(self, res, chunk: str, off: int) -> list[RawHit]:
        out, pos = [], 0
        for ent in res.get("ner_entities", []) or []:
            cat = LABELS.get(str(ent.get("label", "")).upper())
            phrase = ent.get("phrase", "")
            if cat is None or not phrase:
                continue
            i = chunk.find(phrase, pos)
            if i < 0:
                i = chunk.find(phrase)
            if i < 0:
                continue
            pos = i + len(phrase)
            span = fix_span(chunk, i, i + len(phrase), cat)
            if span:
                out.append(RawHit(off + span[0], off + span[1], cat, 0.85, "ner", "dictabert-joint"))
        return out


_WORD_CHARS = set("'\"׳״-")
_PREFIX_LETTERS = "ובכלמשה"
# generic institutions that NER tags as ORG but are not sensitive (legal documents are full of them)
_GENERIC_ORG = ("בית משפט", "בית המשפט", "בית הדין", "משאבי אנוש")


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch in _WORD_CHARS


def fix_span(text: str, s: int, e: int, cat: Category) -> tuple[int, int] | None:
    """Clean a model span: grow it to whole words (sub-word pieces cut names short),
    drop attached Hebrew prefix letters ("בחיפה" -> "חיפה", "ובנק" -> "בנק"), trim punctuation."""
    while s > 0 and _is_word_char(text[s - 1]):
        s -= 1
    while e < len(text) and _is_word_char(text[e]):
        e += 1
    while s < e and not text[s].isalnum():
        s += 1
    while e > s and not text[e - 1].isalnum() and text[e - 1] not in "'׳":
        e -= 1
    if e - s < 2:
        return None
    from engine.detect import agam_lexicon as L  # noqa: PLC0415
    known = ({c.split()[0] for c in L.CITIES_HE} | L.FIRST_NAMES_HE | set(L.ORG_HEADS_HE)
             | {"בית", "בנק", "עיריית", "מרכז", "משרד", "רחוב"})
    word = text[s:e].split()[0]
    for i in (2, 1):
        pre, rest = word[:i], word[i:]
        if len(rest) >= 2 and all(c in _PREFIX_LETTERS for c in pre) and word not in known and \
                (rest in known or (pre == "ו" and len(rest) >= 3)):
            s += i
            break
    span = text[s:e]
    if cat == Category.ORG and any(span.startswith(g) for g in _GENERIC_ORG):
        return None
    return s, e


def _windows(text: str, size: int):
    pos = 0
    while pos < len(text):
        end = min(len(text), pos + size)
        if end < len(text):
            cut = max(text.rfind("\n", pos, end), text.rfind(". ", pos, end), text.rfind(" ", pos, end))
            if cut > pos + size // 2:
                end = cut + 1
        yield pos, text[pos:end]
        pos = end


_instance: DictaNer | None = None


def get_ner() -> DictaNer | None:
    """The shared NER layer, or None when it is not enabled."""
    global _instance
    if not (os.environ.get("AGENTGUARD_NER") == "1" or os.environ.get("AGENTGUARD_NER_MODEL")
            or os.environ.get("AGENTGUARD_NER_ONNX")):
        return None
    if _instance is None:
        _instance = DictaNer()
    return _instance if _instance.available else None


__all__ = ["DictaNer", "get_ner"]
