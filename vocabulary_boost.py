"""Vocabulary boosting (contextual biasing) for NeMo TDT models loaded via onnx-asr.

Makes the decoder prefer the spelling of known terms (e.g. "XUL", "MariaDB") without
retraining: the terms are split into the model's word pieces and stored in a prefix tree.
Decoding then uses a beam search in which every token that extends a term earns a bonus.
If a hypothesis abandons a partially matched term, that bonus is taken back, so only
completed terms profit (shallow fusion with a boosting tree, as in NVIDIA NeMo).

A beam search is required: with greedy decoding, the first token of a term is decided
before the bonus of the remaining tokens can make the term win.

This hooks into onnx-asr internals (the transducer decoding loop), so onnx-asr is pinned
in requirements.txt and the hook is covered by tests.
"""

import logging
import re
import types
from collections.abc import Iterable, Iterator
from typing import Any

import numpy as np
import numpy.typing as npt

logger = logging.getLogger(__name__)


def read_vocabulary(path: str) -> tuple[list[str], dict[str, str]]:
    """Read the vocabulary file: one term per line, optionally with aliases.

    Blank lines and lines starting with # are ignored. A line `XUL = zool, zul` defines the term
    `XUL` plus aliases: spellings the model produces for it (e.g. because the term is pronounced
    differently than written). Returns the terms and a mapping alias -> term.
    """
    terms: list[str] = []
    aliases: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            term, _, alias_list = (part.strip() for part in line.partition("="))
            if not term:
                logger.warning(f"Ignoring vocabulary line without a term: {line!r}")
                continue
            terms.append(term)
            for alias in alias_list.split(","):
                if alias.strip():
                    aliases[alias.strip()] = term
    return terms, aliases


class AliasReplacer:
    """Replaces aliases (whole words, case-insensitive) with their vocabulary term."""

    def __init__(self, aliases: dict[str, str]) -> None:
        self._terms = {self._key(alias): term for alias, term in aliases.items()}
        # Longest aliases first, so "rocket ship it" wins over "rocket"
        patterns = [r"[\s-]+".join(re.escape(word) for word in re.split(r"[\s-]+", alias.strip()))
                    for alias in sorted(aliases, key=len, reverse=True)]
        self._regex = re.compile(rf"(?<![\w-])(?:{'|'.join(patterns)})(?![\w-])", re.IGNORECASE) if patterns else None

    @staticmethod
    def _key(text: str) -> str:
        return " ".join(re.split(r"[\s-]+", text.strip().lower()))

    def __call__(self, text: str) -> str:
        if self._regex is None:
            return text

        def replace(match: re.Match[str]) -> str:
            term = self._terms[self._key(match.group(0))]
            logger.info(f"Alias replaced: {match.group(0)!r} -> {term!r}")
            return term

        return self._regex.sub(replace, text)


def _longest_match(text: str, pieces: dict[str, int], longest: int) -> list[int] | None:
    ids, i = [], 0
    while i < len(text):
        for size in range(min(longest, len(text) - i), 0, -1):
            if text[i:i + size] in pieces:
                ids.append(pieces[text[i:i + size]])
                i += size
                break
        else:
            return None
    return ids


def tokenize_terms(terms: list[str], vocab: dict[int, str], tokenizer: Any = None) -> list[list[int]]:
    """Split each term into the model's word pieces.

    A term can be written with different word pieces, and the model may emit any of them, so
    each term gets up to two spellings: greedy longest match against the model vocabulary, and
    (if given) the segmentation of the model's own Hugging Face tokenizer.

    `vocab` maps token ids to pieces as onnx-asr exposes them (word-start marker shown as a space).
    """
    pieces = {piece: token_id for token_id, piece in vocab.items() if piece and not piece.startswith("<")}
    longest = max(len(piece) for piece in pieces)
    sequences: list[list[int]] = []
    for term in terms:
        variants = [_longest_match(" " + term, pieces, longest)]
        if tokenizer is not None:
            variants.append(tokenizer.encode(term, add_special_tokens=False).ids)
        found = False
        for ids in variants:
            if ids and all(i in vocab for i in ids):
                found = True
                if ids not in sequences:
                    sequences.append(ids)
        if not found:
            logger.warning(f"Skipping vocabulary term that cannot be tokenized: {term!r}")
    return sequences


def load_tokenizer(repo: str, vocab: dict[int, str]) -> Any:
    """Load the model's Hugging Face tokenizer, or None if unavailable or not matching the model."""
    try:
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(hf_hub_download(repo, "tokenizer.json"))
    except Exception as e:
        logger.warning(f"Could not load tokenizer from {repo}, using longest match only: {e}")
        return None
    mismatches = sum(1 for piece, i in tokenizer.get_vocab().items()
                     if not piece.startswith("<") and vocab.get(i) != piece.replace("\u2581", " "))
    if mismatches:
        logger.warning(f"Tokenizer {repo} does not match the model vocabulary ({mismatches} differences), "
                       "using longest match only")
        return None
    return tokenizer


class BoostingTree:
    """Prefix tree over the token-id sequences of the vocabulary terms."""

    ROOT = 0

    def __init__(self, sequences: Iterable[list[int]], score: float) -> None:
        self.score = score
        self.children: list[dict[int, int]] = [{}]
        self.terminal: list[bool] = [False]
        for seq in sequences:
            node = self.ROOT
            for token in seq:
                if token not in self.children[node]:
                    self.children.append({})
                    self.terminal.append(False)
                    self.children[node][token] = len(self.children) - 1
                node = self.children[node][token]
            self.terminal[node] = True

    def boosted_tokens(self, node: int) -> list[int]:
        """Tokens that would earn a bonus in this state (continue the term or start a new one)."""
        return list(self.children[node].keys() | self.children[self.ROOT].keys())

    def step(self, node: int, pending: float, token: int) -> tuple[int, float, float]:
        """Emit `token` in state (node, pending bonus). Returns (new node, new pending, score delta)."""
        child = self.children[node].get(token)
        delta = 0.0
        if child is None and node != self.ROOT:
            delta = -pending  # partial term abandoned: take its bonus back
            pending = 0.0
            child = self.children[self.ROOT].get(token)
        if child is None:
            return self.ROOT, 0.0, delta
        delta += self.score
        if self.terminal[child]:
            pending = 0.0  # completed term: keep the bonus
        else:
            pending += self.score
        return (child if self.children[child] else self.ROOT), pending, delta


class _Hyp:
    __slots__ = ("score", "tokens", "state", "t", "emitted", "node", "pending")

    def __init__(self, score: float, tokens: tuple[int, ...], state: Any, t: int, emitted: int,
                 node: int, pending: float) -> None:
        self.score = score      # log-prob of the path plus vocabulary bonuses
        self.tokens = tokens
        self.state = state      # decoder state after the last emitted token
        self.t = t              # next encoder frame to read
        self.emitted = emitted  # tokens already emitted on frame t (TDT duration 0)
        self.node = node        # position in the boosting tree
        self.pending = pending  # bonus of the current partial term (refunded if not completed)


def _log_softmax(x: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    return x - np.logaddexp.reduce(x)


def beam_decode(asr: Any, tree: BoostingTree, encodings: npt.NDArray[np.float32], encodings_len: int,
                beam_size: int = 4) -> list[int]:
    """TDT beam search with vocabulary boosting. Returns the best token sequence."""
    if encodings_len <= 0:
        return []
    blank = asr._blank_idx
    vocab_size = asr._vocab_size
    max_per_step = asr._max_tokens_per_step
    # NemoConformerTdt._decode drops the duration logits; the RNN-T parent returns the full joint output.
    decode_full = super(type(asr), asr)._decode

    beam = [_Hyp(0.0, (), asr._create_state(), 0, 0, BoostingTree.ROOT, 0.0)]
    finished: list[_Hyp] = []
    while beam:
        t_min = min(h.t for h in beam)
        candidates: dict[tuple[tuple[int, ...], int, int], _Hyp] = {}

        def add(h: _Hyp) -> None:
            if h.t >= encodings_len:
                finished.append(h)
                return
            key = (h.tokens, h.t, h.emitted)
            if key not in candidates or candidates[key].score < h.score:
                candidates[key] = h

        for h in beam:
            if h.t != t_min:  # hypotheses that jumped ahead wait until the others catch up
                add(h)
                continue
            output, _, new_state = decode_full(list(h.tokens), h.state, encodings[h.t])
            token_lp = _log_softmax(output[:vocab_size])
            duration_lp = _log_softmax(output[vocab_size:])

            boosted = token_lp.copy()
            boosted[tree.boosted_tokens(h.node)] += tree.score
            top_tokens: set[int] = {int(i) for i in np.argpartition(boosted, -beam_size)[-beam_size:]} | {blank}
            top_durations: list[int] = [int(i) for i in np.argsort(duration_lp)[-2:]]

            for token in top_tokens:
                for duration in top_durations:
                    lp = float(token_lp[token] + duration_lp[duration])
                    if token == blank:
                        duration = max(duration, 1)  # blank always moves forward
                        add(_Hyp(h.score + lp, h.tokens, h.state, h.t + duration, 0, h.node, h.pending))
                        continue
                    emitted = h.emitted + 1 if duration == 0 else 0
                    if emitted >= max_per_step:
                        continue
                    node, pending, delta = tree.step(h.node, h.pending, token)
                    add(_Hyp(h.score + lp + delta, h.tokens + (token,), new_state, h.t + duration, emitted,
                             node, pending))

        beam = sorted(candidates.values(), key=lambda h: h.score, reverse=True)[:beam_size]

    best = max(finished, key=lambda h: h.score - h.pending)
    return list(best.tokens)


def install(asr_adapter: Any, sequences: list[list[int]], score: float, beam_size: int = 4) -> None:
    """Replace the greedy decoding of an onnx-asr NeMo TDT model with boosted beam search."""
    asr = asr_adapter.asr
    if type(asr).__name__ != "NemoConformerTdt":
        raise TypeError(f"Vocabulary boosting supports NeMo TDT models only, got {type(asr).__name__}")
    tree = BoostingTree(sequences, score)

    def _decoding(
        self: Any, encoder_out: npt.NDArray[np.float32], encoder_out_lens: npt.NDArray[np.int64], /,
        **kwargs: object | None
    ) -> Iterator[tuple[Iterable[int], Iterable[int], Iterable[float] | None]]:
        for i in range(encoder_out.shape[0]):
            tokens = beam_decode(self, tree, encoder_out[i], int(encoder_out_lens[i]), beam_size)
            yield tokens, [0] * len(tokens), None  # timestamps are not tracked

    asr._decoding = types.MethodType(_decoding, asr)
    logger.info(f"Vocabulary boosting enabled with {len(sequences)} term spellings (score {score}, beam {beam_size})")
