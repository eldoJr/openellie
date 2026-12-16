import pytest

from openellie.language import (
    ADDRESS,
    AddressFilter,
    address_note,
    detect,
    say,
    turn_language,
    wants_translation,
)
from openellie.nim import Message

# Sentences written after the word lists were tuned, so they measure real accuracy.
HELD_OUT = {
    "en": [
        "Can you find the invoice from last week?",
        "Please turn the volume down a little",
        "Where did I put the notes about the project?",
        "I would like a summary of my unread mail",
        "What time is my first meeting tomorrow?",
        "Add milk and bread to the shopping list",
        "Is there anything urgent in my inbox?",
        "Tell me a joke about computers",
    ],
    "pt": [
        "Podes encontrar a fatura da semana passada?",
        "Baixa o volume, por favor",
        "Onde guardei as notas sobre o projeto?",
        "Quero um resumo do meu correio por ler",
        "A que horas é a minha primeira reunião amanhã?",
        "Acrescenta leite e pão à lista de compras",
        "Há alguma coisa urgente na minha caixa de entrada?",
        "Conta-me uma piada sobre computadores",
    ],
    "es": [
        "¿Puedes encontrar la factura de la semana pasada?",
        "Baja el volumen un poco, por favor",
        "¿Dónde guardé las notas del proyecto?",
        "Quiero un resumen de mi correo sin leer",
        "¿A qué hora es mi primera reunión mañana?",
        "Añade leche y pan a la lista de la compra",
        "¿Hay algo urgente en mi bandeja de entrada?",
        "Cuéntame un chiste sobre ordenadores",
    ],
    "fr": [
        "Peux-tu trouver la facture de la semaine dernière ?",
        "Baisse un peu le volume, s'il te plaît",
        "Où ai-je mis les notes du projet ?",
        "Je voudrais un résumé de mes courriels non lus",
        "À quelle heure est ma première réunion demain ?",
        "Ajoute du lait et du pain à la liste de courses",
        "Y a-t-il quelque chose d'urgent dans ma boîte de réception ?",
        "Raconte-moi une blague sur les ordinateurs",
    ],
    "it": [
        "Puoi trovare la fattura della settimana scorsa?",
        "Abbassa un po' il volume, per favore",
        "Dove ho messo le note sul progetto?",
        "Vorrei un riassunto della mia posta non letta",
        "A che ora è la mia prima riunione domani?",
        "Aggiungi latte e pane alla lista della spesa",
        "C'è qualcosa di urgente nella mia casella di posta?",
        "Raccontami una barzelletta sui computer",
    ],
}


def test_detection_on_unseen_sentences():
    wrong = [
        (lang, text, detect(text))
        for lang, texts in HELD_OUT.items()
        for text in texts
        if detect(text) != lang
    ]
    total = sum(len(t) for t in HELD_OUT.values())
    # A message the detector cannot place (None) is safe: the chat's earlier messages decide.
    # A confident wrong answer is not, so those are not tolerated at all.
    confident_wrong = [w for w in wrong if w[2] is not None]
    assert confident_wrong == []
    assert total - len(wrong) >= total * 0.85, wrong


@pytest.mark.parametrize("text", ["ok", "👍", "12345", "Safari", "Eldo", "", "no", "Mac"])
def test_short_or_neutral_text_says_nothing(text):
    assert detect(text) is None


def test_a_few_clear_words_are_enough():
    assert detect("Bom dia") == "pt"
    assert detect("gracias") == "es"
    assert detect("merci beaucoup") == "fr"
    assert detect("thanks a lot") == "en"


def test_an_unclear_message_follows_the_earlier_messages():
    history = [
        Message("user", "Como está a bateria do meu Mac?"),
        Message("assistant", "A bateria está em 80%, Senhor."),
    ]
    assert turn_language("ok", history) == "pt"
    assert turn_language("ok", []) is None
    assert turn_language("Is Xcode installed?", history) == "en"  # the message itself wins


def test_the_note_names_the_exact_word_for_each_language():
    for lang, word in ADDRESS.items():
        assert f'"{word}"' in address_note(lang)
    pt = address_note("pt")
    assert "Portuguese" in pt and 'Never use "Sir"' in pt
    assert "exactly once" in address_note("en")
    assert "polite equivalent" in address_note("de") and "German" in address_note("de")
    assert "polite equivalent" in address_note(None)


# ----- the stream filter -----


def stream(lang, pieces, *, skip=False):
    f = AddressFilter(lang, skip=skip)
    out = "".join(f.feed(p) for p in pieces)
    return out + f.flush()


def test_sir_becomes_the_local_form_wherever_it_is_split():
    reply = "Sir, o seu disco tem 22 GB livres. Obrigado, Sir."
    for size in (1, 2, 3, 5, 100):
        pieces = [reply[i : i + size] for i in range(0, len(reply), size)]
        assert stream("pt", pieces) == "Senhor, o seu disco tem 22 GB livres. Obrigado, Senhor."


@pytest.mark.parametrize(
    ("lang", "reply", "expected"),
    [
        ("es", "Hecho, Sir.", "Hecho, Señor."),
        ("fr", "Voilà, Sir !", "Voilà, Monsieur !"),
        ("it", "Fatto, Sir.", "Fatto, Signore."),
        ("pt", "Pronto, Señor.", "Pronto, Senhor."),
        ("en", "Done, Senhor.", "Done, Sir."),
        ("pt", "Pronto, Senhor.", "Pronto, Senhor."),
        ("pt", "Sir", "Senhor"),  # at the very end of the reply
    ],
)
def test_the_wrong_form_of_address_is_corrected(lang, reply, expected):
    assert stream(lang, [reply]) == expected


@pytest.mark.parametrize(
    "reply",
    [
        "Sir Isaac Newton nasceu em 1643.",  # a title in a name, not an address
        'A tradução é "Good morning, Sir".',  # inside quotation marks
        "Use `print('Sir.')` para isso.",  # inside code
        "O romance Sir Gawain foi escrito no século XIV.",
    ],
)
def test_other_uses_of_sir_are_left_alone(reply):
    assert stream("pt", [reply]) == reply


def test_translation_requests_and_unknown_languages_are_not_touched():
    assert wants_translation("Traduz 'good morning, Sir' para inglês")
    assert wants_translation("Translate this into French")
    assert not wants_translation("Quanto é 2+2?")
    assert stream("pt", ["Good morning, Sir."], skip=True) == "Good morning, Sir."
    assert stream(None, ["Good morning, Sir."]) == "Good morning, Sir."
    assert stream("de", ["Guten Morgen, Sir."]) == "Guten Morgen, Sir."  # no fixed German word


# ----- fixed messages -----


def test_fixed_messages_use_his_language_and_fall_back_to_english():
    assert say("noted", "pt", n=3) == "Anotado, Senhor. Guardado como nota 3."
    assert say("reset", "es").startswith("Empezamos de nuevo, Señor.")
    assert say("rate_limited", "fr").startswith("Un instant, Monsieur.")
    assert say("greeting", "it") == "Al suo servizio, Signore."
    assert say("noted", "de", n=1) == "Noted, Sir. Saved as note 1."
    assert say("noted", None, n=1) == say("noted", "en", n=1)
    for key in ("greeting", "reset", "noted", "forgot", "rate_limited", "not_done", "out_of_steps"):
        for lang, word in ADDRESS.items():
            assert word in say(key, lang, n=1), (key, lang)
