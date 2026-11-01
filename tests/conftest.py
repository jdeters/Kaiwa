import pytest


@pytest.fixture
def mock_anki(monkeypatch):
    """Install a read-only AnkiConnect stand-in: install(decks, leeches, reviews),
    decks = {deck name: [cardsInfo dicts]}; install(unreachable=True) for no Anki."""
    from server.learner import anki

    def install(decks=None, leeches=(), reviews=None, unreachable=False):
        def deck_cards(deck, url=None):
            if unreachable:
                raise anki.AnkiError("can't reach AnkiConnect (test)")
            return decks[deck]
        monkeypatch.setattr(anki, "deck_cards", deck_cards)
        monkeypatch.setattr(anki, "leech_cards", lambda deck, url=None: set(leeches))
        monkeypatch.setattr(anki, "last_reviews", lambda ids, url=None: dict(reviews or {}))
    return install
