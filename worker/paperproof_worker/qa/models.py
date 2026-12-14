"""The three small models behind search and answers. They run on a CPU, without torch.

All three are uncased BERT models with the same vocabulary. Files come from
`tools/fetch_qa_models.py`, which pins revision and checksum.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np

EMBEDDING_MODEL = "bge-small-en-v1.5"
EMBEDDING_DIM = 384
RERANK_MODEL = "ms-marco-MiniLM-L6-v2"
READER_MODEL = "minilm-uncased-squad2"
MAX_TOKENS = 512
# bge was trained with this in front of questions, and nothing in front of passages.
_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

Floats = np.ndarray[Any, np.dtype[np.float32]]


@dataclass(frozen=True)
class Span:
    """The best answer inside one passage. start == end: none."""

    start: int
    end: int
    score: float  # of the span, minus the score of "there is no answer here"


class Models(Protocol):
    def embed(self, texts: Sequence[str], query: bool = False) -> Floats: ...

    def rerank(self, question: str, passages: Sequence[str]) -> list[float]: ...

    def read(self, question: str, passages: Sequence[str]) -> list[Span]: ...


def models_dir() -> Path:
    return Path(os.environ.get("PP_QA_MODELS_DIR", "/opt/qa-models"))


# ---------------------------------------------------------------- reader, in numpy


def _gelu(x: Floats) -> Floats:
    # erf, Abramowitz and Stegun 7.1.26: off by at most 1.5e-7
    z = np.abs(x) * np.float32(1 / math.sqrt(2))
    t = 1 / (1 + np.float32(0.3275911) * z)
    poly = t * (
        0.254829592
        + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * np.float32(1.061405429))))
    )
    erf = np.sign(x) * (1 - poly * np.exp(-z * z))
    out: Floats = (0.5 * x * (1 + erf)).astype(np.float32)
    return out


def _norm(x: Floats, w: Floats, b: Floats) -> Floats:
    m = x.mean(-1, keepdims=True)
    s = np.sqrt(((x - m) ** 2).mean(-1, keepdims=True) + np.float32(1e-12))
    return np.asarray((x - m) / s * w + b, dtype=np.float32)


def load_safetensors(path: Path) -> dict[str, Floats]:
    raw = path.read_bytes()
    n = int.from_bytes(raw[:8], "little")
    head = json.loads(raw[8 : 8 + n])
    out = {}
    for name, t in head.items():
        if name != "__metadata__" and t["dtype"] == "F32":
            a, b = t["data_offsets"]
            out[name] = np.frombuffer(raw, dtype="<f4", count=(b - a) // 4, offset=8 + n + a).reshape(
                t["shape"]
            )
    return out


class BertReader:
    """BertForQuestionAnswering, one sequence at a time, so nothing needs padding."""

    def __init__(self, weights: dict[str, Floats], heads: int = 12):
        self.w, self.heads = weights, heads
        self.layers = 1 + max(int(k.split(".")[3]) for k in weights if k.startswith("bert.encoder.layer."))

    def _dense(self, name: str, x: Floats) -> Floats:
        out: Floats = x @ self.w[f"{name}.weight"].T + self.w[f"{name}.bias"]
        return out

    def _ln(self, name: str, x: Floats) -> Floats:
        return _norm(x, self.w[f"{name}.weight"], self.w[f"{name}.bias"])

    def logits(self, ids: Sequence[int], types: Sequence[int]) -> tuple[Floats, Floats]:
        n, e = len(ids), "bert.embeddings"
        x = (
            self.w[f"{e}.word_embeddings.weight"][list(ids)]
            + self.w[f"{e}.position_embeddings.weight"][:n]
            + self.w[f"{e}.token_type_embeddings.weight"][list(types)]
        )
        x = self._ln(f"{e}.LayerNorm", x)
        size = x.shape[1] // self.heads

        def split(t: Floats) -> Floats:
            return t.reshape(n, self.heads, size).transpose(1, 0, 2)

        for i in range(self.layers):
            p = f"bert.encoder.layer.{i}"
            q, k, v = (split(self._dense(f"{p}.attention.self.{m}", x)) for m in ("query", "key", "value"))
            a: Any = q @ k.transpose(0, 2, 1) / np.float32(math.sqrt(size))
            a = np.exp(a - a.max(-1, keepdims=True))
            a /= a.sum(-1, keepdims=True)
            mixed = (a @ v).transpose(1, 0, 2).reshape(n, -1)
            x = self._ln(
                f"{p}.attention.output.LayerNorm", x + self._dense(f"{p}.attention.output.dense", mixed)
            )
            h = _gelu(self._dense(f"{p}.intermediate.dense", x))
            x = self._ln(f"{p}.output.LayerNorm", x + self._dense(f"{p}.output.dense", h))
        out = self._dense("qa_outputs", x)
        return out[:, 0], out[:, 1]


# ---------------------------------------------------------------- all three


class LocalModels:
    MAX_ANSWER_TOKENS = 60

    def __init__(self, folder: Path, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        self._folder = folder
        self._tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._sessions = {
            k: ort.InferenceSession(str(folder / f"{k}.onnx"), opts, providers=["CPUExecutionProvider"])
            for k in ("embed", "rerank")
        }
        self._reader: BertReader | None = None

    def _run(self, name: str, batch: list[Any]) -> Any:
        s = self._sessions[name]
        feed = {
            "input_ids": np.array([e.ids for e in batch], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in batch], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in batch], dtype=np.int64),
        }
        return s.run(None, {i.name: feed[i.name] for i in s.get_inputs()})[0]

    def _batched(self, name: str, inputs: list[Any], size: int = 16) -> list[Any]:
        """Texts of similar length together: padding costs as much time as text."""
        self._tok.enable_truncation(
            MAX_TOKENS, strategy="only_second" if name == "rerank" else "longest_first"
        )
        order = sorted(range(len(inputs)), key=lambda i: len(str(inputs[i])))
        out: list[Any] = [None] * len(inputs)
        for a in range(0, len(order), size):
            idx = order[a : a + size]
            self._tok.enable_padding()
            for i, row in zip(
                idx, self._run(name, self._tok.encode_batch([inputs[i] for i in idx])), strict=True
            ):
                out[i] = row
        return out

    def embed(self, texts: Sequence[str], query: bool = False) -> Floats:
        if not texts:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        rows = self._batched("embed", [(_QUERY_PREFIX if query else "") + t for t in texts])
        v = np.stack([r[0] for r in rows]).astype(np.float32)  # the [CLS] token stands for the text
        out: Floats = v / np.linalg.norm(v, axis=1, keepdims=True)
        return out

    def rerank(self, question: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        return [float(r[0]) for r in self._batched("rerank", [(question, p) for p in passages])]

    def read(self, question: str, passages: Sequence[str]) -> list[Span]:
        if self._reader is None:
            self._reader = BertReader(load_safetensors(self._folder / "reader.safetensors"))
        self._tok.no_padding()
        self._tok.enable_truncation(MAX_TOKENS, strategy="only_second")
        out = []
        for p in passages:
            e = self._tok.encode(question, p)
            start, end = self._reader.logits(e.ids, e.type_ids)
            inside = [i for i, s in enumerate(e.sequence_ids) if s == 1]
            if not inside:
                out.append(Span(0, 0, -math.inf))
                continue
            a, z = inside[0], inside[-1] + 1
            total = start[a:z, None] + end[None, a:z]
            ok = np.triu(np.ones_like(total, dtype=bool)) & ~np.triu(
                np.ones_like(total, dtype=bool), self.MAX_ANSWER_TOKENS
            )
            i, j = divmod(int(np.where(ok, total, -np.inf).argmax()), z - a)
            out.append(Span(e.offsets[a + i][0], e.offsets[a + j][1], float(total[i, j] - start[0] - end[0])))
        return out


@cache
def load_models() -> LocalModels:
    return LocalModels(models_dir(), int(os.environ.get("OMP_NUM_THREADS", "2")))
