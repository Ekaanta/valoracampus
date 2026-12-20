"""The quick check before the AI is asked (well under a millisecond: rules, no model).

It decides two things for the app's voice:
- "direct": greetings, small talk, "what's your name", thanks ... are answered at once, without tools
  (a smaller, faster request) and without any "one moment" phrase;
- otherwise the kind of task (weather, prices, news, search, a file ...), so that the short phrase Simon says
  when the answer takes longer than a second fits the task ("Ich schaue kurz nach dem Wetter.").

When unsure it never says "direct": then the AI keeps all its tools, and the phrase is a general one.
"""
from __future__ import annotations

import re

# (kind, pattern) in order: the first that matches names the task
KINDS = [
    # a lasting instruction about how Simon should behave: written into his prompts with set_prompt
    ("prompt", r"\b(ab (jetzt|sofort|heute|morgen|nun)|von (jetzt|nun) an|ab sofort|in (diesem|dem) chat|in dieser (sitzung|unterhaltung)|"
               r"from now on|starting (now|today)|in this (chat|session|conversation)|"
               r"persönlichkeit|personality|dein verhalten|your behaviou?r|session setup|nenn mich|call me)\b"),
    ("file", r"\b(erstell|create|mach|schreib|generier|export)\w*\b.*\b(datei|pdf|word|docx|tabelle|csv|excel|file|spreadsheet|dokument|document)"),
    ("photos", r"\b(zeig\w* (mir )?(ein |einige |ein paar )?(bild|bilder|foto|fotos)|show (me )?(a |some )?(picture|pictures|photo|photos|images?) of|bilder von|fotos von|pictures of|photos of)"),
    ("image", r"\b(zeichne|male|malen|draw|paint|bild (von|eines|einer|mit)|picture of|image of|erstell\w* (ein|mir ein) bild|create an? (image|picture))"),
    ("videos", r"\b(spiel\w*|abspielen|play|anschauen|ansehen|watch|zeig\w*|show|such\w*|find\w*)\b.*\b(videos?|clips?|musikvideo|music video|trailer|song|lied)\b|\byoutube\b"),
    ("web", r"\b(öffne|oeffne|open|zeig\w* (mir )?die (seite|webseite|website))\b.*\b(seite|webseite|website|www\.|\.(de|com|org|net))|\b(öffne|open)\s+\S+\.(de|com|org|net|io)\b"),
    ("video", r"\b(video|clip|reel|film)\b"),
    ("weather", r"\b(wetter|regen|regnet|temperatur|grad|sonnig|schnee|schneit|gewitter|wind|weather|rain|temperature|forecast|snow|sunny)\b"),
    ("price", r"\b(bitcoin|btc|ethereum|eth|krypto\w*|crypto\w*|aktie\w*|börse|kurs|kurse|stock\w*|dax|nasdaq|dow|wechselkurs|exchange rate|umrechn\w*|convert)\b"),
    ("news", r"\b(nachrichten|news|schlagzeilen|headlines|neuigkeiten|neues)\b"),
    ("route", r"\b(route|wegbeschreibung|wie komme ich|fahrzeit|directions|how do i get|navigat\w*)\b"),
    ("calendar", r"\b(erinner\w*|termin\w*|kalender|wecker|remind\w*|appointment|meeting|alarm|schedule)\b"),
    ("email", r"\b(e-?mail|mail an|email to)\b"),
    ("document", r"\b(dokument\w*|datei|pdf|anhang|seite \d+|page \d+|document|attachment|bericht|vertrag)\b"),
    ("briefing", r"\b(briefing|tagesüberblick|morning brief)\b"),
    ("search", r"\b(such\w*|google|recherch\w*|finde|search|look up|im internet|online|wikipedia|aktuell\w*|latest|heute|today|gestern|yesterday)\b"),
]

# Phrases that never need a tool: a message made up ONLY of these is answered directly.
# Not "ja", "ok", "yes": they may confirm something Simon prepared or offered, and that needs a tool.
DIRECT = re.compile(r"""^(
    hallo|hi|hey|hej|servus|moin|grüß\ dich|guten\ (morgen|tag|abend)|gute\ nacht|hello|good\ (morning|afternoon|evening|night)
  | wie\ geht'?s(\ dir|\ es\ dir)?|wie\ geht\ es\ dir|how\ are\ you(\ doing)?|alles\ (gut|klar)\ bei\ dir|what'?s\ up|und\ dir|and\ you
  | wie\ heißt\ du|wie\ heisst\ du|wer\ bist\ du|was\ bist\ du|was\ kannst\ du(\ alles)?|what'?s\ your\ name|what\ is\ your\ name
  | who\ are\ you|what\ are\ you|what\ can\ you\ do|wie\ alt\ bist\ du|how\ old\ are\ you
  | wie\ heiße\ ich|wie\ heisse\ ich|weißt\ du\ wer\ ich\ bin|kennst\ du\ mich|what'?s\ my\ name|what\ is\ my\ name|do\ you\ know\ me|who\ am\ i
  | danke(\ schön|\ dir|\ sehr)?|vielen\ dank|thanks?(\ you)?(\ so\ much)?|merci
  | super|cool|toll|klasse|perfekt|prima|sehr\ gut|great|nice|perfect|awesome
  | tschüss|tschüs|ciao|bye|bis\ (später|dann|morgen|bald)|see\ you|goodbye|good\ bye
  | erzähl(\ mir)?\ (einen|nen)\ witz|tell\ me\ a\ joke|sag\ was\ lustiges
  | du\ bist\ (toll|super|klasse|lustig|witzig)|you\ are\ (great|funny|awesome)|ich\ mag\ dich|i\ like\ you
  | entschuldigung|sorry|tut\ mir\ leid
  | wie\ ist\ dein\ name|wie\ lautet\ dein\ name|hast\ du\ einen\ namen|was\ machst\ du|was\ hast\ du\ vor|was\ geht|na
  | wie\ läuft'?s|wie\ läuft\ es|bist\ du\ (da|wach|bereit)|hörst\ du\ mich|kannst\ du\ mich\ hören|verstehst\ du\ mich
  | erzähl\ (mir\ )?(was|etwas)\ (über|von)\ dir|wer\ hat\ dich\ (gemacht|gebaut|erschaffen)|bist\ du\ eine?\ (ki|mensch|roboter)
  | what\ are\ you\ doing|what\ are\ you\ up\ to|are\ you\ there|can\ you\ hear\ me|do\ you\ understand\ me
  | tell\ me\ about\ yourself|who\ (made|built|created)\ you|are\ you\ an?\ (ai|human|robot)|how'?s\ it\ going
  | okay\ danke|ok\ danke|alles\ klar\ danke
)(\s|$)""", re.X)
REST = {"du", "dir", "auch", "und", "and", "you", "too", "so", "noch", "mir", "gut", "dann", "heute", "today", "gerade",
        "jetzt", "now", "right", "eigentlich", "denn", "so", "hier", "here", "mein", "freund", "friend", "lieber", "dear"}


def _norm(text: str) -> str:
    t = (text or "").lower().strip()
    t = re.sub(r"[^\w\s'äöüß-]", " ", t)
    t = re.sub(r"\b(simon|bitte|please|mal|doch|denn|eigentlich|ähm|äh)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _direct(t: str) -> bool:
    """True when the message consists only of small-talk phrases (and a few small words)."""
    found = False
    for _ in range(8):
        m = DIRECT.match(t)
        if not m:
            break
        found = True
        t = t[m.end():].strip()
    return found and all(w in REST for w in t.split())


def task_kind(text: str) -> str:
    t = (text or "").lower()
    for kind, pattern in KINDS:
        if re.search(pattern, t):
            return kind
    return "general"


# time and date are in Simon's instructions already: answered at once, without tools
CLOCK = re.compile(r"^(sag mir |kannst du mir sagen )?(wie spät ist es|wie viel uhr( ist es)?|wieviel uhr( ist es)?|welche uhrzeit( haben wir)?"
                   r"|welcher tag ist (heute|es)|welches datum( ist heute| haben wir)?|der wievielte ist heute|was für ein tag ist heute"
                   r"|what time is it|what'?s the time|what is the time|what day is (it|today)|what'?s the date|what is the date"
                   r"|what'?s today'?s date|which day is today)( (jetzt|gerade|heute|now|today|right now))?$")


def classify(text: str, has_documents: bool = False) -> dict:
    """{"route": "direct" | "tool", "kind": ...}."""
    t = _norm(text)
    if CLOCK.match(t):
        return {"route": "direct", "kind": "direct"}
    if t and len(t.split()) <= 12 and _direct(t):  # small talk first: "wie geht's dir heute" is not a search
        return {"route": "direct", "kind": "direct"}
    kind = task_kind(text)
    if kind == "general" and has_documents and len(t.split()) > 3:
        kind = "document"  # a question in a chat with documents is most likely about them
    return {"route": "tool", "kind": kind}


TOOL_KINDS = {
    "get_weather": "weather", "get_crypto": "price", "get_stock": "price", "convert_currency": "price",
    "prepare_crypto_trade": "price", "get_news": "news", "web_search": "search", "read_webpage": "search",
    "wikipedia": "search", "wiki": "search", "search_memory": "search", "create_image": "image", "search_images": "photos",
    "create_video": "video", "search_videos": "videos", "open_website": "web", "create_talking_video": "video", "create_file": "file", "read_document": "document", "show_route": "route",
    "create_event": "calendar", "create_reminder": "calendar", "list_reminders": "calendar",
    "cancel_reminder": "calendar", "draft_email": "email", "morning_briefing": "briefing", "set_prompt": "prompt",
}
