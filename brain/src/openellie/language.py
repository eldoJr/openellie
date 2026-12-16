"""Which language Eldo is writing in, and how Ellie addresses him in it.

Ellie always addresses Eldo, her creator, as "Sir", in his own language: "Senhor" in
Portuguese, "Señor" in Spanish, "Monsieur" in French, "Signore" in Italian. The model alone
is not reliable at this (it slips into "Sir" in other languages), so the brain does it:

- `detect` reads his latest message, with no network call and no extra dependency.
- `address_note` tells the model, each turn, the exact word to use.
- `AddressFilter` corrects a wrong form in the reply as it streams, as a safety net.
- `say` gives the short fixed messages (acknowledgements, limits) in his language.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

NAMES = {
    "en": "English",
    "pt": "Portuguese",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "de": "German",
}
# German is detected (so Ellie replies in German) but has no single everyday word for
# "Sir", so the model is asked for the polite equivalent.
ADDRESS = {"en": "Sir", "pt": "Senhor", "es": "Señor", "fr": "Monsieur", "it": "Signore"}


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_STOPWORDS = {
    "en": _words(
        "the and is are was were what how you your my me can could please do does did with for "
        "this that it of to in on i i'm i've i'll don't doesn't can't won't isn't hello hi hey "
        "thanks thank have has will would when where why who there from about today tomorrow "
        "yesterday need want show tell give find open send what's how's am not no yes an good "
        "morning evening afternoon night much many which any some just also then than into "
        "us we they them he she his her their its our been being before after again "
        "save file called short list checklist web search email calendar remind latest news "
        "mother mum call push straight"
    ),
    "pt": _words(
        "você voce não nao o os as uma um é está esta estou estão estao muito obrigado obrigada "
        "bom boa dia tarde noite olá ola por favor para com isso isto quanto quanta quando onde "
        "como qual quais meu minha meus minhas hoje amanhã amanha ontem preciso quero pode podes "
        "tens tenho fazer mais também tambem já ja então entao sim bem aqui mim nós "
        "do da dos das no na nos nas ao aos pelo pela em uns umas se mas ou foi são sao ser "
        "ter vai vou eu tu ele ela eles elas seu sua nosso bateria espaço espaco disco "
        "diz diga mostra mostre abre abra envia envie que de e lembra mãe ficheiros pasta agenda almoço ligar ajuda ficheiro envia-me"
    ),
    "es": _words(
        "el la los las un una unos unas es está estoy están muy gracias buenos buenas días dias "
        "tardes noches hola por favor para con esto eso cuánto cuanto cuánta cuanta cuándo "
        "cuando dónde donde cómo como cuál cual mi mis tu tus hoy mañana ayer necesito quiero "
        "puedes puede tengo tienes hacer más mas también ya entonces sí bien aquí aqui "
        "qué que del al pero y fue son ser tener voy yo él ella ellos ellas su sus nuestro "
        "batería bateria espacio disco dime muestra muéstrame abre envía envia de en no se recuérdame llamar madre correo archivos carpeta descargas calendario comida hora"
    ),
    "fr": _words(
        "le la les un une des est êtes suis très tres merci bonjour bonsoir salut pour avec "
        "ceci cela ça ca combien quand où ou comment quel quelle quels mon ma mes aujourd'hui "
        "demain hier besoin veux peux peut ai as faire plus aussi déjà alors oui non bien ici "
        "qu'est c'est j'ai je tu il elle nous vous ils elles du au aux mais et dans sur pas ne "
        "de l' d' qu' j' c' n' s' batterie espace disque dis montre ouvre envoie est-ce "
        "quelle heure rappelle mère fichiers dossier téléchargements déjeuner"
    ),
    "it": _words(
        "il lo la i gli le un una è sono molto grazie buongiorno buonasera ciao per con questo "
        "quello quanto quanta quando dove come quale mio mia miei oggi domani ieri bisogno "
        "voglio puoi può ho hai fare più anche già allora sì si no bene qui che del della al "
        "ma e o nel nella non di da in io tu lui lei noi voi loro batteria spazio disco dimmi "
        "mostrami apri invia l' dell' un' c'è"
    ),
    "de": _words(
        "der die das den dem ein eine einen ist bin sind sehr danke guten morgen tag abend "
        "hallo für mit dies wie viel wann wo welche mein meine heute gestern brauche möchte "
        "kannst kann habe hast machen mehr auch schon dann ja nein gut hier und oder aber "
        "nicht ich du sie wir ihr es zu von im am auf akku speicher festplatte zeig öffne "
        "sende was wer warum"
    ),
}
# Words that exist in one language only count double.
_UNIQUE: dict[str, set[str]] = {}
for _lang, _set in _STOPWORDS.items():
    _UNIQUE[_lang] = {w for w in _set if sum(w in s for s in _STOPWORDS.values()) == 1}

_HINTS = (
    ("pt", re.compile(r"[ãõ]"), 3),
    ("es", re.compile(r"[ñ¿¡]"), 3),
    ("de", re.compile(r"[ßäöü]"), 3),
    ("fr", re.compile(r"[êèùœ]|\bç[aà]\b"), 2),
    ("it", re.compile(r"[ìò]"), 2),
    ("pt", re.compile(r"ç"), 1),
    ("fr", re.compile(r"ç"), 1),
)
_TOKEN = re.compile(r"[a-zà-ÿœß]+(?:'[a-zà-ÿœß]+)*'?")


def _tokens(text: str) -> list[str]:
    lowered = text.lower().replace("\u2019", "'")
    out: list[str] = []
    for token in _TOKEN.findall(lowered):
        out.append(token)
        if "'" in token:  # l'heure, qu'est, dell'ora: also the parts
            head, _, rest = token.partition("'")
            out.append(head + "'")
            if rest:
                out.append(rest)
    return out


def detect(text: str) -> str | None:
    """The language of a message, or None when it is too short or too mixed to say."""
    if not text or len(text) > 4000:
        text = text[:4000]
    scores = dict.fromkeys(_STOPWORDS, 0)
    for token in _tokens(text):
        for lang, words in _STOPWORDS.items():
            if token in words:
                scores[lang] += 2 if token in _UNIQUE[lang] else 1
    for lang, pattern, weight in _HINTS:
        scores[lang] += weight * len(pattern.findall(text.lower()))
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, top), (_, second) = ranked[0], ranked[1]
    if top < 2 or top - second < 1:
        return None
    return best


def detect_recent(texts: Iterable[str], default: str = "en") -> str:
    """Language from the newest text that says (newest first), else the default."""
    for text in texts:
        found = detect(text)
        if found:
            return found
    return default


def turn_language(text: str, history: Iterable[object]) -> str | None:
    """The language for this turn: the message itself, else the newest earlier message of
    his that says (`history` holds objects with `role` and `content`), else None."""
    found = detect(text)
    if found:
        return found
    earlier = [
        m.content
        for m in reversed(list(history))
        if getattr(m, "role", "") == "user" and isinstance(getattr(m, "content", None), str)
    ]
    for candidate in earlier:
        found = detect(candidate)
        if found:
            return found
    return None


# ----- the form of address -----


def address_note(lang: str | None) -> str:
    """The per-turn instruction for the model, last in the system prompt."""
    word = ADDRESS.get(lang or "")
    if lang in ADDRESS and lang != "en":
        return (
            f"Language and address for this reply: Eldo wrote in {NAMES[lang]}. Reply in "
            f'{NAMES[lang]}. Address him as "{word}" exactly once, at the start or the end '
            'of the reply, and use no other form of address. Never use "Sir" in a '
            f"{NAMES[lang]} reply."
        )
    if lang == "en" or lang is None:
        return (
            "Language and address for this reply: reply in the language of Eldo's latest "
            'message. If it is English, address him as "Sir" exactly once, at the start or '
            "the end of the reply. If it is another language, use that language's polite "
            'equivalent of "Sir" instead (never the English word).'
            if lang is None
            else "Language and address for this reply: Eldo wrote in English. Address him as "
            '"Sir" exactly once, at the start or the end of the reply.'
        )
    return (
        f"Language and address for this reply: Eldo wrote in {NAMES.get(lang, lang)}. Reply in "
        "that language and address him exactly once, at the start or the end, with that "
        'language\'s polite equivalent of "Sir" (never the English word).'
    )


_FORM = re.compile(r"\b(Senhor|Señor|Senor|Monsieur|Signore|Sir)\b")
_LETTERS_AT_END = re.compile(r"[A-Za-zÀ-ÿ]*$")
_FORM_THEN_SPACE_AT_END = re.compile(
    r"\b(?:Senhor|Señor|Senor|Monsieur|Signore|Sir)[ \u00a0\u202f]$"
)
_AFTER_ADDRESS = ",.!?;:)\n"
_SPACES = " \u00a0\u202f"
_FRENCH_PUNCTUATION = "!?;:"  # French sets these off with a space: "Monsieur !"
_OPEN_QUOTES = '"“«'
_TRANSLATION = re.compile(
    r"\b(translat\w*|traduz\w*|traduç\w*|traduc\w*|traduire|traduis\w*|traduci\w*|übersetz\w*)\b",
    re.IGNORECASE,
)


def wants_translation(text: str) -> bool:
    """A translation request may legitimately contain another language's form of address."""
    return bool(_TRANSLATION.search(text))


class AddressFilter:
    """Corrects the form of address in a streamed reply: "Sir," in a Portuguese reply
    becomes "Senhor,". It touches a form of address only when it stands where an address
    does (before a comma, full stop or similar), never inside code or quotation marks, and
    never when the request was a translation."""

    def __init__(self, lang: str | None, *, skip: bool = False):
        self._target = ADDRESS.get(lang or "")
        self._off = skip or self._target is None
        self._held = ""
        self._in_code = False
        self._in_quote = False

    def feed(self, text: str) -> str:
        if self._off:
            return text
        data = self._held + text
        # Hold back a trailing partial word, or a form of address plus one space (French
        # writes "Monsieur !"), until the next character shows what follows it.
        tail = _FORM_THEN_SPACE_AT_END.search(data) or _LETTERS_AT_END.search(data)
        keep = tail.group(0) if tail else ""
        self._held = keep
        return self._fix(data[: len(data) - len(keep)], at_end=False)

    def flush(self) -> str:
        held, self._held = self._held, ""
        return held if self._off else self._fix(held, at_end=True)

    def _scan(self, segment: str) -> None:
        for ch in segment:
            if ch == "`":
                self._in_code = not self._in_code
            elif ch == "\n":
                self._in_quote = False
            elif ch in _OPEN_QUOTES:
                self._in_quote = not self._in_quote if ch == '"' else True
            elif ch in "”»":
                self._in_quote = False

    def _fix(self, body: str, *, at_end: bool) -> str:
        out: list[str] = []
        last = 0
        for match in _FORM.finditer(body):
            self._scan(body[last : match.start()])
            out.append(body[last : match.start()])
            end = match.end()
            after = body[end] if end < len(body) else ("\n" if at_end else "")
            if after and after in _SPACES:
                nxt = body[end + 1] if end + 1 < len(body) else ""
                after = nxt if nxt and nxt in _FRENCH_PUNCTUATION else ""
            word = match.group(1)
            if (
                word != self._target
                and after
                and after in _AFTER_ADDRESS
                and not self._in_code
                and not self._in_quote
            ):
                word = self._target or word
            out.append(word)
            self._scan(match.group(1))
            last = end
        self._scan(body[last:])
        out.append(body[last:])
        return "".join(out)


# ----- short fixed messages, in his language -----

_PHRASES: dict[str, dict[str, str]] = {
    "greeting": {
        "en": "At your service, Sir.",
        "pt": "Ao seu dispor, Senhor.",
        "es": "A su servicio, Señor.",
        "fr": "À votre service, Monsieur.",
        "it": "Al suo servizio, Signore.",
    },
    "reset": {
        "en": "A fresh start, Sir. The conversation is cleared; your notes are kept.",
        "pt": "Recomeçamos, Senhor. A conversa foi limpa; as suas notas ficam guardadas.",
        "es": "Empezamos de nuevo, Señor. La conversación se ha borrado; sus notas se conservan.",
        "fr": "Nous repartons de zéro, Monsieur. La conversation est effacée ; vos notes sont conservées.",
        "it": "Si riparte da zero, Signore. La conversazione è stata cancellata; le sue note restano.",
    },
    "noted": {
        "en": "Noted, Sir. Saved as note {n}.",
        "pt": "Anotado, Senhor. Guardado como nota {n}.",
        "es": "Anotado, Señor. Guardado como nota {n}.",
        "fr": "Noté, Monsieur. Enregistré comme note {n}.",
        "it": "Annotato, Signore. Salvato come nota {n}.",
    },
    "forgot": {
        "en": "Done, Sir. Note {n} is forgotten.",
        "pt": "Feito, Senhor. A nota {n} foi esquecida.",
        "es": "Hecho, Señor. La nota {n} ha sido olvidada.",
        "fr": "C'est fait, Monsieur. La note {n} est oubliée.",
        "it": "Fatto, Signore. La nota {n} è stata dimenticata.",
    },
    "rate_limited": {
        "en": "One moment, Sir. That is more requests than I can take this minute.",
        "pt": "Um momento, Senhor. Recebi mais pedidos do que consigo tratar neste minuto.",
        "es": "Un momento, Señor. Son más peticiones de las que puedo atender este minuto.",
        "fr": "Un instant, Monsieur. Cela fait plus de demandes que je ne peux en traiter cette minute.",
        "it": "Un momento, Signore. Sono più richieste di quante ne possa gestire in questo minuto.",
    },
    "not_done": {
        "en": "I could not do that properly, Sir: I did not use the tool it needs. Please ask me again.",
        "pt": "Não consegui fazer isso corretamente, Senhor: não usei a ferramenta necessária. Peça-me novamente, por favor.",
        "es": "No pude hacerlo correctamente, Señor: no usé la herramienta necesaria. Pídamelo de nuevo, por favor.",
        "fr": "Je n'ai pas pu le faire correctement, Monsieur : je n'ai pas utilisé l'outil nécessaire. Veuillez me le redemander.",
        "it": "Non è stato possibile farlo correttamente, Signore: non ho usato lo strumento necessario. Me lo chieda di nuovo, per favore.",
    },
    "out_of_steps": {
        "en": "I could not finish that, Sir: none of my tools could do it in the steps I have. Tell me how you would like to proceed.",
        "pt": "Não consegui concluir isso, Senhor: nenhuma das minhas ferramentas o conseguiu fazer nos passos que tenho. Diga-me como prefere avançar.",
        "es": "No pude terminar eso, Señor: ninguna de mis herramientas pudo hacerlo en los pasos que tengo. Dígame cómo prefiere continuar.",
        "fr": "Je n'ai pas pu terminer cela, Monsieur : aucun de mes outils n'y est parvenu dans les étapes dont je dispose. Dites-moi comment vous souhaitez procéder.",
        "it": "Non è stato possibile completarlo, Signore: nessuno dei miei strumenti ci è riuscito nei passaggi a mia disposizione. Mi dica come preferisce procedere.",
    },
}


def say(key: str, lang: str | None = "en", **values: object) -> str:
    """A fixed message in the language, English when there is no translation."""
    table = _PHRASES[key]
    return table.get(lang or "en", table["en"]).format(**values)
