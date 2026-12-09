"""Meaning-based text vectors with zero dependencies.

Uses a Model2Vec static embedding model (default: minishlab/potion-base-8M, ~30 MB).
A sentence vector is the weighted mean of its token vectors, so no neural network
has to run: we only look up rows in model.safetensors (read straight from disk).

  python embed.py --download          download the model (once)
  python embed.py "text a" "text b"   print the similarity of two texts

If the model isn't downloaded, available() is False and memory falls back to fuzzy
word matching.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import struct
import sys
import unicodedata
import urllib.request
from array import array
from pathlib import Path

# Benchmarked on real memory-style questions: potion-base-8M (with filler words removed)
# beat potion-base-32M and potion-retrieval-32M (9/11 vs 7/11) and loads instantly.
RECOMMENDED = "minishlab/potion-base-8M"


def _configured_model() -> str:
    if os.environ.get("TIERED_MEMORY_MODEL"):
        return os.environ["TIERED_MEMORY_MODEL"]
    base = os.environ.get("TIERED_MEMORY_FILE")
    cfg = (Path(base).parent if base else Path.home() / ".claude" / "tiered-memory") / "config.json"
    try:
        return json.loads(cfg.read_text(encoding="utf-8")).get("embed_model") or RECOMMENDED
    except Exception:
        return RECOMMENDED


DEFAULT_MODEL = _configured_model()
FILES = ("config.json", "tokenizer.json", "model.safetensors")
_DTYPES = {"F32": ("f", 4), "F16": ("e", 2), "F64": ("d", 8), "I8": ("b", 1),
           "I32": ("i", 4), "I64": ("q", 8), "U8": ("B", 1)}


def model_dir() -> Path:
    base = os.environ.get("TIERED_MEMORY_FILE")
    root = Path(base).parent if base else Path.home() / ".claude" / "tiered-memory"
    return root / "model" / DEFAULT_MODEL.replace("/", "--")


def download(quiet: bool = False) -> Path:
    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        target = d / f
        if target.exists() and target.stat().st_size > 0:
            continue
        url = f"https://huggingface.co/{DEFAULT_MODEL}/resolve/main/{f}"
        if not quiet:
            print(f"downloading {url}")
        tmp = target.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as out:
            while chunk := r.read(1 << 20):
                out.write(chunk)
        os.replace(tmp, target)
    return d


# ---------------------------------------------------------------- tokenizer
class _Tokenizer:
    """Enough of HuggingFace tokenizers for WordPiece and Unigram models."""

    def __init__(self, spec: dict):
        self.spec = spec
        model = spec["model"]
        self.kind = model.get("type", "WordPiece")
        if self.kind == "Unigram":
            self.vocab = {tok: i for i, (tok, _) in enumerate(model["vocab"])}
            self.scores = [s for _, s in model["vocab"]]
            self.unk = model.get("unk_id")
        else:
            self.vocab = model["vocab"]
            self.prefix = model.get("continuing_subword_prefix", "##")
            self.max_chars = model.get("max_input_chars_per_word", 100)
            unk_tok = model.get("unk_token", "[UNK]")
            self.unk = self.vocab.get(unk_tok)
        self.lower, self.strip_accents = self._normalizer_flags(spec.get("normalizer"))
        self.metaspace = "Metaspace" in json.dumps(spec.get("pre_tokenizer"))

    @staticmethod
    def _normalizer_flags(n) -> tuple[bool, bool]:
        if not n:
            return False, False
        s = json.dumps(n)
        lower = '"lowercase": true' in s or '"Lowercase"' in s
        strip = '"strip_accents": true' in s or '"StripAccents"' in s or (
            '"BertNormalizer"' in s and lower and '"strip_accents": null' in s)
        return lower, strip

    def _normalize(self, text: str) -> str:
        if self.lower:
            text = text.lower()
        if self.strip_accents:
            text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
        return text

    def _words(self, text: str) -> list[str]:
        return re.findall(r"\w+|[^\w\s]", text, re.UNICODE)

    def _wordpiece(self, word: str) -> list[int]:
        if len(word) > self.max_chars:
            return [self.unk] if self.unk is not None else []
        out, start = [], 0
        while start < len(word):
            end, cur = len(word), None
            while start < end:
                piece = word[start:end] if start == 0 else self.prefix + word[start:end]
                if piece in self.vocab:
                    cur = self.vocab[piece]
                    break
                end -= 1
            if cur is None:
                return [self.unk] if self.unk is not None else []
            out.append(cur)
            start = end
        return out

    def _unigram(self, word: str) -> list[int]:
        word = "▁" + word if self.metaspace else word
        n = len(word)
        best = [(-1e18, -1)] * (n + 1)
        best[0] = (0.0, -1)
        for end in range(1, n + 1):
            for start in range(max(0, end - 24), end):
                tid = self.vocab.get(word[start:end])
                if tid is not None and best[start][0] > -1e18:
                    sc = best[start][0] + self.scores[tid]
                    if sc > best[end][0]:
                        best[end] = (sc, start)
        if best[n][0] <= -1e18:
            return [self.unk] if self.unk is not None else []
        ids, end = [], n
        while end > 0:
            start = best[end][1]
            ids.append(self.vocab[word[start:end]])
            end = start
        return ids[::-1]

    def encode(self, text: str) -> list[int]:
        ids = []
        for w in self._words(self._normalize(text)):
            ids += self._unigram(w) if self.kind == "Unigram" else self._wordpiece(w)
        return [i for i in ids if i is not None and i != self.unk]


# ---------------------------------------------------------------- model
class _Tensor:
    def __init__(self, f, base: int, info: dict):
        self.f, self.fmt, self.size = f, *_DTYPES[info["dtype"]]
        self.shape = info["shape"]
        self.start = base + info["data_offsets"][0]
        self.row_len = self.shape[1] if len(self.shape) > 1 else 1

    def row(self, i: int) -> array:
        self.f.seek(self.start + i * self.row_len * self.size)
        a = array(self.fmt)
        a.frombytes(self.f.read(self.row_len * self.size))
        return a


class Embedder:
    def __init__(self, folder: Path):
        cfg = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        self.tok = _Tokenizer(json.loads((folder / "tokenizer.json").read_text(encoding="utf-8")))
        self.f = open(folder / "model.safetensors", "rb")
        n = struct.unpack("<Q", self.f.read(8))[0]
        header = json.loads(self.f.read(n))
        base = 8 + n
        key = "embeddings" if "embeddings" in header else "embedding.weight"
        self.emb = _Tensor(self.f, base, header[key])
        self.weights = _Tensor(self.f, base, header["weights"]) if "weights" in header else None
        self.mapping = _Tensor(self.f, base, header["mapping"]) if "mapping" in header else None
        self.dim = self.emb.shape[1]
        self.max_tokens = cfg.get("max_length") or 512
        self._cache: dict[int, list] = {}

    def _token_vec(self, tid: int):
        v = self._cache.get(tid)
        if v is None:
            row = self.mapping.row(tid)[0] if self.mapping else tid
            v = list(self.emb.row(row))
            if self.weights:
                w = self.weights.row(tid)[0]
                v = [x * w for x in v]
            self._cache[tid] = v
        return v

    def encode(self, text: str) -> list[float] | None:
        ids = self.tok.encode(text)[: self.max_tokens]
        if not ids:
            return None
        acc = [0.0] * self.dim
        for tid in ids:
            for j, x in enumerate(self._token_vec(tid)):
                acc[j] += x
        norm = math.sqrt(sum(x * x for x in acc)) or 1.0
        return [x / norm for x in acc]


_EMBEDDER: Embedder | None = None
_TRIED = False


def get() -> Embedder | None:
    """The embedder, or None if the model isn't downloaded or fails to load."""
    global _EMBEDDER, _TRIED
    if not _TRIED:
        _TRIED = True
        d = model_dir()
        if os.environ.get("TIERED_MEMORY_NO_EMBED") != "1" and all((d / f).exists() for f in FILES):
            try:
                _EMBEDDER = Embedder(d)
            except Exception as e:  # broken download etc.: fall back to fuzzy matching
                print(f"tiered-memory: embedding model failed to load: {e}", file=sys.stderr)
    return _EMBEDDER


def available() -> bool:
    return get() is not None


def cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) if a and b else 0.0   # vectors are unit length


# ---------------------------------------------------------------- vector cache
def _pack(v) -> str:
    return base64.b64encode(array("f", v).tobytes()).decode()


def _unpack(s: str) -> list[float]:
    a = array("f")
    a.frombytes(base64.b64decode(s))
    return list(a)


def _h(text: str) -> str:
    return hashlib.sha1(f"v2|{DEFAULT_MODEL}|{text}".encode()).hexdigest()[:12]


class VectorCache:
    """Sidecar file {memory_id: {h, v}} so each memory is only embedded once."""

    def __init__(self, memory_file: Path, encode=None):
        self.encode = encode            # text -> vector; defaults to the raw embedder
        self.path = memory_file.with_name("vectors.json")
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}
        self.dirty = False

    def vector(self, mem_id: str, text: str):
        e = get()
        if not e:
            return None
        h = _h(text)
        hit = self.data.get(mem_id)
        if hit and hit["h"] == h:
            return _unpack(hit["v"])
        v = (self.encode or e.encode)(text)
        if v is not None:
            self.data[mem_id] = {"h": h, "v": _pack(v)}
            self.dirty = True
        return v

    def prune(self, live_ids) -> None:
        live = set(live_ids)
        for k in [k for k in self.data if k not in live]:
            del self.data[k]
            self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        os.replace(tmp, self.path)
        self.dirty = False


if __name__ == "__main__":
    if "--download" in sys.argv:
        print("saved to", download())
        sys.exit(0)
    e = get()
    if not e:
        print("model not downloaded; run: python embed.py --download")
        sys.exit(1)
    texts = sys.argv[1:] or ["User lives in Finland", "where do I live", "User likes pixel art"]
    vecs = [e.encode(t) for t in texts]
    for i, t in enumerate(texts[1:], 1):
        print(f"{cosine(vecs[0], vecs[i]):.3f}  {texts[0]!r} vs {t!r}")
