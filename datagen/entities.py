"""Template rendering with character-span tracking for gold entity labels (FR-2).

Templates use {slot} placeholders. Noise (typos) is applied only to literal
segments, never to entity values, so recorded spans always match the final text.
"""

import re

ENTITY_SLOTS = {"order_id", "product", "amount", "incident_date", "purchase_channel",
                "email", "phone", "customer_ref"}

_SLOT_RE = re.compile(r"(\{[a-z_]+\})")


def noisify(text, rng, rate):
    """Word-level typos: swap/drop/duplicate a letter."""
    if rate <= 0 or not text:
        return text
    words = text.split(" ")
    for i, w in enumerate(words):
        if len(w) > 3 and rng.random() < rate:
            j = rng.randrange(1, len(w) - 1)
            op = rng.random()
            if op < 0.4:
                w = w[:j - 1] + w[j] + w[j - 1] + w[j + 1:]
            elif op < 0.7:
                w = w[:j] + w[j + 1:]
            else:
                w = w[:j] + w[j] + w[j:]
            words[i] = w
    return " ".join(words)


def render(tmpl, values, rng=None, typo_rate=0.0, entity_slots=None):
    """Returns (text, spans). Spans: {type, text, start, end}."""
    if entity_slots is None:
        entity_slots = ENTITY_SLOTS
    out = []
    spans = []
    pos = 0
    for part in _SLOT_RE.split(tmpl):
        if not part:
            continue
        m = re.fullmatch(r"\{([a-z_]+)\}", part)
        if m:
            key = m.group(1)
            if key not in values:
                raise KeyError(f"template slot {{{key}}} has no value; template: {tmpl!r}")
            val = str(values[key])
            if key in entity_slots and val:
                spans.append({"type": key, "text": val, "start": pos, "end": pos + len(val)})
            out.append(val)
            pos += len(val)
        else:
            lit = noisify(part, rng, typo_rate) if rng is not None else part
            out.append(lit)
            pos += len(lit)
    return "".join(out), spans


def join_pieces(pieces, sep):
    """pieces: list of (text, spans). Concatenates and re-offsets spans."""
    text = ""
    spans = []
    for i, (t, sp) in enumerate(pieces):
        if i > 0:
            text += sep
        off = len(text)
        text += t
        for s in sp:
            spans.append({**s, "start": s["start"] + off, "end": s["end"] + off})
    return text, spans
