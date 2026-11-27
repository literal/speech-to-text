import os
import sys
import wave
from typing import Any

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vocabulary_boost as vb
from vocabulary_boost import BoostingTree


# --- Boosting tree -------------------------------------------------------------------------

class TestBoostingTree:
    def setup_method(self) -> None:
        # Terms: [1, 2] ("J ira") and [1, 3, 4] ("J S ON")
        self.tree = BoostingTree([[1, 2], [1, 3, 4]], score=2.0)

    def test_completed_term_keeps_bonus(self) -> None:
        node, pending, delta1 = self.tree.step(BoostingTree.ROOT, 0.0, 1)
        assert (delta1, pending) == (2.0, 2.0)
        node, pending, delta2 = self.tree.step(node, pending, 2)
        assert (node, pending, delta2) == (BoostingTree.ROOT, 0.0, 2.0)

    def test_abandoned_term_refunds_bonus(self) -> None:
        node, pending, _ = self.tree.step(BoostingTree.ROOT, 0.0, 1)
        node, pending, _ = self.tree.step(node, pending, 3)
        assert pending == 4.0
        node, pending, delta = self.tree.step(node, pending, 9)  # not part of any term
        assert (node, pending, delta) == (BoostingTree.ROOT, 0.0, -4.0)

    def test_abandoned_term_can_start_new_term(self) -> None:
        node, pending, _ = self.tree.step(BoostingTree.ROOT, 0.0, 1)
        node, pending, delta = self.tree.step(node, pending, 1)  # "J" again: refund, then start anew
        assert (pending, delta) == (2.0, 0.0)
        assert node != BoostingTree.ROOT

    def test_unrelated_token_has_no_effect(self) -> None:
        assert self.tree.step(BoostingTree.ROOT, 0.0, 9) == (BoostingTree.ROOT, 0.0, 0.0)

    def test_boosted_tokens(self) -> None:
        assert sorted(self.tree.boosted_tokens(BoostingTree.ROOT)) == [1]
        node, _, _ = self.tree.step(BoostingTree.ROOT, 0.0, 1)
        assert sorted(self.tree.boosted_tokens(node)) == [1, 2, 3]


# --- Tokenization and vocabulary file --------------------------------------------------------

def test_tokenize_terms_longest_match() -> None:
    vocab = {0: "<unk>", 1: " J", 2: "ira", 3: " Ji", 4: "r", 5: "a", 6: "<blk>"}
    assert vb.tokenize_terms(["Jira"], vocab) == [[3, 4, 5]]


def test_tokenize_terms_skips_unknown_characters() -> None:
    vocab = {1: " J", 2: "ira"}
    assert vb.tokenize_terms(["Jira", "Jö"], vocab) == [[1, 2]]


def test_tokenize_terms_adds_tokenizer_variant() -> None:
    class FakeEncoding:
        ids = [1, 2]

    class FakeTokenizer:
        def encode(self, text: str, add_special_tokens: bool) -> FakeEncoding:
            return FakeEncoding()

    vocab = {1: " J", 2: "ira", 3: " Ji", 4: "r", 5: "a"}
    assert vb.tokenize_terms(["Jira"], vocab, FakeTokenizer()) == [[3, 4, 5], [1, 2]]


def test_read_vocabulary_ignores_comments_and_blank_lines(tmp_path: Any) -> None:
    path = tmp_path / "vocabulary.txt"
    path.write_text("# comment\nDocker\n\n  MariaDB  \n   # indented comment\n", encoding="utf-8")
    assert vb.read_vocabulary(str(path)) == (["Docker", "MariaDB"], {})


def test_read_vocabulary_with_aliases(tmp_path: Any) -> None:
    path = tmp_path / "vocabulary.txt"
    path.write_text("XUL = zool, zul\nPhpStorm = php storm\nJira =\n= orphan\n", encoding="utf-8")
    terms, aliases = vb.read_vocabulary(str(path))
    assert terms == ["XUL", "PhpStorm", "Jira"]
    assert aliases == {"zool": "XUL", "zul": "XUL", "php storm": "PhpStorm"}


# --- Aliases ---------------------------------------------------------------------------------

class TestAliasReplacer:
    def setup_method(self) -> None:
        self.replace = vb.AliasReplacer({"zool": "XUL", "zul": "XUL", "php storm": "PhpStorm",
                                         "git hub actions": "GitHubActions", "git": "Git"})

    def test_replaces_whole_words_case_insensitively(self) -> None:
        assert self.replace("Port the Zool dialog, not zul.") == "Port the XUL dialog, not XUL."

    def test_keeps_longer_words(self) -> None:
        assert self.replace("zoology and zools") == "zoology and zools"

    def test_multi_word_alias_tolerates_hyphens_and_spacing(self) -> None:
        assert self.replace("Open PHP-Storm or php  storm") == "Open PhpStorm or PhpStorm"

    def test_longest_alias_wins(self) -> None:
        assert self.replace("Git Hub Actions uses git") == "GitHubActions uses Git"

    def test_no_aliases(self) -> None:
        assert vb.AliasReplacer({})("zool") == "zool"


# --- Beam search on a scripted fake model ----------------------------------------------------

BLANK = 4
VOCAB_SIZE = 5  # " Gira", " J", "ira", " ticket", blank


class _FakeRnnt:
    def _decode(self, prev_tokens: list[int], prev_state: Any, encoder_out: Any) -> tuple[Any, int, Any]:
        # The "encoder output" of each frame directly holds the joint output (token + duration logits)
        return encoder_out, -1, prev_state


class NemoConformerTdt(_FakeRnnt):  # same name as the real class, checked by install()
    _blank_idx = BLANK
    _vocab_size = VOCAB_SIZE
    _max_tokens_per_step = 10

    def _create_state(self) -> None:
        return None


def _frame(**token_logprobs: float) -> np.ndarray:
    names = {"gira": 0, "j": 1, "ira": 2, "ticket": 3, "blank": BLANK}
    out = np.full(VOCAB_SIZE + 2, -20.0, dtype=np.float32)
    for name, lp in token_logprobs.items():
        out[names[name]] = lp
    out[VOCAB_SIZE + 1] = 0.0  # always predict duration 1: one token or blank per frame
    return out


# Acoustically, "Gira <blank> ticket" (-0.6) beats "J ira ticket" (-3.6)
FRAMES = np.stack([_frame(gira=-0.2, j=-2.0), _frame(blank=-0.3, ira=-1.5), _frame(ticket=-0.1)])


def _decode(terms: list[list[int]], score: float) -> list[int]:
    return vb.beam_decode(NemoConformerTdt(), BoostingTree(terms, score), FRAMES, len(FRAMES))


def test_beam_without_vocabulary_follows_acoustics() -> None:
    assert _decode([], 0.0) == [0, 3]


def test_weak_boost_does_not_override_acoustics() -> None:
    assert _decode([[1, 2]], 1.0) == [0, 3]  # bonus 2.0 < acoustic gap 3.0


def test_strong_boost_selects_vocabulary_term() -> None:
    assert _decode([[1, 2]], 2.0) == [1, 2, 3]  # bonus 4.0 > acoustic gap 3.0


def test_incomplete_term_gets_no_bonus() -> None:
    # Term "J ira ira" is never completed, so its partial bonus is refunded
    assert _decode([[1, 2, 2]], 2.0) == [0, 3]


def test_empty_audio_decodes_to_nothing() -> None:
    assert vb.beam_decode(NemoConformerTdt(), BoostingTree([], 1.0), FRAMES[:0], 0) == []


def test_install_rejects_other_models() -> None:
    class Adapter:
        asr = object()

    with pytest.raises(TypeError):
        vb.install(Adapter(), [], 1.0)


# --- Real model ------------------------------------------------------------------------------

def _hello_audio() -> np.ndarray:
    path = os.path.join(os.path.dirname(__file__), "213282__aderumoro__hello-female-friendly-professional-16kHz.wav")
    with wave.open(path, "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


@pytest.fixture(scope="module")
def server() -> Any:
    """The transcription server module with the real model loaded once (restored afterwards)."""
    import transcription_server

    previous = (transcription_server.model, transcription_server.model_name,
                transcription_server.vocabulary_size, transcription_server.replace_aliases)
    transcription_server.load_model()
    yield transcription_server
    (transcription_server.model, transcription_server.model_name,
     transcription_server.vocabulary_size, transcription_server.replace_aliases) = previous


def test_real_model_with_vocabulary_still_transcribes(server: Any) -> None:
    server.enable_vocabulary(["Docker", "MariaDB", "Jira", "XUL", "XBL"])
    assert "hello" in server.transcribe_audio(_hello_audio()).lower()
    assert server.app.test_client().get("/info").get_json()["vocabulary_terms"] == 5


def test_real_model_applies_aliases(server: Any) -> None:
    server.enable_vocabulary(["Howdy"], {"hello": "Howdy"})
    assert server.transcribe_audio(_hello_audio()).startswith("Howdy")
