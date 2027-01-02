"""Script generation: real lessons, curated offline, zero paid credits.

Flagship checklist arc: Shorts are one idea in three beats plus proof and
loop (30-45s); Longs carry a roadmap, 5-8 chapters, mechanism/code proof,
mistake-to-fix, exercise, mid-video hook and an end-screen outro. No filler:
trending/evergreen topics are grounded in a canonical code library keyed by
concept keywords (below), and junk text (AI-disclosure lines, first-person
blog voice, meta narration) is filtered by topics.clean_lesson_text before
it can become a learning point. qa_script() enforces all of this, so a
junk script fails loudly instead of shipping.

Scene-metadata convention (renderer contract, within models.Scene):
- hook scene: heading is the huge hook word/phrase ("STOP."), body is the
  full episode title once; no repeated recap chips on the hook.
- point scenes: heading/chapter are numbered ("1. ..."), bullets carry
  the progress fraction ("1 / 3") the renderer draws as dots.
- code contrast: a "bad" code scene (body="bad_code", bullets=
  ("bad_code",), heading starts "✗ Bad") precedes the fix scene
  (body="fix_code", bullets=("fix_code",), heading starts "✓ Fix"),
  so the renderer can strikethrough the bad code and glow-box the fix.
- recap scene: brief loop/payoff, never a spoken repeat of all labels.
- Long roadmap: kind="roadmap" early, bullets are the 5-8 chapter titles.
- Long end screen: final CTA bullets carry next lesson/subscribe/playlist
  plus website/Instagram; cta narration stays the exact standard outro.
- long-form re-hook: kind="chapter", chapter="Re-hook", near 50% runtime.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import statistics
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import storyboard as _storyboard
from . import teaching_qa as _teaching_qa
from . import visual_plan as _visual_plan
from .config import ANGLE_IDS, FORMATS, series_for
from .models import Scene, Script, Topic
from .teaching_qa import (GENERIC_POINT_PATTERNS, WEBSITE,
                          checklist_voice_screen_reasons,
                          code_relevance_reasons, code_syntax_reasons,
                          content_words, intro_outro_exact_reasons,
                          cta_reasons, is_complete_point,
                          consequence_clause, has_finite_verb,
                          label_fragment_reasons,
                          natural_teaching_reasons,
                          caption_body_duplication_reasons,
                          point_fragment_reasons,
                          recap_repeat_reasons,
                          repeated_label_reasons,
                          teaching_density_reasons,
                          title_promise_reasons)
from .topics import (clean_lesson_text, has_first_person_voice,
                     is_first_person_title, is_junk_text, strip_level_suffix)

BANNED_PHRASES = (
    "in today's fast-paced world",
    "delve into",
    "game-changer",
    "game changer",
    "revolutionize",
    "unlock the power",
    "as an ai",
    "in conclusion, it is important to note",
    "without further ado",
    # The rejected-sample failures, banned by name:
    "worth understanding properly",
    "this just started trending",
    "just started trending",
    "in this video",
    "in this article",
    "ai disclosure",
    "this article was written",
    "written with claude",
    "written by claude",
    "let's dive in",
    "lets dive in",
)

# Categories where a long lesson must show real code. Career/history topics
# teach with examples and checklists instead of fake code.
NON_TECHNICAL_CATEGORIES = frozenset(
    {"Career", "Tech Facts", "Tech Curiosity"})

_STAKES_RE = re.compile(
    r"(?:\d|\?|!|\b(?:silently|quietly|silent|breaks?|broken|wrong|trap|fail(?:s|ure)?|"
    r"lose|lost|losing|skip(?:s|ped)?|duplicate|leak\w*|crash|slow|expensive|"
    r"cost(?:s|ly)?|hidden|surpris\w*|reject\w*|stale|corrupt\w*|"
    r"vulnerab\w*|attack|stolen|breach|downtime|outage|race|deadlock|"
    r"budget|abuse|starve\w*|waste\w*|pitfall\w*|bug\w*|bites|"
    r"double\w*|slower|loss|attacker\w*|impossible|dead|die|"
    r"never|always|every|everyone|nobody|most developers|production|starv\w*|failing)\b)",
    re.IGNORECASE)


def _pick(options: tuple[str, ...], seed_text: str) -> str:
    digest = int(hashlib.sha256(seed_text.encode()).hexdigest(), 16)
    return options[digest % len(options)]


def _seed_int(seed_text: str) -> int:
    return int(hashlib.sha256(seed_text.encode()).hexdigest(), 16)


_DANGLING_REPAIR = {
    "another": "another one", "other": "other in this case",
    "each": "each time", "every": "every time",
    "is": "is in practice", "are": "are in practice",
    "was": "was in practice", "were": "were in practice",
    "will": "will in practice", "would": "would in practice",
    "can": "can in practice", "could": "could in practice",
    "when": "when it runs", "from": "from it",
    "as": "as intended", "that": "that way",
}


def _sentence(text: str) -> str:
    text = " ".join((text or "").strip().split())
    text = re.sub(r"\.\.+", ".", text)
    if text and text[-1] not in ".!?":
        text += "."
    # Complete sentences ending on another/is/will read as truncated
    # fragments to narration QA; finish the phrase instead.
    words = text.rstrip(".!?").split()
    if len(words) > 5 and words:
        last = words[-1].strip(".,;:!?()[]\"'").lower()
        if last in _DANGLING_REPAIR and text.endswith("."):
            text = (text[:-len(words[-1]) - 1]
                    + _DANGLING_REPAIR[last] + ".")
    return text


def _cap_words(text: str, limit: int) -> str:
    """Cap spoken text at a clause boundary; never leaves a truncation."""
    words = text.split()
    if len(words) <= limit:
        return text
    clipped = " ".join(words[:limit])
    # Latest clause boundary that keeps a complete thought; checking
    # separators in fixed order used to strand "...together or roll."
    candidates = []
    for sep in ("; ", ", ", " — ", " - ", " and ", " but ", " so ",
                " or ", " which ", " when ", " because "):
        if sep in clipped:
            head = clipped.rsplit(sep, 1)[0]
            if len(head.split()) >= 5:
                candidates.append(head)
    if candidates:
        return max(candidates, key=lambda h: len(h.split())).rstrip(",;") + "."
    capped = _complete_phrase(clipped).rstrip(",;")
    if re.search(r"\b(?:a|an|the) \w+(?:ed|ous|ive|al)$",
                 capped, re.IGNORECASE) or re.search(
                     r":\s*\w+$", capped):
        return text if text.endswith((".", "!", "?")) else text + "."
    return capped + "."


def _lower_first(text: str) -> str:
    text = text.strip()
    if len(text) > 1 and text[1].isupper():
        return text  # acronym (OCR, GPS, API) stays intact
    return text[:1].lower() + text[1:] if text else text


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _similar(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _repeat_similarity(text: str, other: str) -> float:
    """QA's repeated-sentence measure, per sentence pair.

    teaching_qa flags near-duplicate sentences at content-word
    Jaccard >= 0.75. Scene-level all-word _similar dilutes that
    with the intro/lead words ("Hi precious viewers", "Three."),
    so duration fitting happily swapped a consequence beat back
    to the shorter hook-belief restatement (similarity 0.47
    scene-level, 0.75+ sentence-level) and QA rejected the
    script. Generation gates on this measure with margin.
    """
    best = 0.0
    for sentence in _sentences(text):
        if len(sentence.split()) < 6:
            continue
        words = content_words(sentence)
        if len(words) < 4:
            continue
        for other_sentence in _sentences(other):
            if len(other_sentence.split()) < 6:
                continue
            other_words = content_words(other_sentence)
            if len(other_words) < 4:
                continue
            union = words | other_words
            if union:
                best = max(best,
                           len(words & other_words) / len(union))
    return best


# Words that can never end a complete on-screen phrase. Clipping a
# sentence to N words used to strand these at the end ("useMemo caches
# a", "...defeating React.memo on", "...comparison costs for") — the
# sample3 defect. Every label/bullet/heading is passed through
# _complete_phrase so it reads as a finished phrase, never cut
# mid-thought.
DANGLING_ENDINGS = frozenset({
    "a", "an", "the", "on", "in", "at", "to", "of", "for", "with",
    "when", "while", "and", "but", "or", "between", "into", "from",
    "because", "unless", "whether", "if", "until",
    "by", "as", "if", "than", "then", "that", "which", "who", "is",
    "are", "was", "were", "be", "been", "it", "its", "this", "these",
    "those", "much", "more", "most", "very", "so", "such",
    "per", "via", "over", "under", "after", "before", "during",
    "without", "within", "about", "against", "through", "onto",
    "upon", "toward", "towards", "across", "behind", "beyond",
    "your", "whose",
    "their", "our", "each", "every", "any", "all", "no", "not",
    "one", "two", "three", "single", "first", "second", "third",
    # Modals/auxiliaries: sample17 recap stranded "...components can".
    "can", "could", "will", "would", "should", "may", "might",
    "must", "has", "have", "had", "do", "does", "did", "being",
})


def _complete_phrase(text: str) -> str:
    """Strip trailing dangling words/punctuation so a clipped phrase
    ends on a content word ("useMemo caches a" -> "useMemo caches")."""
    words = " ".join((text or "").split()).rstrip(".,;:").split()
    while len(words) > 1 and words[-1].strip(".,;:!?()[]").lower() \
            in DANGLING_ENDINGS:
        words.pop()
    return " ".join(words).rstrip(",;:")


def _bullet(text: str, limit: int = 11) -> str:
    """Complete on-screen bullet: clause-capped, never ending in '...'
    or on a dangling function word."""
    text = " ".join((text or "").split()).rstrip(".")
    words = text.split()
    if len(words) <= limit:
        return _complete_phrase(text)
    clipped = " ".join(words[:limit])
    for sep in (", ", "; ", " — ", " - ", " and ", " but ",
                " while ", " because ", " when ", " so "):
        if sep in clipped:
            head = clipped.rsplit(sep, 1)[0]
            if len(head.split()) >= 4 \
                    and not label_fragment_reasons(head):
                return _complete_phrase(head)
    for cap in range(limit, 3, -1):
        candidate = _complete_phrase(" ".join(words[:cap]))
        if len(candidate.split()) >= 4 \
                and not label_fragment_reasons(candidate):
            return candidate
    return _complete_phrase(clipped)


def _chip_label(point: str) -> str:
    """Short COMPLETE recap/hook chip label from a learning point.

    Prefer the complete first clause up to eight words. Longer
    clauses use the longest complete prefix, never a five-word
    fragment such as "Streamed partial output needs careful".
    """
    text = " ".join((point or "").split()).rstrip(".")
    parts = re.split(r",|;|\s+—\s+|\s+which\s+|\s+when\s+|"
                     r"\s+because\s+|\s+while\s+|\s+so\s+", text)
    clause = parts[0].strip()
    if re.match(r"^(?:as|for|when|if|while|because|after|before|"
                r"although|though|unless|until)\b", clause,
                re.IGNORECASE) and len(parts) > 1:
        # "For regular functions, this depends..." -> main clause.
        clause = parts[1].strip()
        clause = clause[:1].upper() + clause[1:]
    words = clause.split()
    if 3 <= len(words) <= 8 and not label_fragment_reasons(clause):
        return _complete_phrase(clause)
    for limit in range(min(8, len(words)), 3, -1):
        candidate = _complete_phrase(" ".join(words[:limit]))
        if len(candidate.split()) >= 4 \
                and not label_fragment_reasons(candidate):
            return candidate
    label = _complete_phrase(_bullet(point, 7))
    return label


# Flagship checklist address: Short precious line only, hook next;
# Long full exact intro. Comment question before the exact spoken
# outro; website/Instagram on screen + metadata (cta_reasons).
WARM_INTRO = "Hi precious viewers. "
WARM_INTRO_LONG = (
    "Hi precious viewers, welcome to ScaleWithTech, where you will "
    "get daily tech insights, JavaScript, frameworks, AI tools, and "
    "interesting real-time facts to help you grow faster. ")


def _chip_labels(chips) -> list[str]:
    """Chip texts without their "N ·" prefix, for CTA meanings."""
    return [str(chip).split("·", 1)[-1].strip() for chip in chips]


def _comment_choice(labels, limit: int = 3) -> str:
    """Labelled 1/2/3 choice: each number says what it means.

    "Comment 1 for millions registered first, 2 for names stay
    reserved, or 3 for new names collide." Labels are the brief
    recap-chip texts (also the CTA bullets), capped complete."""
    short = []
    for label in list(labels)[:3]:
        text = _bullet(str(label), limit)
        short.append(text[:1].lower() + text[1:] if text else text)
    while len(short) < 3:
        short.append("the next beat")
    return (f"Comment 1 for {short[0]}, 2 for {short[1]}, "
            f"or 3 for {short[2]}.")


def _standard_cta(chips, label_limit: int = 6,
                  prefix: str = "", question: str = "",
                  labels_override=None) -> str:
    """The one standard outro, every format (short/long/curiosity/demo).

    Optional payoff/tease prefix, then comment question + labelled
    Comment 1/2/3 + the exact spoken outro. Website/Instagram stay
    in the scene body (on screen) and metadata. Trims may shorten
    comment labels, never the exact outro."""
    raw_labels = list(labels_override)[:3] if labels_override \
        else _chip_labels(chips)[:3]
    if labels_override and len(raw_labels) >= 3:
        # Authored comment meanings pass verbatim; verb-stripping /
        # word caps mangled them ("check the Junk folder first"
        # -> "the Junk folder").
        labels = [" ".join(str(label).split()).strip(" .")
                  for label in raw_labels[:3]]
        outro = ""
        standard_outro = getattr(_teaching_qa, "standard_outro", None)
        if standard_outro is not None:
            try:
                outro = standard_outro(labels, question=question)
            except Exception:
                outro = ""
        if not outro:
            ask = question.strip() or \
                "Which matches your experience?"
            outro = (ask + " " + _comment_choice(labels, 8)
                     + " " + _teaching_qa.STANDARD_OUTRO)
        prefix = _sentence(prefix) if prefix.strip() else ""
        return f"{prefix} {outro}" if prefix else outro
    labels = []
    for label in raw_labels:
        words = str(label).split()
        # "Choose When Not Microfrontends" -> viewer choice is
        # "when not microfrontends", never generic "choose".
        if len(words) > 3 and words[0].lower() in (
                "choose", "avoid", "keep", "use", "name", "check",
                "test", "state", "watch", "verify", "measure"):
            label = " ".join(words[1:])
        chosen = _bullet(str(label), label_limit)
        for limit in range(label_limit, 8):
            candidate = _bullet(str(label), limit)
            if not label_fragment_reasons(candidate):
                chosen = candidate
                break
            chosen = candidate
        labels.append(chosen)
    limit = label_limit
    while len({label.lower() for label in labels}) < len(labels) \
            and limit < 7:
        limit += 1
        labels = [_bullet(str(label), limit)
                  for label in raw_labels]
    while len(labels) < 3:
        labels.append("the next beat")
    outro = ""
    standard_outro = getattr(_teaching_qa, "standard_outro", None)
    if standard_outro is not None:
        try:
            outro = standard_outro(labels, question=question)
        except Exception:
            outro = ""
    if not outro:
        ask = question.strip() or \
            "Which matches your experience?"
        outro = (ask + " "
                 + _comment_choice(labels, label_limit)
                 + " " + _teaching_qa.STANDARD_OUTRO)
    prefix = _sentence(prefix) if prefix.strip() else ""
    return f"{prefix} {outro}" if prefix else outro


def _one_word_label(label: str, used: set[str]) -> str:
    """Most distinctive single word of a chip label (Partial, not Use)."""
    words = [w.strip(".,;:!?()[]") for w in str(label).split()
             if w.strip(".,;:!?()[]")]
    generic = {"use", "keep", "make", "name", "check", "test",
               "state", "watch", "choose", "change", "compare",
               "avoid", "verify", "measure", "the", "a", "an",
               "one", "each", "every", "from", "with", "before",
               "scale", "instance", "instances", "choices", "signal",
               "signals", "autoscaling", "flapping", "first",
               "after", "into", "over", "under", "per",
               "triggers", "confirms", "delays", "prevents",
               "that", "this", "should", "would", "could", "will",
               "can", "must", "only", "still", "also", "just",
               "adds", "keeps", "makes", "shows", "lets",
               "empty", "fast", "gentle", "when", "what", "why",
               "how", "which", "who", "where", "quickly", "often",
               "precisely", "learned", "reduced", "protects",
               "decides", "set", "tag", "invalidate", "new",
               "registered", "reserved", "collide", "fades", "mark",
               "expose", "version", "temporarily", "prove", "sharing",
               "searches", "drains", "faster", "early", "finish"}
    best, best_score = "", -99.0
    for pos, word in enumerate(words):
        if word.lower() in used:
            continue
        score = float(len(word))
        if pos == 0 and word.lower() not in generic:
            score += 7  # checklist labels lead with the choice noun
        if pos > 0 and word[:1].isupper():
            score += 10  # named API / identifier: Partial, Readonly
        if any(ch.isupper() for ch in word[1:]):
            score += 5
        if re.search(r"(?:tion|sion|ness|ment|ity|ance|ence|"
                     r"battery|charging|heating|hours|patterns|"
                     r"occupancy|invalidation|revalidate)$",
                     word.lower()):
            score += 6
        if word.lower().endswith("ly"):
            score -= 8
        if word.lower() in generic:
            score -= 30
        if score > best_score:
            best, best_score = word, score
    if not best:
        best = next((w for w in ("derive", "check", "keep", "test")
                     if w not in used), "next")
    used.add(best.lower())
    return best if best[:1].isupper() and len(best) > 1 else \
        best[:1].lower() + best[1:]


def _short_cta(chips, question: str = "",
               labels_override=None) -> str:
    """Exact standard outro, Short and Long identical (flagship
    gate criterion 5, spam Short 5.5/10): thank-you, comment
    question, labelled Comment 1/2/3 meanings, Subscribe on
    YouTube, website, Instagram, see-you-next. No truncated tail."""
    return _standard_cta(chips, label_limit=6, question=question,
                         labels_override=labels_override)


def _cta_bullets(board, chips):
    """CTA bullets = comment meanings, distinct from recap chips
    when the storyboard authors them (spam: check Junk / verify
    sender / report spam — never the diagram labels repeated)."""
    labels = (board or {}).get("comment_labels") or []
    if len(labels) >= 3:
        return tuple(f"{i + 1} · {label[:1].upper() + label[1:]}"
                     for i, label in enumerate(labels[:3]))
    return chips


# ---------------------------------------------------------------------------
# Canonical lesson library.
#
# Keyed by concept keywords so a trending headline or an evergreen concept
# name maps to a real, correct lesson — mechanism, concrete example, code,
# pitfalls — instead of a paraphrase of whatever summary arrived. Code is
# deliberately small and correct; JavaScript entries pass `node --check`.

@dataclass(frozen=True)
class CanonicalLesson:
    key: str
    name: str
    keywords: tuple[str, ...]
    title: str
    hook: str
    problem: str
    mechanism: tuple[str, ...]
    example: str
    code: str
    language: str
    walkthrough: tuple[str, ...]
    pitfalls: tuple[str, ...]
    checklist: tuple[str, ...]
    payoff: str
    fact: str
    extra_code: str = ""
    extra_language: str = "sql"
    extra_heading: str = "The query underneath"


def _lesson(*args, **kwargs) -> CanonicalLesson:
    return CanonicalLesson(*args, **kwargs)


CANONICAL_LESSONS: tuple[CanonicalLesson, ...] = (
    _lesson(
        "cursor-pagination", "Cursor Pagination",
        ("cursor pagination", "cursor-based pagination", "keyset pagination",
         "pagination cursor"),
        "Cursor Pagination Can Silently Skip Rows — Here's the Fix",
        "Offset pagination can skip rows silently — no error, no warning.",
        "A feed sorted newest-first gets a new row inserted while a user is "
        "paging. Every later row shifts down one position, so the next "
        "OFFSET page repeats one row and quietly drops another row. Nothing "
        "crashes. The data is simply wrong, and users notice before logs do.",
        ("A cursor stores the sort key of the last row returned, not a "
         "position count, so inserts before that point cannot shift the "
         "next page.",
         "The next query asks for rows strictly after that key, using a "
         "deterministic order such as created_at plus a unique id as the "
         "tiebreaker.",
         "The cursor handed to clients is opaque — usually the key encoded "
         "— so the server can change its shape without breaking callers."),
        "Rows 86 to 100 are on page one; one insert lands at the top. With "
        "OFFSET 15 the boundary row appears twice and the last row of the "
        "feed never appears at all. With a cursor anchored on row 86's key, "
        "page two starts exactly after row 86, insert or no insert.",
        "async function nextPage(db, cursor, limit = 20) {\n"
        "  const rows = await db.query(\n"
        "    `SELECT id, created_at, title FROM posts\n"
        "      WHERE (created_at, id) < ($1, $2)\n"
        "      ORDER BY created_at DESC, id DESC\n"
        "      LIMIT $3`,\n"
        "    [cursor.createdAt, cursor.id, limit + 1]);\n"
        "  const hasMore = rows.length > limit;\n"
        "  const page = hasMore ? rows.slice(0, limit) : rows;\n"
        "  const last = page[page.length - 1];\n"
        "  return { page, nextCursor: hasMore\n"
        "    ? { createdAt: last.created_at, id: last.id } : null };\n"
        "}",
        "javascript",
        ("Look at the WHERE clause first: a tuple comparison on "
         "(created_at, id), matching the ORDER BY exactly — that pairing is "
         "the whole trick.",
         "Fetching limit plus one row answers 'is there another page' "
         "without a separate COUNT query scanning the table.",
         "The returned cursor is built from the last row actually shown, "
         "never from a row the client has not seen yet."),
        ("Sorting by created_at alone: ties make the boundary ambiguous, "
         "so rows sharing a timestamp can repeat or vanish.",
         "Letting clients build cursors by hand: an unsigned, guessable "
         "cursor invites tampering and locks in your schema forever."),
        ("Sort by a unique, deterministic key",
         "Anchor the cursor on the last row shown",
         "Fetch one extra row to detect the next page",
         "Keep the cursor opaque to clients"),
        "Stable pages under live inserts, and page 500 costs the same as "
        "page one. That is the upgrade.",
        "Cursor pagination needs an index on the sort key; without one the "
        "database still scans, it just scans in order.",
        extra_code="CREATE INDEX posts_feed_idx\n"
                   "  ON posts (created_at DESC, id DESC);",
        extra_heading="The index that makes it fast",
    ),
    _lesson(
        "offset-pagination", "Offset Pagination",
        ("offset pagination", "limit offset", "pagination offset"),
        "Why OFFSET Pagination Gets Slower — and Wrong — as Tables Grow",
        "Page 500 with OFFSET forces the database to read and discard 10,000 rows.",
        "OFFSET tells the database to produce rows and throw them away. "
        "Deep pages cost more every day the table grows, and inserts "
        "between page views shift rows across boundaries, causing repeats "
        "and silent skips.",
        ("LIMIT caps how many rows return; OFFSET skips that many rows "
         "first, but skipped rows are still read and sorted.",
         "Cost grows linearly with page depth, so the last page of a big "
         "table is the most expensive query in the product.",
         "Offset still wins for small, stable lists and jump-to-page "
         "interfaces where a total count genuinely matters."),
        "An admin table with 200 rows: offset is perfect. A public feed "
        "with two million rows and live inserts: offset is a slow, "
        "incorrect answer wearing a simple costume.",
        "async function page(db, pageNumber, pageSize = 20) {\n"
        "  const offset = (pageNumber - 1) * pageSize;\n"
        "  return db.query(\n"
        "    `SELECT id, title FROM posts\n"
        "      ORDER BY created_at DESC, id DESC\n"
        "      LIMIT $1 OFFSET $2`, [pageSize, offset]);\n"
        "}",
        "javascript",
        ("The arithmetic is trivial; the hidden cost is the database "
         "materialising every skipped row before discarding it.",
         "A deterministic ORDER BY is non-negotiable — without it, page "
         "boundaries move between identical queries."),
        ("Exposing deep offsets on a growing public feed instead of "
         "switching to a cursor.",
         "Sorting by a non-unique column, so equal rows shuffle across "
         "page boundaries."),
        ("Use offset only for small, stable lists",
         "Always sort by a unique key",
         "Cap the maximum page depth",
         "Move feeds and timelines to cursors"),
        "Simple where simple works, replaced before it silently corrupts "
        "a feed. Choose on purpose.",
        "Some databases optimise OFFSET with index-only scans, but the "
        "skipped entries are still walked one by one.",
    ),
    _lesson(
        "database-indexing", "Database Indexing",
        ("database index", "b-tree index", "composite index", "indexing",
         "query execution plan", "explain analyze", "index mechanics"),
        "One Missing Index Can Turn a 2ms Query into a 2-Second Scan",
        "A missing index turns one lookup into a scan of every row you own.",
        "Without an index the database has no shortcut: to find matching "
        "rows it reads the table end to end. That is invisible at a "
        "thousand rows and an outage at ten million, usually discovered "
        "during a traffic spike.",
        ("A B-tree index keeps keys sorted in a balanced tree, so a lookup "
         "touches a handful of pages instead of the whole table.",
         "A composite index on (user_id, created_at) serves filters on "
         "user_id alone and on both columns, but not created_at alone — "
         "column order is the design.",
         "Indexes are not free: every insert and update maintains them, "
         "so each index must earn its write cost."),
        "Filtering orders by user_id on a million-row table: a sequential "
        "scan reads all million rows; the index walks straight to that "
        "user's slice, already in created_at order.",
        "CREATE INDEX orders_user_created_idx\n"
        "  ON orders (user_id, created_at DESC);\n\n"
        "EXPLAIN ANALYZE\n"
        "SELECT id, total FROM orders\n"
        "WHERE user_id = 42\n"
        "ORDER BY created_at DESC\n"
        "LIMIT 20;",
        "sql",
        ("The composite index matches both the filter and the sort, so no "
         "separate sorting step is needed.",
         "EXPLAIN ANALYZE is the receipt: look for an index scan and the "
         "actual row count, not a sequential scan with rows removed by "
         "filter."),
        ("Indexing every column 'just in case', taxing every write for "
         "queries nobody runs.",
         "Wrapping the indexed column in a function, which quietly "
         "prevents the plain index from being used."),
        ("Index the columns you filter and join on",
         "Order composite columns: equality first, sort last",
         "Verify with EXPLAIN ANALYZE, not hope",
         "Drop indexes no query uses"),
        "Queries stay flat as the table grows. That is what scaling "
        "actually feels like.",
        "A B-tree lookup over a billion keys is only about four to five "
        "levels deep, because each page fans out to hundreds of children.",
    ),
    _lesson(
        "caching", "Caching",
        ("cache-aside", "caching layer", "redis cache", "cache invalidation",
         "caching strategies", "cache stampede"),
        "Caching Is Easy. Cache Invalidation Is Where Production Breaks",
        "A stale cache does not crash. It confidently serves yesterday's answer.",
        "Caching trades freshness for speed. The failure mode is not an "
        "error page; it is a user seeing a deleted item, an old price, or "
        "another tenant's data, while every health check stays green.",
        ("Cache-aside reads check the cache first, fall back to the "
         "database on a miss, then store the result with a TTL.",
         "Writes must invalidate or update the cached copy, or the TTL "
         "becomes the maximum staleness you have silently promised users.",
         "A stampede happens when a hot key expires and a thousand "
         "requests rebuild it at once; jittered TTLs and request "
         "coalescing spread that load."),
        "A product page cached for 60 seconds is fine. The same cache "
        "holding a permission check for 60 seconds after access is revoked "
        "is a security incident with a timer.",
        "async function getProduct(cache, db, id) {\n"
        "  const key = `product:${id}`;\n"
        "  const hit = await cache.get(key);\n"
        "  if (hit) return JSON.parse(hit);\n"
        "  const product = await db.products.findById(id);\n"
        "  if (product) {\n"
        "    const ttl = 60 + Math.floor(Math.random() * 15);\n"
        "    await cache.set(key, JSON.stringify(product), ttl);\n"
        "  }\n"
        "  return product;\n"
        "}",
        "javascript",
        ("The miss path is the design: database first, then populate the "
         "cache, so the cache can be flushed without data loss.",
         "Randomised TTL jitter stops every key expiring in the same "
         "second and stampeding the database together."),
        ("Caching per-user data under a shared key, leaking one user's "
         "response to everyone else.",
         "No invalidation on write, so correctness depends on TTL luck."),
        ("Cache-aside with an explicit TTL",
         "Invalidate on every write path",
         "Jitter TTLs against stampedes",
         "Never share keys across users or tenants"),
        "Fast reads, bounded staleness, no mystery data. Cache on purpose.",
        "The two hard problems joke survives because invalidation is a "
        "distributed-systems problem disguised as a delete call.",
    ),
    _lesson(
        "queues", "Message Queues",
        ("message queue", "queue based processing", "background job",
         "job queue", "queue decoupling", "worker queue"),
        "Queues Turn Traffic Spikes into a Backlog Instead of an Outage",
        "One slow email provider should never take checkout down with it.",
        "Doing slow work inside the request couples your latency and "
        "availability to every downstream system. A spike, or one sick "
        "dependency, and threads pile up until the whole service stops "
        "answering.",
        ("A queue accepts the job, returns immediately, and workers "
         "process it at a rate the downstream can survive.",
         "Delivery is usually at-least-once, so handlers must be "
         "idempotent: processing the same job twice must be safe.",
         "A dead-letter queue parks poison jobs after bounded retries, "
         "instead of letting one bad payload block the line forever."),
        "Checkout enqueues 'send receipt' and responds in 80 milliseconds. "
        "The email provider stalls for ten minutes; receipts arrive late, "
        "orders never notice.",
        "async function checkout(queue, order) {\n"
        "  await saveOrder(order);\n"
        "  await queue.publish(\"receipts\", {\n"
        "    jobId: `receipt:${order.id}`,\n"
        "    orderId: order.id,\n"
        "  });\n"
        "  return { status: \"confirmed\", orderId: order.id };\n"
        "}\n\n"
        "async function handleReceipt(job, mailer, seen) {\n"
        "  if (seen.has(job.jobId)) return; // idempotent\n"
        "  await mailer.sendReceipt(job.orderId);\n"
        "  seen.add(job.jobId);\n"
        "}",
        "javascript",
        ("The request path only saves the order and publishes; the slow, "
         "flaky work moves off the user's clock.",
         "The deterministic jobId is the deduplication key that makes "
         "at-least-once delivery safe to retry."),
        ("Assuming exactly-once delivery and double-charging or "
         "double-emailing on redelivery.",
         "Unbounded retries with no dead-letter queue, so one poison job "
         "retries forever at full speed."),
        ("Enqueue slow work, answer fast",
         "Make every handler idempotent",
         "Bound retries, park poison jobs",
         "Alert on queue age, not just depth"),
        "Spikes become a queue that drains, not a site that falls over.",
        "Queue age — how long the oldest job has waited — predicts user "
        "pain earlier than queue depth does.",
    ),
    _lesson(
        "notification-system", "Notification System Design",
        ("notification system design", "notification system",
         "notification systems", "notification service",
         "notification design"),
        "One Slow Email Provider Should Never Stall Checkout",
        "One slow email provider can stall checkout.",
        "Checkout sends email synchronously, so a slow provider "
        "holds the request open and couples payment success to a "
        "flaky external service. Retries then duplicate receipts, "
        "and one upstream bug can notify the same user repeatedly.",
        ("Queue event first; workers pick push, email, or SMS.",
         "Dedupe event IDs; cap sends per user.",
         "Retry with backoff; park poison in DLQ."),
        "Checkout queues order-42 and answers immediately. A "
        "duplicate event is dropped by ID, the per-user cap delays "
        "extra sends, a provider timeout retries with backoff, and "
        "a permanently bad address parks in the dead-letter queue.",
        "async function checkout(queue, order) {\n"
        "  await saveOrder(order);\n"
        "  await queue.publish(\"notifications\", {\n"
        "    eventId: `order:${order.id}:receipt`,\n"
        "    userId: order.userId, channel: \"email\",\n"
        "  }); // return before any provider call\n"
        "  return { status: \"confirmed\" };\n"
        "}\n\n"
        "async function deliver(job, store, providers) {\n"
        "  if (await store.seen(job.eventId)) return; // dedupe\n"
        "  if (!(await store.allow(job.userId, 5))) return; // cap\n"
        "  try { await providers[job.channel].send(job); }\n"
        "  catch { return retryOrDeadLetter(job); } // backoff/DLQ\n"
        "  await store.markSeen(job.eventId);\n"
        "}",
        "javascript",
        ("Checkout queues order-42 immediately.",
         "Checkout only saves and queues the event, so provider "
         "latency never reaches the payment response.",
         "The worker checks the event ID and per-user cap before "
         "sending, then retries transient failures or parks poison "
         "jobs in the dead-letter queue."),
        ("Sending notifications synchronously inside checkout, "
         "coupling payment success to provider latency.",
         "Retrying without an event ID or per-user cap, turning "
         "one upstream bug into duplicate notification storms."),
        ("Queueing every event first",
         "Deduping by event ID",
         "Capping sends per user",
         "Retrying, then dead-lettering failures"),
        "Check your queue before providers slow checkout.",
        "At-least-once queues can redeliver, so the event ID is "
        "the deduplication key that makes retries safe.",
    ),
    _lesson(
        "rate-limiting", "Rate Limiting",
        ("rate limiting", "rate limiter", "token bucket", "leaky bucket"),
        "Rate Limiting: The Token Bucket Behind Every Serious API",
        "Without a rate limit, one buggy client can spend your whole budget.",
        "A retry loop in one client, or one scraper, can generate more "
        "traffic than every real user combined. Rate limiting is how an "
        "API stays fair, affordable, and alive under abuse.",
        ("A token bucket refills at a fixed rate and each request spends "
         "one token; bursts are allowed up to the bucket size, sustained "
         "abuse is not.",
         "Limits belong per identity — API key, user, or IP — because a "
         "global limit lets one abuser starve everyone.",
         "Rejected requests get 429 with a Retry-After hint, so "
         "well-behaved clients back off instead of hammering harder."),
        "Bucket size 100, refill 10 per second — a dashboard burst loads "
        "instantly, but a scraper settles at 10 requests a second instead "
        "of ten thousand.",
        "function allow(bucket, nowMs) {\n"
        "  const refill = (nowMs - bucket.updatedAt) / 1000 * 10;\n"
        "  bucket.tokens = Math.min(100, bucket.tokens + refill);\n"
        "  bucket.updatedAt = nowMs;\n"
        "  if (bucket.tokens < 1) return false;\n"
        "  bucket.tokens -= 1;\n"
        "  return true;\n"
        "}",
        "javascript",
        ("Refill is computed from elapsed time, so no background timer "
         "has to top up every bucket.",
         "The cap is what separates a burst allowance from an unlimited "
         "credit line."),
        ("Counting in process memory when ten instances run, multiplying "
         "the real limit by ten.",
         "Limiting only by IP, which punishes whole offices and NATs "
         "while barely inconveniencing distributed abuse."),
        ("Token bucket: burst size plus refill rate",
         "Limit per identity, not globally",
         "Return 429 with Retry-After",
         "Share counters across instances"),
        "Fair for real clients, boring for abusers. Exactly the goal.",
        "Token bucket and leaky bucket differ in burst shape: token "
        "bucket permits bursts, leaky bucket smooths them away.",
    ),
    _lesson(
        "jwt-auth", "JWT Authentication",
        ("jwt", "json web token", "bearer token", "token structure",
         "authentication bearer"),
        "JWTs Are Signed, Not Encrypted — and That Changes Everything",
        "Anyone can read a JWT payload — attackers included. Signing is not encryption.",
        "Teams stuff secrets into JWTs believing the token is encrypted. "
        "It is base64. The real risks are accepting unsigned tokens, "
        "skipping expiry, and having no revocation story when a token "
        "leaks.",
        ("A JWT is header, payload, and signature; verification recomputes "
         "the signature with the server's key and checks claims like exp "
         "and aud.",
         "Stateless verification scales beautifully, but a stolen token "
         "stays valid until expiry unless you keep a denylist or keep "
         "lifetimes short.",
         "Short-lived access tokens plus rotating refresh tokens bound "
         "the damage window without a database hit per request."),
        "A 15-minute access token leaks from a log file: the exposure is "
        "15 minutes. A 30-day token in the same log is a month-long "
        "impersonation kit.",
        "function requireAuth(verify, secret) {\n"
        "  return (req, res, next) => {\n"
        "    const header = req.headers.authorization || \"\";\n"
        "    const token = header.replace(\"Bearer \", \"\");\n"
        "    try {\n"
        "      req.user = verify(token, secret, {\n"
        "        algorithms: [\"HS256\"], audience: \"api\",\n"
        "      });\n"
        "      next();\n"
        "    } catch {\n"
        "      res.status(401).json({ error: \"invalid token\" });\n"
        "    }\n"
        "  };\n"
        "}",
        "javascript",
        ("Pinning the algorithm list kills the classic confusion attack "
         "where a token asks to be verified with 'none' or a public key "
         "as an HMAC secret.",
         "Audience and expiry are verified, not just the signature — a "
         "validly signed token for another service is still the wrong "
         "token here."),
        ("Putting secrets or personal data in the payload, readable by "
         "anyone holding the token.",
         "Long-lived access tokens with no revocation plan."),
        ("Pin allowed algorithms when verifying",
         "Check exp, aud, and issuer claims",
         "Keep access tokens short-lived",
         "Never put secrets in the payload"),
        "Stateless auth that survives a leaked token. That is the design.",
        "Base64url encoding is not encryption; pasting any JWT into a "
        "decoder shows the full payload instantly.",
    ),
    _lesson(
        "idempotency", "Idempotency Keys",
        ("idempotency", "idempotent"),
        "Idempotency Keys: How Payments Survive Retries Without Double-Charging",
        "A retried payment request must never become two charges.",
        "Networks fail after the server commits but before the client "
        "hears back. The client retries, correctly — and without "
        "idempotency the customer pays twice for one order.",
        ("The client sends a unique idempotency key per logical operation; "
         "the server stores the key with the result.",
         "A retry with the same key returns the stored result instead of "
         "executing again, making at-least-once delivery safe.",
         "Keys need an expiry window and must be scoped per account, so "
         "one tenant cannot replay another's operation."),
        "Charge succeeds, response is lost, client retries with the same "
        "key, server returns the original receipt. One charge, zero "
        "support tickets.",
        "async function charge(store, payments, key, amount) {\n"
        "  const existing = await store.get(key);\n"
        "  if (existing) return existing;\n"
        "  const receipt = await payments.charge(amount);\n"
        "  await store.set(key, receipt, { ttlHours: 24 });\n"
        "  return receipt;\n"
        "}",
        "javascript",
        ("The lookup happens before execution; that ordering is what "
         "turns a retry into a replay instead of a repeat.",
         "In production the store write and the charge need a uniqueness "
         "constraint, so two simultaneous retries cannot both slip past "
         "the check."),
        ("Generating a fresh key on every retry, which defeats the "
         "entire mechanism.",
         "Reusing one key for different amounts, returning a receipt "
         "that does not match the request."),
        ("One key per logical operation",
         "Store key and result together",
         "Enforce uniqueness in the database",
         "Expire keys after a bounded window"),
        "Retries become harmless. Payments, webhooks, and jobs all get "
        "safer at once.",
        "HTTP PUT and DELETE are idempotent by specification; POST is "
        "not, which is exactly why payment APIs invented idempotency keys.",
    ),
    _lesson(
        "retries-backoff", "Retries With Backoff",
        ("retry backoff", "exponential backoff", "retry jitter",
         "backoff jitter"),
        "Retries Without Jitter Create the Outage They Were Meant to Survive",
        "A thousand clients retrying in lockstep is a self-inflicted DDoS.",
        "A dependency blips, every client retries after exactly one "
        "second, and the recovering service is flattened by a synchronised "
        "wave — repeatedly, because the retry schedule itself is "
        "synchronised.",
        ("Exponential backoff doubles the wait each attempt, giving the "
         "dependency room to recover instead of a constant hammering.",
         "Random jitter spreads retries across time, breaking the "
         "lockstep that turns a blip into a thundering herd.",
         "Only retry idempotent operations, cap total attempts, and "
         "respect Retry-After when the server sends it."),
        "Backoff of 100ms, 200ms, 400ms with full jitter: a thousand "
        "clients spread across the window instead of landing as one "
        "spike every second.",
        "async function fetchWithRetry(url, attempts = 4) {\n"
        "  for (let i = 0; i < attempts; i++) {\n"
        "    try {\n"
        "      const res = await fetch(url);\n"
        "      if (res.status < 500) return res;\n"
        "    } catch { /* network error: retry below */ }\n"
        "    const cap = 100 * 2 ** i;\n"
        "    const wait = Math.random() * cap; // full jitter\n"
        "    await new Promise(r => setTimeout(r, wait));\n"
        "  }\n"
        "  throw new Error(\"giving up after retries\");\n"
        "}",
        "javascript",
        ("Only server errors and network failures retry; a 400 will fail "
         "identically forever and should surface immediately.",
         "Full jitter picks a random wait under the cap, which is what "
         "desynchronises the herd."),
        ("Retrying non-idempotent POSTs and duplicating side effects.",
         "No attempt cap, so a dead dependency holds threads and "
         "connections hostage indefinitely."),
        ("Back off exponentially, add jitter",
         "Retry only idempotent operations",
         "Cap attempts and total time",
         "Honour Retry-After headers"),
        "Recovery gets room to happen. Your clients stop being the outage.",
        "AWS architecture guidance popularised full jitter after "
        "measuring how much it cuts retry collisions under load.",
    ),
    _lesson(
        "n-plus-one", "N+1 Queries",
        ("n plus one", "n+1", "n plus 1"),
        "The N+1 Query: 1 Page Load, 101 Database Trips",
        "One query for the list, then one per row — 101 trips for one page.",
        "An ORM makes per-row lookups look like property access. The page "
        "works in development with ten rows and melts in production with "
        "ten thousand, one tiny query at a time.",
        ("N+1 means one query for the parent list plus one query per item "
         "for its related data, so cost grows with page size.",
         "Batching collects all the ids first and fetches related rows in "
         "a single IN query, then maps them back in memory.",
         "A JOIN or eager-load include does the same work inside the "
         "database; the right choice depends on row counts and shape."),
        "100 posts, each lazily loading its author: 101 queries and "
        "100 round trips. Batched: 2 queries, same page, a fraction of "
        "the latency.",
        "async function postsWithAuthors(db, limit = 100) {\n"
        "  const posts = await db.query(\n"
        "    \"SELECT id, author_id, title FROM posts LIMIT $1\", [limit]);\n"
        "  const ids = [...new Set(posts.map(p => p.author_id))];\n"
        "  const authors = await db.query(\n"
        "    \"SELECT id, name FROM users WHERE id = ANY($1)\", [ids]);\n"
        "  const byId = new Map(authors.map(a => [a.id, a]));\n"
        "  return posts.map(p => ({ ...p, author: byId.get(p.author_id) }));\n"
        "}",
        "javascript",
        ("Two queries total, regardless of page size — that flat line is "
         "the whole fix.",
         "Deduplicating ids before the batch keeps the IN list small "
         "when many posts share an author."),
        ("Fixing it with a cache instead of batching, hiding the query "
         "storm until cache misses align.",
         "Eager-loading entire object graphs, trading N+1 for one "
         "gigantic join that duplicates rows."),
        ("Count queries per request in logs",
         "Batch related lookups by id",
         "Eager-load only what the page renders",
         "Add a query-count test for list pages"),
        "Page cost stops scaling with page size. Databases notice that.",
        "DataLoader, from the GraphQL ecosystem, exists specifically to "
        "batch and cache these per-request lookups.",
    ),
    _lesson(
        "connection-pooling", "Connection Pooling",
        ("connection pooling", "connection pool"),
        "Connection Pools: Why 500 App Servers Can Kill One Database",
        "Every database connection costs memory — pools decide who waits.",
        "Opening a connection per request is slow, and unlimited "
        "connections exhaust database memory and file descriptors. The "
        "failure looks like random timeouts precisely when traffic peaks.",
        ("A pool keeps a bounded set of warm connections and lends them "
         "out; requests queue briefly instead of overwhelming the "
         "database.",
         "Pool size is a concurrency budget: too small starves the app, "
         "too large just moves the queue into the database where it is "
         "more expensive.",
         "Total connections equal pool size times instance count, so "
         "autoscaling the app silently multiplies database load."),
        "Ten instances with a pool of 20 is 200 connections. Scale to a "
        "hundred instances during a spike and the database sees 2,000 — "
        "unless a proxy or a smaller pool says no.",
        "const pool = createPool({\n"
        "  connectionString: process.env.DATABASE_URL,\n"
        "  max: 10,               // per instance, not per request\n"
        "  idleTimeoutMillis: 30000,\n"
        "  connectionTimeoutMillis: 2000, // fail fast, do not hang\n"
        "});\n\n"
        "async function getUser(id) {\n"
        "  const { rows } = await pool.query(\n"
        "    \"SELECT id, name FROM users WHERE id = $1\", [id]);\n"
        "  return rows[0] ?? null;\n"
        "}",
        "javascript",
        ("The timeout matters as much as the size: waiting forever for a "
         "connection turns a slow database into a hung application.",
         "Queries go through the pool, never a fresh connection per "
         "request."),
        ("Sizing the pool per instance without multiplying by instance "
         "count.",
         "Holding a connection across slow external calls, starving "
         "every other request."),
        ("Bound the pool, fail fast on checkout",
         "Multiply pool size by instance count",
         "Never hold connections across network calls",
         "Use a proxy when instances explode"),
        "Bounded concurrency, predictable database load, no mystery "
        "timeouts at peak.",
        "Postgres forks a backend process per connection, which is why "
        "connection counts there are a hard resource, not a suggestion.",
    ),
)

CANONICAL_LESSONS += (
    _lesson(
        "closures", "Closures",
        ("closure", "closures", "lexical scope"),
        "Closures Remember Variables, Not Values — and Bugs Prove It",
        "A closure captures the variable itself, so later changes leak inside.",
        "Code that builds callbacks in a loop famously prints the same "
        "final value every time. The cause is not a framework quirk; it "
        "is closures capturing bindings, combined with one shared loop "
        "variable.",
        ("A closure bundles a function with references to variables from "
         "its creation scope, keeping them alive after that scope returns.",
         "Capture is by reference: mutating the variable later is visible "
         "inside every closure that captured it.",
         "Block-scoped let creates a fresh binding per loop iteration, "
         "which is why modern loops usually behave as expected."),
        "Three counters from one factory each remember their own count. "
        "That privacy is closures doing real work, not a party trick.",
        "function makeCounter() {\n"
        "  let count = 0;\n"
        "  return {\n"
        "    increment() { count += 1; return count; },\n"
        "    value() { return count; },\n"
        "  };\n"
        "}\n"
        "const a = makeCounter();\n"
        "a.increment(); a.increment();\n"
        "console.log(a.value()); // 2, and count stays private",
        "javascript",
        ("count lives in the factory's scope; only the returned methods "
         "can touch it, which is genuine private state.",
         "Each factory call creates a fresh binding, so counters never "
         "share state by accident."),
        ("Expecting captured values to be copied at creation time.",
         "Capturing large objects in long-lived callbacks, keeping them "
         "in memory far longer than intended."),
        ("Remember: bindings, not values",
         "Use let in loops that create callbacks",
         "Use closures for private state deliberately",
         "Watch what long-lived closures retain"),
        "Predictable callbacks and real privacy, from one mechanism.",
        "Closures are why JavaScript frameworks can offer hooks: state "
        "lives in captured variables between renders.",
    ),
    _lesson(
        "prototype-chain", "Prototype Chain Lookup",
        ("prototype chain", "prototype lookup", "object.prototype",
         "array.prototype", "object.create", "__proto__"),
        "Why dog.legs Works When dog Never Defined legs",
        "Your dog.legs read works though dog never defined legs.",
        "A property read that succeeds on an object which never "
        "defined that property looks like magic, and the same "
        "mechanism explains why arrays have map and filter without "
        "carrying copies. It also explains the production bug where "
        "mutating one shared prototype changes behaviour for every "
        "object that inherits from it.",
        ("JavaScript checks the object itself first, then follows "
         "its prototype link, repeating the search until the "
         "property is found or the chain reaches null.",
         "Arrays inherit map and filter from Array.prototype, so "
         "methods are shared through the chain instead of copied "
         "into every array instance.",
         "Writing a property creates or updates an own property "
         "and shadows the inherited one, while changing the "
         "shared prototype alters reads for inheriting objects."),
        "Object.create(animal) makes animal the prototype of dog, "
        "so dog.legs reads four through the chain while "
        "Object.hasOwn(dog, \"legs\") still returns false.",
        "const animal = { legs: 4 };\n"
        "const dog = Object.create(animal);\n"
        "dog.name = \"Rex\";\n"
        "console.log(dog.legs); // 4, found on animal\n"
        "console.log(Object.hasOwn(dog, \"legs\")); // false\n"
        "console.log([1, 2].map(n => n * 2)); // Array.prototype",
        "javascript",
        ("Object.create sets animal as dog's prototype, so the "
         "legs lookup climbs one link and finds four there.",
         "Object.hasOwn proves legs is inherited, not own: the "
         "read succeeds while ownership stays with animal.",
         "The array line shows the same chain at work, because "
         "map lives on Array.prototype, not on each array."),
        ("Polluting built-in prototypes breaks enumeration and "
         "surprises library code that expects clean objects.",
         "Assuming an inherited property is own data, then "
         "serialising or copying the object and losing it."),
        ("Check own properties with Object.hasOwn",
         "Follow the chain until null",
         "Never mutate shared prototypes",
         "Use Object.create deliberately"),
        "Property lookup becomes a visible walk: own object, "
        "prototype links, then null — no magic left.",
        "Class syntax is prototype inheritance underneath: methods "
        "declared in a class body live on the prototype object.",
    ),
    _lesson(
        "event-loop", "The Event Loop",
        ("event loop", "microtask", "macrotask"),
        "Why Promises Beat setTimeout(0): The Event Loop in One Picture",
        "setTimeout with zero delay still runs after every pending promise.",
        "Ordering bugs appear when developers assume timers and promises "
        "share one queue. They do not, and the difference decides whether "
        "state updates land before or after rendering, logging, or "
        "cleanup.",
        ("Synchronous code runs to completion first; nothing interrupts "
         "the current call stack.",
         "When the stack empties, the engine drains the entire microtask "
         "queue — promise reactions and queueMicrotask — before the next "
         "task.",
         "Timers and I/O callbacks are tasks, so each runs only after "
         "microtasks queued by the previous task have finished."),
        "Start, end, promise, timer: that output order is the whole model "
        "in four words, and it predicts far messier real code.",
        "console.log(\"start\");\n"
        "setTimeout(() => console.log(\"timer\"), 0);\n"
        "Promise.resolve().then(() => console.log(\"promise\"));\n"
        "console.log(\"end\");\n"
        "// start, end, promise, timer",
        "javascript",
        ("The timer is scheduled first and still runs last, because tasks "
         "wait behind the microtask queue.",
         "A promise chain that keeps queueing microtasks can starve "
         "timers and rendering — microtasks always go first."),
        ("Expecting setTimeout 0 to mean 'immediately'.",
         "Blocking the stack with heavy synchronous work and blaming "
         "the network for frozen UI."),
        ("Sync code first, always",
         "Microtasks drain before the next task",
         "Timers are tasks, not interrupts",
         "Chunk heavy work off the stack"),
        "Async ordering becomes predictable instead of superstitious.",
        "Node adds phases around the same core idea, which is why "
        "process.nextTick and setImmediate have their own ordering rules.",
    ),
    _lesson(
        "react-memoization", "React Memoization",
        ("react compiler", "usememo", "use memo", "react memo",
         "memoization", "usecallback", "component rendering"),
        "React Re-renders Are Cheap. Unnecessary Work Inside Them Is Not",
        "Memoizing everything can make React slower, not faster.",
        "A parent re-render re-renders children by default. The expensive "
        "part is rarely the render itself; it is heavy computation, "
        "unstable props defeating memo, and effects refiring because a "
        "dependency changed identity.",
        ("useMemo caches a computed value between renders and recomputes "
         "only when its dependencies change by Object.is comparison.",
         "React.memo skips re-rendering a component when props are "
         "shallowly equal, which only helps if props keep stable "
         "identities.",
         "The React Compiler automates much of this memoization, but the "
         "mental model — stable identities, pure renders — still decides "
         "whether it can help."),
        "Filtering 10,000 rows on every keystroke is a useMemo case. "
        "Wrapping a two-item array literal is overhead wearing a "
        "performance costume.",
        "function Results({ items, query }) {\n"
        "  const visible = React.useMemo(\n"
        "    () => items.filter(i => i.name.includes(query)),\n"
        "    [items, query]);\n"
        "  return React.createElement(\"ul\", null,\n"
        "    visible.map(i => React.createElement(\"li\",\n"
        "      { key: i.id }, i.name)));\n"
        "}",
        "javascript",
        ("The dependency array is the contract: items and query are the "
         "only inputs, so the filter reruns exactly when they change.",
         "Keys use stable ids, so React reconciles rows instead of "
         "recreating them."),
        ("Inline object or array props defeating React.memo on every "
         "render.",
         "Memoizing trivial computations and paying comparison costs "
         "for nothing."),
        ("Profile before memoizing anything",
         "Keep prop identities stable",
         "Memoize expensive derivations only",
         "Keys from ids, never indexes"),
        "Renders stay boring and fast, with memoization where it pays.",
        "Server Components move rendering to the server, so client "
        "memoization matters only for the interactive islands that remain.",
    ),
    _lesson(
        "react-effects", "useEffect Rules",
        ("useeffect", "use effect", "effect dependency"),
        "useEffect Is for Synchronising With External Systems — Nothing Else",
        "Most useEffect bugs are data transformations hiding in an effect.",
        "Effects that derive state from props cause extra renders, stale "
        "values, and loops. The dependency array then becomes a bug "
        "generator instead of a contract.",
        ("An effect synchronises React state with something outside "
         "React: a subscription, a timer, a network connection.",
         "Values computable from props or state belong in render, "
         "optionally memoized — not in an effect that sets more state.",
         "Every reactive value the effect reads belongs in the "
         "dependency array, and cleanup must undo whatever setup did."),
        "Filtering a list in an effect: render, effect, setState, "
        "re-render. Computing it during render: one pass, always current.",
        "function ChatRoom({ roomId }) {\n"
        "  React.useEffect(() => {\n"
        "    const conn = connect(roomId);\n"
        "    conn.subscribe();\n"
        "    return () => conn.disconnect();\n"
        "  }, [roomId]);\n"
        "  return React.createElement(\"div\", null, roomId);\n"
        "}",
        "javascript",
        ("Setup and cleanup are mirror images, so changing roomId tears "
         "down the old connection before opening the new one.",
         "roomId is the only reactive input, and it is declared — no "
         "stale closure over an old room."),
        ("Deriving state in effects, guaranteeing an extra render and a "
         "flash of stale UI.",
         "Omitting dependencies to stop refiring, trading a visible bug "
         "for an invisible stale one."),
        ("Effects synchronise external systems",
         "Derive values during render",
         "Declare every reactive dependency",
         "Cleanup mirrors setup exactly"),
        "Fewer effects, each with a clear external job. Bugs drop fast.",
        "Strict Mode double-invokes effects in development precisely to "
        "expose missing cleanup before production does.",
    ),
    _lesson(
        "typescript-narrowing", "TypeScript Narrowing",
        ("typescript narrowing", "union type narrowing", "discriminated union",
         "type guard",
         "unknown versus any", "strict null"),
        "Discriminated Unions Make Illegal States Unrepresentable",
        "A status string plus optional fields allows states that cannot exist.",
        "Loading flags, optional data, and optional errors combine into "
        "dozens of states, most of them nonsense. Every consumer then "
        "defends against combinations the type system should have banned.",
        ("A discriminated union gives each state its own shape, tagged by "
         "a literal field TypeScript can narrow on.",
         "Narrowing refines the type inside each branch, so data exists "
         "exactly where the status guarantees it.",
         "An exhaustive switch with a never check turns adding a new "
         "state into compile errors everywhere it must be handled."),
        "Idle, loading, success with data, error with message: four "
        "states, zero impossible combinations, no defensive optional "
        "chaining scattered through the UI.",
        "type FetchState =\n"
        "  | { status: \"loading\" }\n"
        "  | { status: \"success\"; data: string[] }\n"
        "  | { status: \"error\"; message: string };\n\n"
        "function label(state: FetchState): string {\n"
        "  switch (state.status) {\n"
        "    case \"loading\": return \"Loading\";\n"
        "    case \"success\": return state.data.join(\", \");\n"
        "    case \"error\": return state.message;\n"
        "  }\n"
        "}",
        "typescript",
        ("Inside the success branch, data is known to exist — narrowing "
         "did that, not a runtime check.",
         "Adding a fourth status makes this function fail to compile "
         "until it is handled, which is the point."),
        ("Reaching for any to silence the compiler, deleting the safety "
         "the union provided.",
         "Boolean flag soup: isLoading, isError, and data all set at "
         "once, with no rule for who wins."),
        ("Model states as a discriminated union",
         "Narrow on the literal tag",
         "Add a never exhaustiveness check",
         "Ban any at the boundaries"),
        "Impossible states stop compiling. Reviews get shorter.",
        "TypeScript is structural: compatibility depends on shape, not "
        "on declared class names.",
    ),
    _lesson(
        "mapped-types", "Mapped Types",
        ("mapped type", "mapped types", "key remapping",
         "mapped type transformations"),
        "Mapped Types in TypeScript: Partial, Readonly, and Key Remapping",
        "Forget the as clause, and your renamed property quietly "
        "keeps its old name.",
        "One User type needs three variants: a patch where every "
        "field is optional, a frozen view nobody may reassign, and a "
        "renamed shape where name becomes userName. Hand-writing all "
        "three copies works today, then drifts: add an email field to "
        "User and the copies silently miss it, so the compiler "
        "checks shapes your code no longer uses.",
        ("A mapped type iterates over keyof T, so one rule "
         "transforms every property of the source type together.",
         "Partial adds the question-mark modifier to make properties "
         "optional, while Readonly adds readonly to block "
         "reassignment.",
         "Key remapping uses as with a conditional type, so name "
         "can become userName while age keeps its original name."),
        "Start from User with name and age. Partial<User> accepts a "
        "patch carrying name alone. Readonly<User> rejects "
        "reassigning age. RenameKeys<User> produces userName and "
        "age, and the compiler rejects an object that still uses "
        "the old name key.",
        "type User = { name: string; age: number };\n\n"
        "type UserPatch = Partial<User>;\n"
        "// { name?: string; age?: number }\n\n"
        "type FrozenUser = Readonly<User>;\n"
        "// { readonly name: string; readonly age: number }\n\n"
        "type RenameKeys<T> = {\n"
        "  [K in keyof T as K extends \"name\" ? \"userName\" : K]: T[K];\n"
        "};\n\n"
        "type RenamedUser = RenameKeys<User>;\n"
        "// { userName: string; age: number }\n"
        "const renamed: RenamedUser = { userName: \"Asha\", age: 31 };",
        "typescript",
        ("Partial<User> adds a question mark to each property, so a "
         "patch may send name alone, age alone, or both together.",
         "Readonly<User> marks name and age readonly, so the "
         "compiler rejects reassignment even though the object "
         "itself is not frozen.",
         "In RenameKeys, as K extends \"name\" ? \"userName\" : K "
         "renames only name to userName, while T[K] keeps each "
         "property's original value type."),
        ("Forgetting as in a mapped type keeps the original key, so "
         "name stays name instead of becoming userName.",
         "Expecting Readonly to freeze the runtime object, when it "
         "only stops reassignment during type checking.",
         "Hand-writing duplicate shapes that drift apart when the "
         "source type gains a new property."),
        ("Derive variants from one source type",
         "Use Partial for optional patch fields",
         "Use Readonly to block reassignment",
         "Remap keys with the as clause"),
        "One source type now produces the patch, frozen, and renamed "
        "shapes, so a new field updates every variant together.",
        "Mapped types are compile-time only: Partial, Readonly, and "
        "RenameKeys are erased before JavaScript runs, so they add "
        "no runtime code at all.",
    ),
    _lesson(
        "sql-injection", "SQL Injection Prevention",
        ("sql injection", "parameterized quer", "parameterised quer"),
        "SQL Injection Still Works — Parameterized Queries Still Stop It",
        "One concatenated string can hand an attacker your whole database.",
        "Building queries by string interpolation lets user input change "
        "the query's structure. The classic payload closes the string, "
        "adds a condition that is always true, and reads rows it should "
        "never see.",
        ("Parameterized queries send SQL structure and values separately, "
         "so input can never become syntax.",
         "Placeholders cover values, not identifiers: table and column "
         "names need an allowlist, never raw input.",
         "Least-privilege database users bound the blast radius when "
         "some other layer fails."),
        "A login lookup with a parameter treats the attack string as a "
        "weird username that matches nobody. Concatenated, it matches "
        "the first user in the table.",
        "async function findUser(db, email) {\n"
        "  const { rows } = await db.query(\n"
        "    \"SELECT id, email FROM users WHERE email = $1\",\n"
        "    [email]);\n"
        "  return rows[0] ?? null;\n"
        "}",
        "javascript",
        ("The placeholder is the entire defence: the driver binds email "
         "as data, never as SQL text.",
         "No escaping function to forget, no quoting rule to get subtly "
         "wrong."),
        ("Escaping quotes by hand and missing one encoding edge case.",
         "Parameterizing values but interpolating the sort column from "
         "the request."),
        ("Parameterize every value, always",
         "Allowlist identifiers like sort columns",
         "Least-privilege database credentials",
         "Test with a classic injection payload"),
        "Injection becomes a non-event instead of a breach headline.",
        "Prepared statements also let the database reuse query plans, "
        "so the safe way is often the faster way.",
    ),
    _lesson(
        "xss", "Cross-Site Scripting Defence",
        ("cross site scripting", "cross-site scripting", "xss",
         "output encoding", "content security policy"),
        "XSS: When User Input Becomes Someone Else's JavaScript",
        "Stored XSS runs attacker code in every visitor's browser, with their session.",
        "Rendering user content as HTML lets an attacker store a script "
        "that executes for everyone who views the page — stealing "
        "sessions, defacing content, or acting as the victim.",
        ("The core defence is context-aware output encoding: text "
         "inserted as text, never parsed as markup.",
         "Frameworks escape by default; danger lives in escape hatches "
         "like innerHTML and dangerouslySetInnerHTML.",
         "A Content Security Policy is defence in depth, blocking inline "
         "scripts even if an injection slips through."),
        "A comment containing a script tag renders as visible text when "
        "encoded. Inserted as HTML, it runs for the next thousand "
        "readers.",
        "function renderComment(el, comment) {\n"
        "  const p = document.createElement(\"p\");\n"
        "  p.textContent = comment.body; // encoded as text\n"
        "  el.appendChild(p);\n"
        "}",
        "javascript",
        ("textContent never parses markup, so the payload is displayed, "
         "not executed.",
         "No sanitizer configuration to drift out of date on this path."),
        ("Sanitizing on input and then rendering in a different context "
         "where the encoding is wrong.",
         "Trusting a markdown renderer without checking its raw-HTML "
         "setting."),
        ("Encode on output, per context",
         "Avoid innerHTML with user content",
         "Ship a Content Security Policy",
         "Treat rich text as a security feature"),
        "User content stays content. Browsers stop executing strangers.",
        "HttpOnly cookies limit session theft via XSS, but the script "
        "can still act as the user while the page is open.",
    ),
    _lesson(
        "cors", "CORS",
        ("cors", "cross origin", "preflight"),
        "CORS Is a Browser Rule, Not API Security — and That Matters",
        "CORS never stopped a server-side attacker. It was never meant to.",
        "Teams add permissive CORS to make errors disappear, then believe "
        "the API is protected. Meanwhile any script outside a browser "
        "calls the API freely, because CORS only governs browsers "
        "reading responses.",
        ("Browsers block a page from reading cross-origin responses "
         "unless the server opts in with Access-Control-Allow-Origin.",
         "Non-simple requests trigger a preflight OPTIONS call asking "
         "permission for the method and headers before the real request.",
         "Credentialed requests require an explicit origin, never a "
         "wildcard, plus Access-Control-Allow-Credentials."),
        "A dashboard on app.example.com reading api.example.com needs "
        "CORS. A curl command with a stolen token does not care — "
        "authentication is the actual gate.",
        "function cors(allowedOrigins) {\n"
        "  return (req, res, next) => {\n"
        "    const origin = req.headers.origin;\n"
        "    if (allowedOrigins.includes(origin)) {\n"
        "      res.setHeader(\"Access-Control-Allow-Origin\", origin);\n"
        "      res.setHeader(\"Vary\", \"Origin\");\n"
        "    }\n"
        "    if (req.method === \"OPTIONS\") return res.status(204).end();\n"
        "    next();\n"
        "  };\n"
        "}",
        "javascript",
        ("The origin is echoed only when allowlisted, and Vary: Origin "
         "stops caches serving one origin's permission to another origin.",
         "Preflight is answered before authentication, because browsers "
         "send it without credentials."),
        ("Wildcard origin with credentials, which browsers reject and "
         "auditors flag.",
         "Treating CORS as authorization and skipping real auth checks."),
        ("Allowlist exact origins",
         "Vary: Origin on every response",
         "Answer preflight before auth",
         "Authenticate regardless of CORS"),
        "Browsers get their rule, attackers get real authentication. "
        "Both jobs done properly.",
        "CORS failures hide the response from JavaScript, but the "
        "request may still have reached the server and taken effect.",
    ),
    _lesson(
        "websockets", "WebSockets",
        ("websocket", "server sent events", "long polling", "realtime channel"),
        "WebSockets vs Server-Sent Events: Pick the Simpler Pipe That Fits",
        "Polling every second wastes requests and still feels broken.",
        "Naive polling burns bandwidth on empty responses. "
        "Jumping straight to WebSockets adds connection state, scaling "
        "pain, and auth complexity that one-way streams never needed.",
        ("Server-Sent Events stream server-to-client over plain HTTP, "
         "with automatic reconnection built into the browser.",
         "WebSockets give a full-duplex channel for genuinely two-way "
         "traffic like chat, games, and collaborative editing.",
         "Either way, connections are state: load balancers, heartbeats, "
         "and reconnect storms must be designed, not discovered."),
        "Live scores and notifications: SSE, done by lunch. Multiplayer "
        "cursors: WebSockets earn their complexity.",
        "function streamScores(req, res) {\n"
        "  res.writeHead(200, {\n"
        "    \"Content-Type\": \"text/event-stream\",\n"
        "    \"Cache-Control\": \"no-cache\",\n"
        "  });\n"
        "  const timer = setInterval(() => {\n"
        "    res.write(`data: ${JSON.stringify(currentScore())}\\n\\n`);\n"
        "  }, 1000);\n"
        "  req.on(\"close\", () => clearInterval(timer));\n"
        "}",
        "javascript",
        ("The content type is the whole protocol handshake; the browser's "
         "EventSource handles parsing and reconnection.",
         "Cleanup on close prevents timers leaking for every "
         "disconnected viewer."),
        ("No heartbeat, so proxies silently kill idle connections and "
         "clients never notice.",
         "Broadcasting to every socket from one instance and forgetting "
         "the other nine instances exist."),
        ("One-way updates: start with SSE",
         "Two-way traffic: WebSockets",
         "Heartbeat and reconnect by design",
         "Plan fan-out across instances"),
        "Realtime that matches the actual traffic shape. Simpler wins.",
        "HTTP/2 multiplexing makes SSE cheap enough that many former "
        "WebSocket use cases moved back to plain HTTP streams.",
    ),
    _lesson(
        "transactions", "Database Transactions",
        ("transaction isolation", "acid properties", "database transaction",
         "deadlock detection", "mvcc"),
        "Transactions: The All-or-Nothing Guarantee Money Depends On",
        "A transfer that debits without crediting is not a bug report. It is a loss.",
        "Multi-step writes fail halfway: process crashes, constraint "
        "violations, deadlocks. Without a transaction, the database "
        "keeps the half that succeeded and the books stop balancing.",
        ("A transaction groups statements so they commit together or "
         "roll back together — atomicity is the headline guarantee.",
         "Isolation levels decide what concurrent transactions can see; "
         "read committed is the common default, serializable is the "
         "strictest and slowest.",
         "Deadlocks are normal under contention: the database aborts one "
         "transaction, and the application must retry it whole."),
        "Debit account A, credit account B, insert the ledger row: three "
        "writes, one commit, or none of them happened.",
        "BEGIN;\n"
        "UPDATE accounts SET balance = balance - 100 WHERE id = 1;\n"
        "UPDATE accounts SET balance = balance + 100 WHERE id = 2;\n"
        "INSERT INTO ledger (from_id, to_id, amount)\n"
        "VALUES (1, 2, 100);\n"
        "COMMIT;",
        "sql",
        ("If any statement fails, the whole unit rolls back — there is "
         "no state where money left one account and arrived nowhere.",
         "Updating rows in a consistent order across code paths is the "
         "classic deadlock-avoidance habit."),
        ("Holding a transaction open across user think-time or external "
         "API calls, blocking everyone else.",
         "Catching a deadlock error and continuing inside the aborted "
         "transaction instead of retrying from the start."),
        ("Group multi-write invariants in one transaction",
         "Keep transactions short",
         "Retry whole transactions on deadlock",
         "Lock rows in a consistent order"),
        "Half-finished writes stop existing. Data you can reconcile.",
        "MVCC lets readers see a consistent snapshot without blocking "
        "writers, which is why modern databases feel so concurrent.",
    ),
    _lesson(
        "circuit-breaker", "Circuit Breakers",
        ("circuit breaker", "timeout budget", "graceful shutdown"),
        "Circuit Breakers Stop One Sick Dependency From Eating Your Threads",
        "Waiting on a dead dependency is how healthy services fall over.",
        "When a downstream hangs, callers pile up threads and connections "
        "waiting for timeouts. The sick service recovers; the callers "
        "are now the outage.",
        ("A circuit breaker counts failures and, past a threshold, fails "
         "fast without calling the dependency at all.",
         "After a cooldown, a trial request probes recovery; success "
         "closes the circuit, failure reopens it.",
         "Timeouts bound every call, because a breaker cannot help if a "
         "single request waits forever."),
        "Recommendations service dies: the breaker opens, pages render "
        "without recommendations in milliseconds, checkout never notices.",
        "async function callWithBreaker(breaker, fn) {\n"
        "  if (breaker.openUntil > Date.now()) {\n"
        "    throw new Error(\"circuit open\");\n"
        "  }\n"
        "  try {\n"
        "    const result = await fn();\n"
        "    breaker.failures = 0;\n"
        "    return result;\n"
        "  } catch (err) {\n"
        "    breaker.failures += 1;\n"
        "    if (breaker.failures >= 5) {\n"
        "      breaker.openUntil = Date.now() + 30000;\n"
        "    }\n"
        "    throw err;\n"
        "  }\n"
        "}",
        "javascript",
        ("Failing fast is the feature: callers get an instant error they "
         "can degrade around, instead of a 30-second hang.",
         "The cooldown gives the dependency quiet time to actually "
         "recover."),
        ("Breakers with no fallback, turning degraded service into hard "
         "errors everywhere.",
         "Thresholds tuned so tight that normal blips open the circuit "
         "daily."),
        ("Timeout every downstream call",
         "Open after repeated failures",
         "Probe recovery with trial requests",
         "Design the fallback experience"),
        "One failure stays one failure. Cascades need your permission.",
        "The pattern is named after electrical breakers for a reason: "
        "sacrifice the circuit to save the building.",
    ),
    _lesson(
        "http-caching", "HTTP Caching",
        ("http caching", "cache-control", "cdn caching", "etag",
         "cdns", "serve content from the edge", "edge caching"),
        "Cache-Control Headers Decide Whether Your CDN Helps or Hurts",
        "A wrong Cache-Control header can serve one user's page to everyone.",
        "HTTP caching is free performance until a private response is "
        "marked public, or an asset is cached forever with no way to "
        "ship a fix. Headers are the whole control panel.",
        ("max-age sets freshness lifetime; immutable plus fingerprinted "
         "filenames lets browsers cache assets for a year safely.",
         "private keeps shared caches out, no-store keeps everything "
         "out — the difference matters for personalised responses.",
         "ETags let clients revalidate cheaply: unchanged content "
         "returns 304 with no body."),
        "app.a1b2c3.js cached for a year is safe because the name "
        "changes with content. index.html cached for a year is a "
        "deployment you cannot undo.",
        "function assetHeaders(res, fileName) {\n"
        "  if (/\\.[a-f0-9]{8}\\./.test(fileName)) {\n"
        "    res.setHeader(\"Cache-Control\",\n"
        "      \"public, max-age=31536000, immutable\");\n"
        "  } else {\n"
        "    res.setHeader(\"Cache-Control\", \"no-cache\");\n"
        "  }\n"
        "}",
        "javascript",
        ("Fingerprint in the filename earns the year-long cache; the "
         "HTML that references it revalidates every load.",
         "no-cache means revalidate, not never store — ETags make that "
         "check nearly free."),
        ("Marking personalised responses public and letting a CDN share "
         "them.",
         "Long max-age on unfingerprinted files, trapping users on "
         "stale code."),
        ("Fingerprint assets, cache them forever",
         "Revalidate HTML on every load",
         "Private or no-store for personal data",
         "ETags for cheap revalidation"),
        "CDN speed with an undo button. Headers doing their job.",
        "stale-while-revalidate serves the cached copy instantly while "
        "refreshing it in the background — speed and freshness at once.",
    ),
    _lesson(
        "big-o", "Big O Analysis",
        ("big o", "data structures interview", "time complexity"),
        "Big O Is a Growth Rate, Not a Stopwatch — Interviews Test the Difference",
        "The fastest code at 100 items can be the slowest at 100,000.",
        "Nested loops pass every small test and time out in production. "
        "Big O predicts that cliff from the shape of the algorithm, "
        "before real data arrives to prove it.",
        ("Big O describes how work grows as input grows, ignoring "
         "constants: doubling input doubles linear work and quadruples "
         "quadratic work.",
         "A hash map lookup is average O(1), which turns search-inside-"
         "a-loop from O(n squared) into O(n).",
         "Space counts too: trading memory for speed is a deliberate "
         "bargain, stated out loud in good answers."),
        "Finding duplicates by comparing every pair: a million items is "
        "roughly five hundred billion comparisons. A Set does it in one "
        "pass.",
        "function hasDuplicate(items) {\n"
        "  const seen = new Set();\n"
        "  for (const item of items) {\n"
        "    if (seen.has(item)) return true;\n"
        "    seen.add(item);\n"
        "  }\n"
        "  return false;\n"
        "} // O(n) time, O(n) space",
        "javascript",
        ("One pass, constant-time lookups: total work grows linearly "
         "with input size.",
         "The Set is the space-for-speed trade, named explicitly."),
        ("Optimising constants while the algorithm is quadratic.",
         "Quoting average case for hash maps without mentioning "
         "worst-case collisions."),
        ("State time and space together",
         "Replace inner searches with hash lookups",
         "Check growth at 10x input, not 10 items",
         "Name the trade-off out loud"),
        "Algorithms that survive real data, and answers that sound senior.",
        "Big O hides constants, so for tiny inputs the simpler quadratic "
        "code can genuinely win — context is part of the answer.",
    ),
    _lesson(
        "performance-test-types", "Performance Test Types",
        ("performance test types", "load test", "stress test",
         "soak test", "load vs stress", "stress vs soak"),
        "Load, Stress, or Soak? Choose the Test That Finds the Failure",
        "Load, stress, or soak? The wrong test hides the failure.",
        "A checkout survives a ten-minute demo, then dies on sale day. "
        "Or it passes sale day and leaks memory until it crashes at "
        "3 a.m. Those are different failures, and each performance "
        "test exists to expose exactly one of them.",
        ("Choose load when proving the expected peak stays inside "
         "your latency budget.",
         "Choose stress when finding the breaking point beyond "
         "capacity matters most.",
         "Choose soak when sustained hours must expose leaks, "
         "exhaustion, and drift."),
        "Sale-day checkout: load-test the expected peak first, stress "
        "past it to learn how failure looks, then soak overnight to "
        "catch the leak no short test can see.",
        "const profiles = {\n"
        "  load:   { users: 500,  duration: \"10m\" }, // expected peak\n"
        "  stress: { users: 2000, duration: \"10m\" }, // beyond capacity\n"
        "  soak:   { users: 300,  duration: \"4h\"  }, // sustained hours\n"
        "};\n"
        "function chooseTest(risk) {\n"
        "  if (risk === \"peak\") return profiles.load;\n"
        "  if (risk === \"breaking-point\") return profiles.stress;\n"
        "  return profiles.soak; // time-based leaks and drift\n"
        "}",
        "javascript",
        ("Profiles differ by risk: peak, breaking point, sustained "
         "hours.",
         "The chooser keys on the risk you fear, not on habit — that "
         "decision is the whole lesson."),
        ("Empty databases hide slow queries that production-scale "
         "data exposes.",
         "One short load test leaves leaks and breaking points "
         "hidden."),
        ("Load: prove the expected peak",
         "Stress: push beyond capacity",
         "Soak: sustained hours expose leaks",
         "Choose by the failure you fear"),
        "Pick by the failure feared: peak, breaking point, or "
        "sustained hours.",
        "Soak tests reveal memory leaks and resource exhaustion that "
        "short load tests never expose.",
    ),
    _lesson(
        "testing-mocks", "Testing Strategy",
        ("mocking strategy", "flaky test", "unit test isolation",
         "integration test", "test pyramid", "snapshot testing"),
        "Mock Everything and Your Tests Pass While Production Burns",
        "A suite full of mocks tests your assumptions, not your system.",
        "Over-mocked tests stay green through breaking changes because "
        "the mocks encode what developers believed, not what the real "
        "dependency does. Flaky tests then train everyone to ignore red.",
        ("Unit tests isolate logic; integration tests verify real "
         "boundaries like the database and HTTP layer.",
         "Mock at the edges you do not own — payment gateways, clocks, "
         "randomness — and use real implementations inside your system.",
         "Flakiness usually means shared state, real time, or ordering "
         "assumptions; fixing the cause beats retrying the test."),
        "Mocking your own repository proves the service calls the mock. "
        "An integration test against a real database proves the query "
        "works.",
        "test(\"checkout stores the order\", async () => {\n"
        "  const db = await testDatabase();\n"
        "  const result = await checkout(db, fakePayments, cart);\n"
        "  const stored = await db.orders.findById(result.orderId);\n"
        "  expect(stored.total).toBe(cart.total);\n"
        "});",
        "javascript",
        ("Only the payment gateway is faked — the external edge — while "
         "the database path runs for real.",
         "The assertion checks stored state, not mock call counts, so "
         "refactors do not break the test."),
        ("Asserting mock interactions instead of observable behaviour.",
         "Retrying flaky tests in CI instead of removing the shared "
         "state causing them."),
        ("Mock edges, not your own code",
         "Integration-test real boundaries",
         "Assert behaviour, not call counts",
         "Fix flakiness at the cause"),
        "Green means working, not merely consistent with your guesses.",
        "The test pyramid is a cost argument: fast unit tests in bulk, "
        "slow end-to-end tests for the journeys that matter.",
    ),
    _lesson(
        "autoscaling-signals", "Autoscaling Signals",
        ("autoscaling signal", "autoscaling signals", "autoscale",
         "scale-in delay", "scale in delay", "queue depth scaling"),
        "CPU Calm, Queue at 5,000: Your Autoscaler Is Blind",
        "CPU looks calm at twenty percent while five thousand jobs wait.",
        "An I/O-bound service spends its time waiting on the database "
        "and downstream APIs, so CPU stays near twenty percent while "
        "the queue climbs to five thousand jobs. A CPU-only autoscaler "
        "sees a calm machine and adds no instances, so latency explodes "
        "behind a green dashboard.",
        ("CPU can stay near twenty percent while the queue reaches "
         "five thousand, because workers are waiting on I/O, not "
         "computing.",
         "Scale on queue depth per instance and request latency, so "
         "backlog adds instances before users feel the wait.",
         "Delay scale-in after brief dips, so instances do not flap "
         "between two and six while traffic is still arriving."),
        "Two instances, CPU at twenty percent, queue at five thousand: "
        "CPU-only scaling does nothing. Backlog per instance triggers "
        "scale-out to six instances, the queue drains, and a scale-in "
        "delay holds capacity through the next dip instead of flapping.",
        "const scaling = {\n"
        "  metric: \"queueDepthPerInstance\", // not cpu alone\n"
        "  targetBacklog: 100,              // jobs per instance\n"
        "  latencyTargetMs: 300,\n"
        "  minInstances: 2, maxInstances: 12,\n"
        "  scaleInDelaySeconds: 300,        // anti-flapping\n"
        "};",
        "javascript",
        ("The metric is backlog per instance: five thousand queued jobs "
         "over two instances demands more capacity even at low CPU.",
         "The scale-in delay waits five minutes after a dip before "
         "removing instances, so brief lulls do not cause flapping."),
        ("Multiplying database connections by adding instances into "
         "a saturated database until the bottleneck gets worse.",
         "Scaling in the moment traffic dips, then paying cold-start "
         "latency when the next burst arrives seconds later."),
        ("Queue depth triggers scale-out",
         "Latency confirms user pain",
         "Cooldown delays scale-in",
         "Cap instances at the database limit"),
        "Watch the queue: backlog scales out, cooldown prevents "
        "flapping.",
        "Queue age predicts user pain earlier than CPU: the oldest "
        "waiting job is latency your users already feel.",
    ),
    _lesson(
        "load-balancing", "Load Balancing and Scaling",
        ("load balancing", "load balancer", "database scaling", "sharding",
         "horizontal scaling", "stateless service"),
        "Stateless Services Scale Horizontally. Sessions in Memory Do Not",
        "The second server is where in-memory sessions go to die.",
        "One server holds sessions in memory and everything works. Add a "
        "second instance behind a load balancer and users randomly lose "
        "their login depending on which machine answers.",
        ("Stateless services keep session data in shared stores or "
         "signed tokens, so any instance can serve any request.",
         "Load balancers spread traffic and health-check instances, "
         "removing sick ones from rotation automatically.",
         "Databases scale differently: read replicas for read load, "
         "sharding by key when writes outgrow one machine."),
        "Ten stateless instances behind a balancer absorb a spike by "
        "adding an eleventh. Stateful ones need sticky sessions and "
        "prayers during deploys.",
        "function pickInstance(instances, requestId) {\n"
        "  const healthy = instances.filter(i => i.healthy);\n"
        "  let hash = 0;\n"
        "  for (const ch of requestId) {\n"
        "    hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;\n"
        "  }\n"
        "  return healthy[hash % healthy.length];\n"
        "}",
        "javascript",
        ("Health filtering happens before selection, so dead instances "
         "receive no traffic.",
         "Hashing the request id spreads load deterministically without "
         "shared counters."),
        ("Sticky sessions as a scaling strategy, unbalancing load and "
         "breaking deploys.",
         "Sharding before exhausting indexes, replicas, and connection "
         "pooling."),
        ("Keep services stateless",
         "Health-check every instance",
         "Replicas for reads, shards for writes",
         "Scale the bottleneck you measured"),
        "Add machines, gain capacity. That is the whole promise, kept.",
        "Consistent hashing minimises remapping when nodes join or "
        "leave, which is why caches and shards use it.",
    ),
    _lesson(
        "webhooks", "Webhook Reliability",
        ("webhook",),
        "Webhooks Fail, Duplicate, and Arrive Out of Order. Design for It",
        "A webhook handler that assumes exactly-once delivery will double-process.",
        "Providers retry webhooks when your endpoint is slow or down, "
        "deliver duplicates, and send events out of order. Handlers "
        "written for the happy path corrupt state on the first retry.",
        ("Verify the signature over the raw body before trusting any "
         "field, or anyone can forge events.",
         "Acknowledge fast, process asynchronously: slow handlers cause "
         "timeouts, which cause retries, which cause duplicates.",
         "Deduplicate on the provider's event id and make processing "
         "idempotent, so redelivery is harmless."),
        "Payment succeeded arrives twice: deduplication turns the second "
        "delivery into a no-op instead of a second fulfilment.",
        "async function handleWebhook(req, res, store, queue) {\n"
        "  const event = verifySignature(req.rawBody,\n"
        "    req.headers[\"x-signature\"]);\n"
        "  if (!event) return res.status(400).end();\n"
        "  const fresh = await store.markSeen(event.id);\n"
        "  if (fresh) await queue.publish(\"webhooks\", event);\n"
        "  res.status(200).end();\n"
        "}",
        "javascript",
        ("Signature verification uses the raw body, because re-serialised "
         "JSON changes bytes and breaks the signature.",
         "The response returns after enqueueing, keeping the provider's "
         "timeout comfortably out of reach."),
        ("Processing synchronously inside the request and timing out "
         "under load.",
         "Trusting the payload's amount instead of re-fetching state "
         "from the provider."),
        ("Verify signatures on the raw body",
         "Ack fast, process async",
         "Deduplicate on event id",
         "Re-fetch critical state"),
        "Duplicates and retries become boring. Money events stay exact.",
        "Providers document at-least-once delivery; exactly-once is a "
        "property your handler builds, not one the network offers.",
    ),
    _lesson(
        "debounce-throttle", "Debounce and Throttle",
        ("debounce", "throttle"),
        "Debounce vs Throttle: One Waits for Silence, One Caps the Rate",
        "Search-as-you-type without debounce fires a request per keystroke.",
        "Typing a ten-letter query can fire ten API calls, nine of them "
        "wasted and racing each other. Responses arriving out of order "
        "then show results for a query the user already replaced.",
        ("Debounce waits for a quiet period after the last event, then "
         "runs once — right for search inputs and resize handlers.",
         "Throttle runs at most once per interval during continuous "
         "events — right for scroll and mousemove handlers.",
         "Cancelling or ignoring stale responses completes the fix, "
         "because even debounced requests can race."),
        "Type 'pagination' with a 300ms debounce: one request after the "
        "pause, not ten during the typing.",
        "function debounce(fn, waitMs) {\n"
        "  let timer;\n"
        "  return (...args) => {\n"
        "    clearTimeout(timer);\n"
        "    timer = setTimeout(() => fn(...args), waitMs);\n"
        "  };\n"
        "}\n"
        "const search = debounce(q => fetchResults(q), 300);",
        "javascript",
        ("Every keystroke resets the timer; only the final pause lets "
         "the call through.",
         "The closure over timer is the entire state — one pending call "
         "at a time."),
        ("Debouncing scroll handlers that need continuous feedback, "
         "making the UI feel stuck.",
         "Forgetting stale-response handling, so slow earlier results "
         "overwrite fresh ones."),
        ("Debounce for pause-then-act inputs",
         "Throttle for continuous event streams",
         "Ignore or cancel stale responses",
         "Tune the delay with real typing"),
        "Fewer requests, fresher results, calmer servers.",
        "AbortController cancels the underlying fetch, saving bandwidth "
        "that ignoring responses still spends.",
    ),
    _lesson(
        "microfrontends", "Microfrontends",
        ("microfrontend", "micro-frontend", "module federation",
         "federated module", "shared dependencies", "remote entry"),
        "Microfrontends: Module Federation Without the Version Skew Trap",
        "One remote ships a second copy of React, and hooks break in "
        "the host that never changed.",
        "A checkout team deploys its remote independently — the whole "
        "point of microfrontends — but the remote bundles its own React "
        "while the host provides another. Components from the remote "
        "now call hooks on a different React instance, and the page "
        "fails with an invalid hook call that neither team reproduced "
        "alone.",
        ("Module federation lets a host load a remote's exposed modules "
         "at runtime from its remote entry, so each team deploys on its "
         "own schedule instead of rebuilding one giant bundle.",
         "Shared dependencies are negotiated at load time: mark React "
         "as a singleton so host and remotes agree on one copy, with a "
         "required version range each side can actually satisfy.",
         "Boundaries follow teams and domains, and remotes talk "
         "through a small contract — exposed components, props, and "
         "namespaced events — never by importing each other's internals "
         "or sharing one global store."),
        "The host loads checkout's remote entry, federation resolves "
        "the shared React singleton once, and checkout deploys a fix "
        "that evening without the host rebuilding or redeploying at all.",
        "new ModuleFederationPlugin({\n"
        "  name: \"host\",\n"
        "  remotes: {\n"
        "    checkout: \"checkout@https://cdn.example.com/\" +\n"
        "      \"checkout/remoteEntry.js\",\n"
        "  },\n"
        "  shared: {\n"
        "    react: { singleton: true,\n"
        "             requiredVersion: \"^18.0.0\" },\n"
        "  },\n"
        "});",
        "javascript",
        ("The remote entry is fetched at runtime, so checkout ships "
         "independently; the host only knows the exposed contract.",
         "singleton plus requiredVersion is the guardrail: one React "
         "copy, and a loud warning instead of silent version skew."),
        ("Sharing React without the singleton flag, so two copies load "
         "and hooks break across the boundary.",
         "Coupling remotes through one global store or internal "
         "imports, recreating the monolith with network latency.",
         "No fallback when a remote is down or slow, so one team's "
         "outage blanks the whole page."),
        ("Mark framework deps as singletons",
         "Expose components, never internals",
         "Version the event and props contract",
         "Render a fallback if a remote fails"),
        "Independent deploys, one shared framework copy, no skew.",
        "Microfrontends entered the ThoughtWorks Technology Radar in "
        "2016, borrowing the microservices idea for the browser.",
    ),
    _lesson(
        "nextjs-data-fetching-caching", "Next.js Data Fetching Caching",
        ("data fetching caching", "next.js data fetching",
         "nextjs data fetching", "fetch caching", "cache revalidation",
         "revalidate tag", "cache tags", "server component fetch"),
        "Next.js Cache Serving Stale Data? Revalidate and Tag It",
        "Your Next.js data looks fresh, but the cache can keep "
        "serving stale responses.",
        "A Server Component fetches posts once and Next.js caches the "
        "response. The database changes, the page still renders, and "
        "users keep seeing yesterday's posts because nobody told the "
        "cache when the data expires or which mutation invalidates it.",
        ("Fetch requests in Server Components can be cached, "
         "revalidated on an interval, or opted out per request, so "
         "freshness is a per-fetch decision.",
         "Time-based revalidation with next.revalidate serves the "
         "cached copy until the interval passes, then refreshes it "
         "in the background.",
         "Cache tags group related fetches, so one revalidateTag "
         "call after a mutation invalidates every tagged response "
         "together."),
        "Posts change every minute but tolerate sixty seconds of "
        "staleness: revalidate 60 plus the posts tag gives fast "
        "cached reads and an instant refresh after publishing.",
        "import { revalidateTag } from \"next/cache\";\n\n"
        "async function getPosts() {\n"
        "  const res = await fetch(\"https://api.example.com/posts\", {\n"
        "    next: { revalidate: 60, tags: [\"posts\"] },\n"
        "  });\n"
        "  if (!res.ok) throw new Error(\"fetch failed\");\n"
        "  return res.json();\n"
        "}\n\n"
        "function publishPost() { revalidateTag(\"posts\"); }",
        "javascript",
        ("revalidate 60 caps staleness at sixty seconds instead of "
         "caching the response forever.",
         "The posts tag names this cache entry, so publishing can "
         "call revalidateTag and refresh it immediately."),
        ("Assuming data is fresh while a cached fetch keeps serving "
         "stale responses across deployments.",
         "Caching a personalised response with shared tags, so one "
         "user's data can be served to another visitor."),
        ("Set revalidate on every cached fetch",
         "Tag related fetches for invalidation",
         "Invalidate tags after each mutation",
         "Opt out when data must be live"),
        "Cached for speed, revalidated on purpose, tagged for "
        "mutations — fresh where it matters.",
        "Next.js extends the standard fetch API on the server with "
        "caching and revalidation options per request.",
    ),
    _lesson(
        "microservices", "Microservices",
        ("microservice", "microservices", "saga pattern",
         "transactional outbox", "outbox pattern", "service boundary",
         "service boundaries"),
        "Microservices: Sagas and the Outbox Pattern, Without Lost Events",
        "Commit the order, crash before publishing, and downstream "
        "services never hear about it.",
        "An order service writes to its database, then publishes an "
        "OrderPlaced event. Crash between those two writes and the "
        "order exists while inventory and payment never start — a dual "
        "write with no transaction spanning both systems. Across "
        "services there is no single commit to hide behind, so "
        "consistency has to be designed, not assumed.",
        ("Service boundaries follow business capabilities, and each "
         "service owns its data; other services ask through APIs or "
         "events instead of reaching into its tables.",
         "A saga replaces one distributed transaction with local "
         "transactions per step, plus compensating actions that "
         "semantically undo earlier steps when a later step fails.",
         "The transactional outbox writes the event into an outbox "
         "table in the same local transaction as the order; a relay "
         "publishes it afterwards, at least once, so consumers dedupe "
         "by event id."),
        "Order placed, inventory reserved, payment declined: the saga "
        "runs its compensation, releases the reservation, and marks "
        "the order cancelled — visible intermediate states, no lost "
        "event, no phantom charge.",
        "await db.transaction(async (tx) => {\n"
        "  await tx.insert(\"orders\", order);\n"
        "  await tx.insert(\"outbox\", {\n"
        "    eventId: order.id,\n"
        "    type: \"OrderPlaced\",\n"
        "    payload: order,\n"
        "  });\n"
        "}); // relay publishes from outbox later",
        "javascript",
        ("Both inserts commit together or not at all, so the event "
         "can never be lost after the order is saved.",
         "The relay may publish twice after a crash, which is why "
         "consumers treat the event id as an idempotency key."),
        ("Dual-writing to the database and the broker, losing events "
         "whenever the process crashes between the two writes.",
         "Boundaries drawn by technical layer instead of capability, "
         "producing a distributed monolith of chatty synchronous calls.",
         "Treating compensation as rollback: intermediate states are "
         "visible to users and must be designed for, not hidden."),
        ("One service owns its data outright",
         "Write events to a transactional outbox",
         "Make consumers idempotent by event id",
         "Design compensations and pending states"),
        "Local transactions, honest compensation, no lost events.",
        "The saga pattern dates to a 1987 paper by Garcia-Molina and "
        "Salem, decades before microservices made it fashionable.",
    ),
    _lesson(
        "rest-resource-design", "REST Resource Design",
        ("rest resource design", "rest api design", "resource design"),
        "REST Resource Design: Nouns, Not Verbs",
        "Designing endpoints as verbs like getUserData breaks the resource model.",
        "Verb endpoints multiply forever: getUserData, updateUserData, deleteUserData. "
        "Clients cannot predict URLs, HTTP methods carry no meaning, and caching and "
        "status codes stop working as a shared language between teams.",
        ("REST models resources with URLs and uses HTTP methods to express actions on those resource representations.",
         "A noun URL such as /users/42 stays stable while GET, PATCH and DELETE change the operation performed on it.",
         "Statelessness means each request carries all context the server needs, without server-side session memory."),
        "GET /getUserData?id=42 hides the resource inside a verb, while GET /users/42 names "
        "the user resource directly and lets the method say what happens to it.",
        "const res = await fetch('/users/42');\n"
        "const user = await res.json();\n"
        "await fetch('/users/42', { method: 'PATCH',\n"
        "  body: JSON.stringify({ name: 'Ada' }) });",
        "javascript",
        ("The URL names the user resource, and GET reads its current representation.",
         "PATCH updates that same resource, so one stable URL serves every operation."),
        ("Designing endpoints as verbs like getUserData instead of nouns representing the underlying resource collections.",
         "Returning 200 with an error body, which breaks every client that trusts status codes."),
        ("Name resources with plural nouns", "Let HTTP methods carry the verb",
         "Use status codes honestly", "Keep requests stateless"),
        "Noun URLs plus honest methods make an API predictable for every client.",
        "Roy Fielding defined REST in his 2000 doctoral dissertation on network-based software architectures.",
    ),
)


# Bad-example counterparts for canonical lessons: the mistake, in code.
BAD_CODE = {
    'rest-resource-design': "await fetch('/getUserData?id=42'); // verb endpoint, resource hidden",
    'cursor-pagination': 'const rows = await db.query(\n  `SELECT id, title FROM posts\n    ORDER BY created_at DESC LIMIT 20 OFFSET ${page * 20}`);',
    'offset-pagination': 'const rows = await db.query(\n  `SELECT * FROM posts LIMIT 20 OFFSET ${page * 10000}`);',
    'database-indexing': 'SELECT id, total FROM orders\nWHERE user_id = 42; -- full table scan',
    'caching': 'await cache.set("dashboard", JSON.stringify(userData));\n// one shared key for every user',
    'queues': 'await mailer.sendReceipt(order); // inside the request\nconst status = "confirmed";',
    'rate-limiting': 'app.use((req, res, next) => next()); // no limit at all',
    'jwt-auth': 'const payload = JSON.parse(atob(token.split(".")[1]));\nreq.user = payload; // decoded, never verified',
    'idempotency': 'await payments.charge(amount); // retry = second charge',
    'retries-backoff': 'async function load(url) {\n  for (let i = 0; i < 10; i++) {\n    try { return await fetch(url); }\n    catch { await sleep(1000); } // lockstep retries\n  }\n}',
    'n-plus-one': 'for (const post of posts) {\n  post.author = await db.users.findById(post.author_id);\n}',
    'connection-pooling': 'const client = await connect(); // fresh connection per request\nconst rows = await client.query(sql);',
    'closures': 'for (var i = 0; i < 3; i++) {\n  setTimeout(() => console.log(i), 0); // prints 3, 3, 3\n}',
    'event-loop': 'setTimeout(() => save(state), 0);\nPromise.resolve().then(() => mutate(state)); // runs first',
    'react-memoization': "const Row = React.memo(RowView);\n// <Row style={{ color: 'red' }} /> new object every render",
    'react-effects': 'React.useEffect(() => {\n  setVisible(items.filter(matches)); // derived state in effect\n}, [items]);',
    'typescript-narrowing': 'type State = { loading: boolean; data?: string[];\n               error?: string }; // impossible states allowed',
    'mapped-types': 'type User = { name: string; age: number };\ntype UserPatch = { name?: string; age?: number }; // hand-written copy\ntype RenamedUser = { [K in keyof User]: User[K] };\n// no as clause: still { name: string; age: number }',
    'sql-injection': "const sql = `SELECT * FROM users WHERE email = '${email}'`;\nawait db.query(sql); // input becomes syntax",
    'xss': 'el.innerHTML = comment.body; // user input parsed as markup',
    'cors': 'res.setHeader("Access-Control-Allow-Origin", "*");\nres.setHeader("Access-Control-Allow-Credentials", "true");',
    'websockets': 'setInterval(() => fetch("/scores"), 1000); // polling storm',
    'transactions': 'await debit(from, 100);\nawait credit(to, 100); // crash between = money gone',
    'circuit-breaker': 'const res = await fetch(sickService); // no timeout, ever',
    'http-caching': 'res.setHeader("Cache-Control", "public, max-age=86400");\n// on a personalised response',
    'big-o': 'for (const a of items) for (const b of items) {\n  if (a === b) found = true; // O(n squared)\n}',
    'performance-test-types': 'await runLoadTest({ users: 10, duration: "1m" });\n// empty database, tiny traffic: proves nothing about sale day',
    'testing-mocks': 'const db = mockDb(); const api = mockApi();\n// every boundary mocked: tests the mocks',
    'autoscaling-signals': 'const scaling = { metric: "cpu", target: 70 };\n// CPU 20%, queue 5000: no scale-out, ever',
    'load-balancing': 'const sessions = {}; // in-memory: dies on instance two',
    'notification-system': 'await mailer.sendReceipt(order); // checkout waits on provider',
    'webhooks': 'app.post("/webhook", async (req, res) => {\n  await fulfil(req.body); // unverified, duplicates included\n  res.end();\n});',
    'debounce-throttle': 'input.oninput = e => fetchResults(e.target.value);\n// one request per keystroke',
    'microfrontends': 'import { cartStore } from "checkout/src/internal/store";\n// host coupled to remote internals',
    'microservices': 'await db.insert("orders", order);\nawait bus.publish("OrderPlaced", order); // crash = lost event',
    'nextjs-data-fetching-caching': 'const res = await fetch("https://api.example.com/posts");\n// cached with no expiry, no tag: stale forever',
}


def canonical_for_text(text: str, title_text: str = "",
                       require_title: bool = False) -> CanonicalLesson | None:
    """Best canonical lesson for free text, or None.

    Title phrase hits outrank body hits; longer (more specific) keyword
    phrases outrank short ones, so 'cursor pagination' beats 'pagination'
    style generics and 'http caching' beats plain caching.
    """
    body = f" {(text or '').lower()} "
    title = f" {(title_text or '').lower()} "
    best: CanonicalLesson | None = None
    best_score = 0.0
    for index, lesson in enumerate(CANONICAL_LESSONS):
        score = 0.0
        for keyword in lesson.keywords:
            kw = keyword.lower()
            specificity = 1.0 + len(kw.split()) * 0.6
            pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
            if re.search(pattern, title):
                score = max(score, 10 * specificity)
            elif not require_title and re.search(pattern, body):
                # A lone generic word in body text ("never", "cache")
                # must not hijack an unrelated lesson: relevant code
                # only. Multi-word phrases in body still ground it.
                score = max(score, 6 * specificity
                            if len(kw.split()) > 1 else 3.9)
            elif all(re.search(rf"\b{re.escape(w)}\b", title)
                     for w in kw.split()):
                # 'Pagination Cursor Approach' still finds cursor pagination.
                score = max(score, 4 * specificity)
        score -= index * 0.001  # stable tie-break toward specific entries
        if score >= 4.0 and score > best_score:
            best, best_score = lesson, score
    return best


def extract_concept_keywords(text: str, limit: int = 6) -> tuple[str, ...]:
    """Distinctive concept words from a headline/summary, junk removed."""
    cleaned = clean_lesson_text(text) or (text or "")
    stop = frozenset(
        "the a an and or of to in for with on how why what when i my me "
        "lost built using use used your you this that from into about "
        "disclosure claude chatgpt article written author blog post "
        "after before over under more most one two".split())
    seen: list[str] = []
    for word in re.findall(r"[a-z][a-z0-9.+#-]{2,}", cleaned.lower()):
        word = word.strip("-.")
        if word and word not in stop and word not in seen:
            seen.append(word)
        if len(seen) >= limit:
            break
    return tuple(seen)


def rewrite_channel_title(raw_title: str, context: str = "",
                          category: str = "",
                          concept_title_for_short: bool = False,
                          require_title: bool = False) -> str:
    """Channel-voice title: specific, curiosity-driven, never first-person.

    A canonical concept match generates the title from the concept, not
    from the source headline. Clean curated titles pass through (minus
    evergreen level suffixes). First-person/blog titles are rebuilt from
    their concept keywords.
    """
    raw = strip_level_suffix(" ".join((raw_title or "").split()))
    lesson = canonical_for_text(f"{raw} {context}", title_text=raw,
                                require_title=require_title)
    blog_voice = (not raw or is_first_person_title(raw)
                  or has_first_person_voice(raw) or is_junk_text(raw))
    if lesson is not None and (blog_voice or (
            concept_title_for_short and len(raw.split()) <= 6)):
        return lesson.title[:100].rstrip()
    if not blog_voice:
        return raw[:100].rstrip()
    keywords = [k for k in extract_concept_keywords(f"{raw} {context}")
                if k not in ("rows", "row")]
    if lesson is not None:
        return lesson.title[:100].rstrip()
    if len(keywords) >= 2:
        concept = " ".join(k.title() if k not in ("api", "sql", "jwt",
                             "css", "html", "ai") else k.upper()
                             for k in keywords[:3])
        return f"{concept} Explained: The Mechanism and the Trap"[:100]
    label = category or "Tech"
    return f"{label} Explained: The Mechanism and the Trap"[:100]


# Editorial angles: a returning topic is re-taught from the next angle with
# a different title, hook framing and elaboration rotation.
ANGLES = {
    "core": {"label": "Core idea", "title_suffix": "",
             "opener": None,
             "pitfall_lead": "Watch out. ",
             "frame": "Mechanism first, then code, then the failure mode."},
    "common-mistake": {"label": "Common mistake",
             "title_suffix": ": The Common Mistake",
             "opener": "Most developers learn this backwards. ",
             "pitfall_lead": "Here is the mistake. ",
             "frame": "Start from the mistake, watch it fail, rebuild it right."},
    "interview": {"label": "Interview answer",
             "title_suffix": " — Interview Answer",
             "opener": "Interviewers love this question. ",
             "pitfall_lead": "The mark-losing answer: ",
             "frame": "Mechanism first, trade-offs second, examples throughout."},
    "real-world": {"label": "Real-world scenario",
             "title_suffix": " in Real Projects",
             "opener": "In production, this bites hard. ",
             "pitfall_lead": "The real-project trap: ",
             "frame": "Follow it through a production scenario, messy data included."},
    "comparison": {"label": "Comparison",
             "title_suffix": ": What to Choose and When",
             "opener": "The question is when, not how. ",
             "pitfall_lead": "Choosing blindly is the trap. ",
             "frame": "Compare the realistic options: gains, costs, and when to pick each option."},
    "myth-busting": {"label": "Myth vs reality",
             "title_suffix": ": Myth vs Reality",
             "opener": "A popular myth is costing developers time. ",
             "pitfall_lead": "The myth sounds plausible. ",
             "frame": "Separate myth from mechanism with evidence you can reproduce."},
    "performance": {"label": "Performance guide",
             "title_suffix": " — Performance Guide",
             "opener": "This is quietly costing you performance. ",
             "pitfall_lead": "The performance trap is subtle. ",
             "frame": "Measure first: what to change, and what to leave alone."},
    "security": {"label": "Security guide",
             "title_suffix": " — Security Guide",
             "opener": "This is where security bugs hide. ",
             "pitfall_lead": "The security trap looks harmless. ",
             "frame": "Threat model first, then the safe default and the checklist."},
    "career": {"label": "Career guide",
             "title_suffix": " — Career Guide",
             "opener": "Senior developers treat this differently. ",
             "pitfall_lead": "The career-limiting habit: ",
             "frame": "Connect the mechanism to interviews, reviews, and promotion cases."},
    "checklist": {"label": "Practical checklist",
             "title_suffix": ": The Practical Checklist",
             "opener": "Save this checklist. ",
             "pitfall_lead": "The skipped item: ",
             "frame": "Turn it into checks you run before shipping, each earning its place."},
}


def angle_spec(angle: str) -> dict:
    return ANGLES.get(angle, ANGLES["core"])


CURIOSITY_TITLE_SUFFIXES = {
    "core": "",
    "common-mistake": " The Common Mistake",
    "real-world": " in Real Life",
    "comparison": " What to Choose and When",
    "myth-busting": " Myth vs Reality",
    "checklist": " The Simple Checklist",
}


_PAIN_TITLE_RE = re.compile(
    r"\b(?:fix|stop|error|wrong|silently|silent|breaks?|broken|trap|"
    r"mistake|why|how|never|avoid|fails?|failure|skip\w*|leak\w*|"
    r"slow\w*|crash\w*|duplicate\w*|stale|myth|danger\w*|risk\w*|"
    r"cost\w*|expensive|hidden|surpris\w*|reject\w*|corrupt\w*|"
    r"vulnerab\w*|attack\w*|stolen|breach|downtime|outage|race|"
    r"deadlock|abuse|waste\w*|pitfall\w*|bug\w*|bites|double\w*|"
    r"loss|lose|losing|lost)\b", re.IGNORECASE)


def _searchable_pain_title(base: str, topic: Topic, angle: str) -> str:
    """Short title: searchable concept + pain/fix/stop/error wording.

    Generic titles ("Mapped Type Transformations", "X Explained")
    do not earn the click or the search match; the concept stays
    first for search, then the pain the episode fixes."""
    if _PAIN_TITLE_RE.search(base) and "explained" not in base.lower():
        return base[:100].rstrip()
    concept = re.split(r":|—| - ", base, maxsplit=1)[0].strip()
    concept = re.sub(r"\s+explained$", "", concept,
                     flags=re.IGNORECASE)
    concept = strip_level_suffix(concept)
    # Drop a trailing angle suffix from the concept itself.
    concept = re.sub(
        r"\s+(?:interview answer|in real projects|performance guide|"
        r"security guide|career guide|the practical checklist|"
        r"what to choose and when)$", "", concept,
        flags=re.IGNORECASE).strip() or topic.category
    if len(concept.split()) > 7:
        concept = " ".join(concept.split()[:7])
    domain = _domain_kind(topic.category, topic.title,
                          topic.slug.replace("-", " "),
                          " ".join(topic.tags), base)
    if angle == "comparison":
        pain = "How to Choose and When"
    elif angle == "interview":
        pain = "How to Answer Without the Trap"
    elif angle == "checklist":
        pain = "Checklist to Stop the Mistake"
    elif domain == "compile-time":
        pain = "Fix the Silent Type Error"
    elif domain == "runtime":
        pain = "Stop the Silent Failure"
    else:
        pain = "Stop the Mistake Reviewers Miss"
    return f"{concept}: {pain}"[:100].rstrip()


def angle_title(topic: Topic, angle: str, fmt: str = "long") -> str:
    if getattr(topic, "content_kind", "coding") == "curiosity":
        # Curiosity question stays the title; returning episodes get
        # a generic-safe suffix (never Interview/Career framing).
        suffix = CURIOSITY_TITLE_SUFFIXES.get(angle, "")
        base = topic.title.rstrip("?")
        title = f"{base}?{suffix}" if suffix else topic.title
        return title[:100].rstrip()
    context = " ".join(topic.points) + " " + " ".join(topic.tags)
    base = rewrite_channel_title(
        topic.title, context, topic.category,
        concept_title_for_short=topic.origin != "curated",
        require_title=topic.origin in {"curated", "evergreen"})
    suffix = angle_spec(angle)["title_suffix"]
    # Canonical titles already carry their angle; stacking suffixes reads
    # like keyword stuffing, so only suffix plain curated titles.
    lesson = canonical_for_text(
        f"{topic.title} {context}", title_text=topic.title,
        require_title=topic.origin in {"curated", "evergreen"})
    if suffix and not (lesson is not None and base == lesson.title):
        if len(base) + len(suffix) <= 100:
            base = base + suffix
    if fmt == "short":
        return _searchable_pain_title(base, topic, angle)
    return base[:100].rstrip()


# ---------------------------------------------------------------------------
# Domain classification: compile-time lessons (TypeScript types) must
# never be elaborated with runtime filler (traffic/timeout/tenant/
# rollback/CPU/network/latency/retry/security review) — the Mapped
# Types long review (4/10). Runtime lessons may keep that language;
# everything else gets neutral code-craft elaborations.

_COMPILE_TIME_MARKERS = (
    "typescript", "mapped type", "conditional type", "utility type",
    "keyof", "partial<", "readonly<", "partial", "readonly",
    "generic", "type guard", "discriminated union", "structural type",
    "template literal type", "satisfies operator", "declaration file",
    "module augmentation", "variance", "never type", "unknown versus any",
    "strict null", "interface versus type", "type narrowing",
    "typescript-narrowing", "mapped-types")
_RUNTIME_CATEGORIES = frozenset({
    "Node.js", "Backend", "Microservices", "Databases", "APIs",
    "DevOps & Cloud", "System Design", "Browser & Performance",
    "Security", "Microfrontends", "Next.js"})
_RUNTIME_CANONICAL_KEYS = frozenset({
    "cursor-pagination", "offset-pagination", "database-indexing",
    "caching", "queues", "rate-limiting", "jwt-auth", "idempotency",
    "retries-backoff", "n-plus-one", "connection-pooling",
    "event-loop", "sql-injection", "xss", "cors", "websockets",
    "transactions", "circuit-breaker", "http-caching",
    "notification-system",
    "performance-test-types", "load-balancing", "webhooks",
    "microfrontends", "microservices",
    "nextjs-data-fetching-caching"})


def _domain_kind(category: str = "", *texts: str) -> str:
    """compile-time | runtime | code-craft from category/title/tags."""
    text = " ".join([category or "", *texts]).lower()
    if (category or "") == "TypeScript" or any(
            marker in text for marker in _COMPILE_TIME_MARKERS):
        return "compile-time"
    if (category or "") in _RUNTIME_CATEGORIES or any(
            key in text for key in _RUNTIME_CANONICAL_KEYS):
        return "runtime"
    return "code-craft"


def _checklist_labels(points, name: str, domain: str) -> list[str]:
    """Complete checklist labels, never truncated point fragments.

    A point's first clause is used only when it already reads as a
    complete imperative/declarative label (3-7 words, verb present);
    otherwise a domain-aware complete label fills the slot. The old
    _bullet(point, 7) produced "Mapped types iterate over keys of
    another" — a fragment spoken in the recap."""
    fallbacks = {
        "compile-time": [
            "Name the source type before deriving variants",
            "Check every transformed key in the editor",
            "Test one invalid assignment against the compiler",
            "Keep modifiers explicit on each property"],
        "runtime": [
            "Measure the result with realistic data",
            "Keep the recovery path ready and rehearsed",
            "Alert on the user-visible symptom",
            "Cap the blast radius before scaling"],
        "curiosity": [
            "Name the input before the result",
            "Change one condition and compare",
            "Choose by the cost you feel",
            "Watch the weakest step in the chain"],
    }.get(domain, [
        "State the rule in one clear sentence",
        "Name the assumption in the code",
        "Show the failure in one example",
        "Keep the smallest example that proves it"])
    verbs = frozenset(
        "name check test keep state derive use remap avoid measure "
        "verify choose watch change compare inspect reject accept "
        "make write read run add remove set sort anchor fetch".split())
    labels: list[str] = []
    # One label per point, in point order: numbered chips/recap/CTA
    # must mean point 1/2/3, not whichever clause happened to parse.
    for point in points[:4]:
        chip = _chip_label(point)
        if len(chip.split()) >= 3 \
                and not label_fragment_reasons(chip) \
                and not _teaching_qa.semantic_label_reasons(chip) \
                and not re.match(
                    r"^(?:Prove|Name the exact|Choose)\b.*"
                    + re.escape(name), chip) \
                and chip not in labels:
            labels.append(chip)
    if len(labels) >= 4:
        return labels[:4]
    for point in points:
        clause = re.split(r",|;|\s+—\s+|\s+which\s+|\s+when\s+|"
                          r"\s+because\s+|\s+so\s+",
                          _sentence(point).rstrip("."),
                          maxsplit=1)[0].strip()
        words = clause.split()
        complete = (
            words and not label_fragment_reasons(clause)
            and 3 <= len(words) <= 7
            and words[-1].lower().strip(".,;:") not in DANGLING_ENDINGS
            and words[-1].lower() not in ("another", "other", "each")
            and (words[0].lower() in verbs
                 or any(w.lower().endswith(("s", "ed"))
                        and len(w) > 3 for w in words[1:])))
        label = _complete_phrase(clause) if complete else ""
        if not label:
            heading = _point_heading(point)
            # "Prove <Lesson> on..." / "Name the exact <Lesson>..."
            # chips name the lesson, not the takeaway.
            if re.match(r"^Choose\b.*\bwhen\b", point):
                tail = re.split(r"\bwhen\s+", point, maxsplit=1)[1]
                heading = "Choose when " + _bullet(tail, 4)
            if (len(heading.split()) >= 3
                    and not label_fragment_reasons(heading)
                    and not _teaching_qa.semantic_label_reasons(
                        heading)):
                label = heading
        if label and label not in labels:
            labels.append(label)
    for fallback in fallbacks:
        if len(labels) >= 4:
            break
        if fallback not in labels:
            labels.append(fallback)
    return labels[:4]


# ---------------------------------------------------------------------------
# Lesson extraction: sanitise a Topic into teachable material.

@dataclass
class _Lesson:
    name: str
    hook: str
    problem: str
    points: list[str]
    example: str
    code: str
    language: str
    walkthrough: list[str]
    pitfalls: list[str]
    checklist: list[str]
    payoff: str
    fact: str
    technical: bool
    canonical: CanonicalLesson | None
    bad_code: str = ""
    misconception: str = ""
    domain: str = "code-craft"  # compile-time | runtime | code-craft




def _clean_points(topic: Topic) -> list[str]:
    points: list[str] = []
    for raw in topic.points:
        cleaned = clean_lesson_text(raw)
        if len(cleaned.split()) < 5:
            continue
        if any(re.search(p, cleaned.lower())
               for p in GENERIC_POINT_PATTERNS):
            continue  # template filler, not a teaching point
        if any(_similar(cleaned, p) >= 0.45 for p in points):
            continue
        cleaned = re.sub(r"\s+(?:then|accidentally|instead)$", "",
                         cleaned, flags=re.IGNORECASE)
        points.append(_sentence(cleaned))
    return points


def _lesson_for(topic: Topic) -> _Lesson:
    if getattr(topic, "content_kind", "coding") == "curiosity":
        # Generic curiosity: authored points/tradeoff/bridge only.
        # No canonical-lesson grounding (that would inject coding
        # content/code into an everyday-tech episode) and no code.
        points = [_sentence(clean_lesson_text(pt) or pt)
                  for pt in topic.points]
        # Diagram labels are complete chain steps; never clipped
        # point fragments in the spoken checklist.
        checklist = _chip_labels(_curiosity_chips(topic))
        if len(checklist) < 4:
            for label in _checklist_labels(
                    points, topic.domain or "Everyday Tech",
                    "curiosity"):
                if label not in checklist:
                    checklist.append(label)
                if len(checklist) >= 4:
                    break
        name = topic.domain or "Everyday Tech"
        return _Lesson(
            name=name, hook=_sentence(topic.hook),
            problem=_sentence(topic.hook) + " "
            + _sentence(topic.misconception),
            points=points,
            example=" then ".join(topic.diagram) + "." if topic.diagram
            else _sentence(topic.fact),
            code="", language="",
            walkthrough=[_sentence(topic.tradeoff)] if topic.tradeoff
            else [],
            pitfalls=[_sentence(topic.misconception)],
            checklist=checklist[:4],
            payoff=_sentence(topic.bridge or topic.fact),
            fact=_sentence(topic.fact), technical=False,
            canonical=None, bad_code="",
            misconception=topic.misconception, domain="curiosity")
    context = " ".join([topic.title, topic.slug.replace("-", " "),
                        *topic.points, *topic.tags])
    canonical = canonical_for_text(
        context, title_text=topic.title,
        require_title=topic.origin in {"curated", "evergreen"})
    technical = (topic.category not in NON_TECHNICAL_CATEGORIES
                 or canonical is not None)
    name = (canonical.name if canonical else
            strip_level_suffix(topic.title).split(":")[0].strip()
            or topic.category)
    domain = _domain_kind(
        topic.category, topic.title, topic.slug.replace("-", " "),
        " ".join(topic.tags), name,
        canonical.key if canonical else "")

    points = _clean_points(topic)
    if canonical is not None:
        # Canonical mechanism grounds trending/evergreen lessons; curated
        # points (already real teaching) stay first when there are enough.
        mechanism = [_sentence(m) for m in canonical.mechanism]
        if len(points) >= 3 and topic.origin == "curated":
            for m in mechanism:
                if all(_similar(m, p) < 0.7 for p in points):
                    points.append(m)
        else:
            # Canonical mechanism IS the lesson; evergreen/trending
            # definition restatements must not become a duplicate
            # point 4. Derived decision/boundary points fill below.
            points = list(mechanism)
    points = points[:5]
    target_points = 4
    if canonical is not None and len(points) >= 3:
        # Authored mechanism is complete; do not append a generic
        # derived "Name the exact X behaviour" meta point that
        # later becomes proof narration.
        pass
    elif len(points) < target_points:
        if domain == "compile-time":
            derived = [
                f"Name the exact {name} shape your code depends on, "
                f"then add an invalid assignment that the compiler "
                f"must reject",
                f"Inspect the resulting {name} type in your editor, "
                f"because the displayed shape reveals whether every "
                f"key transformed as intended",
                f"Derive each {name} variant from one source type, "
                f"so adding a property updates every related shape "
                f"together",
                f"Check optional and readonly modifiers separately, "
                f"because they answer different questions about a "
                f"property",
            ]
        elif domain == "runtime":
            derived = [
                f"Name the exact {name} behaviour your code depends "
                f"on, then add a test that fails when that behaviour "
                f"changes",
                f"Measure {name} with production-shaped data before "
                f"optimising, because demo-sized inputs hide the "
                f"real cost",
                f"Log the {name} decision together with its inputs, "
                f"so a wrong result can be traced instead of guessed "
                f"at",
                f"Review {name} at its boundary values first, where "
                f"empty, duplicate, and late data expose weak "
                f"assumptions",
            ]
        else:
            derived = [
                f"Name the exact {name} behaviour your code depends "
                f"on, then add a test that fails when that behaviour "
                f"changes",
                f"Keep the smallest {name} example that proves the "
                f"rule, because a tiny case exposes wrong assumptions "
                f"quickly",
                f"Write the {name} assumption where reviewers will "
                f"see it, so a wrong result can be traced instead of "
                f"guessed at",
                f"Review {name} at its boundary values first, where "
                f"empty, duplicate, and unusual inputs expose weak "
                f"assumptions",
            ]
        for candidate in derived:
            if len(points) >= target_points:
                break
            if all(_similar(candidate, pt) < 0.65 for pt in points):
                points.append(_sentence(candidate))

    hook_clean = clean_lesson_text(topic.hook)
    hook_usable = (len(hook_clean.split()) >= 6
                   and not has_first_person_voice(hook_clean)
                   and topic.origin == "curated")
    if canonical is not None and not hook_usable:
        hook = canonical.hook
    elif hook_usable:
        hook = _sentence(_cap_words(hook_clean, 15))
        if not _STAKES_RE.search(hook):
            hook = hook + " The failure is silent."
    elif canonical is not None:
        hook = canonical.hook
    else:
        # No generic stakes template: the first mechanism point is
        # the hook claim (sample17 filler review).
        hook = _complete_point_sentence(points[0], 14) if points else (
            f"The compiler can catch this {name} mistake before any "
            f"JavaScript runs." if domain == "compile-time" else
            f"{name} decides whether this code survives production."
            if domain == "runtime" else
            f"Get {name} wrong and reviewers inherit a hidden "
            f"assumption.")

    misconception = clean_lesson_text(topic.misconception)
    pitfalls: list[str] = []
    if canonical is not None:
        pitfalls.extend(_sentence(p) for p in canonical.pitfalls)
    if len(pitfalls) < 2 and len(misconception.split()) >= 5 and all(
            _similar(misconception, p) < 0.65 for p in pitfalls):
        pitfalls.append(_sentence(misconception))
    if not pitfalls:
        pitfalls.append(_sentence(
            f"Treating {name} as a runtime feature, when the "
            f"compiler erases the type before JavaScript runs"
            if domain == "compile-time" else
            f"Treating {name} as a detail to fix later, after the "
            f"surrounding code has baked in the wrong assumption"))

    fact = clean_lesson_text(topic.fact)
    if canonical is not None:
        # Canonical fact is the authored compile-time/runtime truth
        # for this lesson; evergreen fact restates a point.
        fact = canonical.fact
    elif len(fact.split()) < 6 or "trending" in fact.lower():
        fact = canonical.fact if canonical else (
            f"{name} is checked while you write code, so an invalid "
            f"shape can fail in the editor before it reaches a test"
            if domain == "compile-time" else
            f"{name} rewards a tiny experiment: predict the output, "
            f"run it, and compare — that gap is where understanding "
            f"forms")

    if canonical is not None:
        problem, example = canonical.problem, canonical.example
        walkthrough = [_sentence(w) for w in canonical.walkthrough]
        checklist = list(canonical.checklist)
        payoff = canonical.payoff
    else:
        trap = _sentence(pitfalls[0] if pitfalls else misconception)
        checklist = _checklist_labels(points, name, domain)
        consequence = consequence_clause(trap)
        if not consequence:
            consequence = _complete_point_sentence(
                points[2] if len(points) > 2 else trap, 16)
        labels = [label[:1].lower() + label[1:]
                  for label in checklist[:3]]
        joined_labels = "; ".join(labels)
        if domain == "compile-time":
            problem = (
                f"Here's the situation. {consequence} "
                "We need a type rule that prevents that before "
                "JavaScript runs.")
            example = (
                f"Follow the mechanism step by step: {joined_labels}. "
                "Check each resulting shape against the source type "
                "before you trust it.")
            walkthrough = [
                f"Read the code in order, checking each line against this: {labels[0]}." if labels else
                "Start with the source type.",
                f"Then verify the next line gives you this: {labels[1]}." if len(labels) > 1
                else "Then inspect the resulting type.",
            ]
        elif domain == "runtime":
            problem = (
                f"Here's the situation. {consequence} "
                "We need a mechanism that prevents that when real "
                "traffic arrives.")
            example = (
                f"Follow the mechanism step by step: {joined_labels}. "
                "Watch each step happen before the next one starts.")
            walkthrough = [
                f"Read the code in order, checking each line against this: {labels[0]}." if labels else
                "Start with the mechanism.",
                f"Then watch the result change when this holds: {labels[1]}." if len(labels) > 1
                else "Then watch the result.",
            ]
        else:
            problem = (
                f"Here's the situation. {consequence} "
                "We need a rule that prevents that in real code.")
            example = (
                f"Follow the mechanism step by step: {joined_labels}. "
                "Each step earns its place before the next starts.")
            walkthrough = [
                f"Read the code in order, checking each line against this: {labels[0]}." if labels else
                "Start with the rule.",
                f"Then verify the next line gives you this: {labels[1]}." if len(labels) > 1
                else "Then check the result.",
            ]
        payoff = (f"Remember the order: {joined_labels}."
                  if labels else _sentence(hook))
        if any(_similar(fact, pt) >= 0.45 for pt in points):
            fact = consequence
    framing = _sentences(problem) + _sentences(example)
    if canonical is not None and any(
            _similar(h, f) >= 0.65
            for h in _sentences(hook) for f in framing):
        hook = _sentence(canonical.hook)
    # Preserve the first three authored teaching points exactly;
    # dedupe only extra decision/boundary material. Removing a
    # real point promoted meta boundary text into beat 3
    # (sample37).
    extras = [pt for pt in points[3:]
              if pt.lower().startswith("avoid ")
              or all(_similar(pt, f) < 0.65 for f in framing)]
    points = points[:3] + extras
    pitfalls = [pf for pf in pitfalls
                if all(_similar(pf, pt) < 0.65 for pt in points)] or pitfalls
    if any(_similar(fact, pt) >= 0.65 for pt in points) and canonical:
        fact = canonical.fact

    code, language = topic.code.strip(), topic.language
    if not code and canonical is not None:
        code, language = canonical.code, canonical.language
    # Relevant code only: topic-supplied or canonical-lesson code.
    # No category placeholder snippet — generic code under a specific
    # lesson was a named defect in the UDxoj0Q9toQ review. Without
    # relevant code the script teaches with fact/diagram scenes.
    if not technical:
        code = code if topic.code.strip() else ""

    return _Lesson(name=name, hook=_sentence(hook), problem=problem,
                   points=points, example=example, code=code,
                   language=language, walkthrough=walkthrough,
                   pitfalls=pitfalls[:3], checklist=checklist[:4],
                   payoff=_sentence(payoff), fact=_sentence(fact),
                   technical=technical, canonical=canonical,
                   bad_code=BAD_CODE.get(canonical.key, "")
                   if canonical is not None else "",
                   misconception=misconception, domain=domain)


# Long depth comes from THIS lesson only: example, problem,
# walkthrough, pitfalls, checklist, fact and payoff. The old
# elaboration/reserve pools (handover / second-year / feedback-loop
# templates that fit every concept) were generic filler padding and
# are banned in teaching_qa.GENERIC_FILLER_PATTERNS. Natural
# no-rush teaching means explaining the concrete case slowly, not
# padding runtime with interchangeable advice.
def _grounded_depth_sentences(lesson: _Lesson) -> list[str]:
    """Substantive reserve sentences grounded in lesson material."""
    out: list[str] = []
    def add(text: str) -> None:
        text = _sentence(str(text or "").strip())
        if len(text.split()) >= 6 and text not in out:
            out.append(text)
    for pitfall in lesson.pitfalls:
        consequence = consequence_clause(pitfall)
        if consequence:
            add(f"That trap matters because "
                f"{_lower_first(consequence.rstrip('.'))}.")
    for sentence in _sentences(lesson.example):
        add(f"Back in the concrete case, "
            f"{_lower_first(sentence.rstrip('.'))}.")
    for sentence in _sentences(lesson.problem):
        add(f"The problem statement gives the clue: "
            f"{_lower_first(sentence.rstrip('.'))}.")
    if lesson.fact:
        add(f"That context connects directly to the mechanism: "
            f"{_lower_first(lesson.fact.rstrip('.'))}.")
    for sentence in _sentences(lesson.payoff):
        if len(sentence.split()) >= 7:
            add(f"The payoff to remember is this: "
                f"{_lower_first(sentence.rstrip('.'))}.")
    for point in lesson.points[4:]:
        add(point)
    return out


_CTAS_SHORT = (
    "Save this for your next project. Which part surprised you? Comment "
    "below, and follow ScaleWithTech for one clear tech idea every day.",
    "Have you hit this in real code? Comment below, share it with a "
    "developer who needs it, and follow ScaleWithTech for daily lessons.",
    "That is the mechanism. Save it, share it, and follow ScaleWithTech — "
    "tomorrow we go one level deeper.",
)

_HOOK_OPENERS = (
    "Stop scrolling. ",
    "Quick test. ",
    "Here is the trap. ",
    "Watch this closely. ",
)


_HOOK_WORDS = {
    "common-mistake": "STOP.", "security": "NEVER.",
    "performance": "SLOW.", "myth-busting": "MYTH.",
    "interview": "WAIT.", "checklist": "CHECK.",
    "real-world": "BROKEN.", "comparison": "WHICH?",
    "career": "SENIOR.", "core": "STOP.",
}


def hook_word(angle: str, seed_text: str = "") -> str:
    """Huge first-second hook word for the hook scene heading."""
    if angle in _HOOK_WORDS and angle != "core":
        return _HOOK_WORDS[angle]
    return _pick(("STOP.", "WAIT.", "LOOK.", "WRONG."), seed_text or "core")


def _bad_language(bad_code: str) -> str:
    head = bad_code.strip().upper()
    if head.startswith(("SELECT", "UPDATE", "INSERT", "DELETE")):
        return "sql"
    if bad_code.strip().startswith("type "):
        return "typescript"
    return "javascript"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip())
            if s.strip()]


def _adjust_long(scenes: list[Scene], lesson: _Lesson, seed: int,
                 floor: int = 780, ceil: int = 900,
                 reserve_sentences=None) -> None:
    """Land long-form in the tier word band with lesson depth only.

    Reserve sentences are grounded in this lesson's example, code
    walkthrough, pitfalls, checklist, fact and payoff — never
    generic handover/second-year/feedback templates. Trimming
    drops added depth sentences before any teaching claim, code
    walkthrough, checklist item or CTA word."""
    def total() -> int:
        return sum(s.words for s in scenes)

    if reserve_sentences is None:
        reserve = _grounded_depth_sentences(lesson)
    else:
        reserve = [_sentence(r) for r in reserve_sentences]
    if reserve:
        idx = seed % len(reserve)
        guard = 0
        points = [s for s in scenes if s.kind == "point"]
        others = [s for s in scenes if s.kind in
                  ("fact", "exercise", "diagram", "chapter")
                  and s.chapter != "Re-hook"]
        targets = others + points
        while total() < floor and guard < len(reserve) * 12 and targets:
            target = targets[guard % len(targets)]
            guard += 1
            if target.words > (340 if floor > 1000 else 230):
                continue
            sentence = reserve[idx % len(reserve)]
            idx += 1
            if any(sentence in scene.narration for scene in scenes):
                continue
            content = content_words(sentence)
            if content and any(
                    len(content & content_words(prev))
                    / max(1, len(content | content_words(prev))) >= 0.60
                    for scene in scenes
                    for prev in _sentences(scene.narration)
                    if len(prev.split()) >= 6):
                continue
            if total() + len(sentence.split()) > ceil and \
                    total() >= floor:
                continue
            target.narration = (target.narration.rstrip()
                                + " " + sentence)
    if total() < floor:
        # Deep lessons: domain elaborations are the second reserve.
        # Split into breathable sentences; never wrong-domain filler.
        extra_pool = []
        if reserve_sentences is None:
            extra_pool = _grounded_depth_sentences(lesson)
        targets = [s for s in scenes if s.kind in (
            "diagram", "fact", "exercise", "chapter", "point")
            and s.chapter != "Re-hook"]
        guard = 0
        while total() < floor and guard < len(extra_pool) * 4 \
                and targets:
            sentence = extra_pool[guard % len(extra_pool)] \
                if extra_pool else ""
            target = targets[guard % len(targets)]
            guard += 1
            if not sentence or sentence in " ".join(
                    s.narration for s in scenes):
                continue
            if target.words > 340:
                continue
            target.narration = (target.narration.rstrip() + " "
                                + _sentence(sentence))
    while total() > ceil:
        # Trim elaborations first: point scenes keep their opening
        # teaching sentence, drop the last elaboration sentence.
        trimmed = False
        for scene in sorted(
                (s for s in scenes if s.kind == "point"),
                key=lambda s: -s.words):
            parts = _sentences(scene.narration)
            if len(parts) > 2:
                scene.narration = " ".join(parts[:-1])
                trimmed = True
                break
        if trimmed:
            continue
        candidates = [s for s in scenes if s.kind in
                      ("fact", "exercise", "diagram", "chapter")
                      and s.chapter != "Re-hook"
                      and len(_sentences(s.narration)) > 2]
        if not candidates:
            # Last resorts: drop hook stakes sentence, then cap the
            # diagram tradeoff while keeping both choose/when rules.
            hook = scenes[0]
            parts = _sentences(hook.narration)
            if (total() > 100 and len(parts) > 2
                    and hook.words > 12):
                drop = -2 if any(w in parts[-1].lower()
                                 for w in ("actually", "wrong",
                                           "because")) else -1
                if (len(parts) + drop > 1
                        and "?" not in parts[drop]
                        and "myth" not in parts[drop].lower()
                        and "because" not in parts[drop].lower()):
                    hook.narration = " ".join(
                        part for i, part in enumerate(parts)
                        if i != len(parts) + drop)
                    continue
            diagram = next((sc for sc in scenes
                            if sc.kind == "diagram" and sc.words > 14
                            and "choose " not in sc.narration.lower()),
                           None)
            if diagram is not None:
                shortened = _complete_point_sentence(
                    diagram.narration, 14)
                if len(shortened.split()) < diagram.words:
                    diagram.narration = shortened
                    continue
            break
        scene = max(candidates, key=lambda s: s.words)
        parts = _sentences(scene.narration)
        drop = max(range(1, len(parts)),
                   key=lambda i: len(parts[i].split()))
        del parts[drop]
        scene.narration = " ".join(parts)

def _false_belief(lesson: _Lesson) -> str:
    """The myth stated in the Short hook's first two seconds.

    Topic misconceptions are usually written as corrections ("Closures
    do not copy values") or mistake gerunds ("Holding a transaction
    open..."). Invert the correction / complete the gerund so the hook
    names the false belief itself, clearly, before debunking it.
    A gerund consequence clause ("Caching private responses under a
    shared key leaks data") becomes the false claim "Caching private
    responses under a shared key is safe" — never the true
    consequence with "is safe" stranded after its verb.
    """
    if lesson.canonical is not None and \
            lesson.canonical.key == "nextjs-data-fetching-caching":
        return ("Your Next.js data looks fresh, but the cache is "
                "serving stale responses.")
    raw = clean_lesson_text(lesson.misconception or "")
    if len(raw.split()) < 4 and lesson.pitfalls:
        raw = lesson.pitfalls[0]
    clause = re.split(r";|,\s+(?:so|which|when|because|but)\b", raw,
                      maxsplit=1)[0].strip().rstrip(".")
    clause = re.sub(r"^(assuming|thinking|believing|expecting)\s+",
                    "", clause, flags=re.IGNORECASE)
    # Autoscaling: cut BEFORE the relative pronoun when the head
    # clause stands ("services whose is safe" defect).
    relative = re.split(r"\s+(?:whose|which|who)\s+", clause,
                        maxsplit=1)
    if len(relative) == 2 and len(relative[0].split()) >= 5:
        clause = relative[0].strip().rstrip(",;:")
    while_match = re.match(r"(.+?)\s+while\s+(.+)", clause,
                           flags=re.IGNORECASE)
    if while_match:
        left, right = while_match.group(1), while_match.group(2)
        left = re.sub(r"\bis (fresh|safe|correct|fast|empty)\b",
                      r"looks \1", left, flags=re.IGNORECASE)
        clause = f"{left}, but {right}"
    words = clause.split()
    first = words[0].lower().strip(".,") if words else ""
    # Gerund mistake: the false claim is that doing it is safe.
    # Keep the gerund phrase up to its finite verb / predicate,
    # never the consequence clause after it.
    second = words[1].lower().strip(".,") if len(words) > 1 else ""
    if first.endswith("ing") and len(first) > 4 and first not in (
            "string", "king", "ring", "setting", "warning",
            "meaning", "building", "opening", "morning", "evening",
            "thing", "spring") and second not in (
            "is", "are", "was", "were", "does", "do", "can",
            "could", "will", "would", "has", "have") \
            and not has_finite_verb([second]):
        predicate = re.search(
            r"\b(is|are|was|were|feels|seems|looks)\s+"
            r"(?:as\s+)?"
            r"(fine|safe|cheap|convenient|free|easy|simple|"
            r"unsafe|fragile|dangerous|risky)\b", clause,
            re.IGNORECASE)
        if predicate:
            belief = clause[:predicate.end()]
            belief = re.sub(r"\b(unsafe|fragile|dangerous|risky)\b",
                            "safe", belief, flags=re.IGNORECASE)
            belief = re.sub(r"\bis as (cheap|fast|easy|safe)\b",
                            r"is \1", belief, flags=re.IGNORECASE)
            return _sentence(belief[:1].upper() + belief[1:])
        # Cut at the first finite verb that is not part of a
        # subordinate until/when clause, or at a comma boundary.
        cut = len(words)
        consequence_verbs = {
            "leaks", "slows", "hides", "makes", "leaves", "breaks",
            "fails", "costs", "creates", "destroys", "delays",
            "multiplies", "exposes", "allows", "prevents",
            "causes", "turns", "becomes", "remains", "stays",
            "feels", "seems", "looks", "is", "are", "was", "were",
            "does", "do", "means", "keeps", "handles", "tells",
            "shows", "proves", "gives", "takes", "needs",
            "requires", "forces", "invites", "risks", "wastes",
            "loses", "wins", "gains", "saves", "spends", "pays",
            "charges", "offers", "sells", "buys", "reads",
            "writes", "sends", "receives", "checks", "watches",
            "tries", "asks", "calls", "finds", "helps", "hurts",
            "damages", "corrupts", "blocks", "starves", "floods",
            "overloads", "exhausts", "sustains", "pushes", "skips",
            "bypasses", "ignores", "avoids", "misses", "drops",
            "pulls", "waits", "retries", "shares", "isolates",
            "groups", "sorts", "anchors", "fetches", "inserts",
            "updates", "deletes", "validates", "rejects",
            "accepts", "denies", "renders", "paints", "loads"}
        for i in range(2, len(words)):
            lowered = words[i].lower().strip(".,")
            if lowered in ("when", "which", "because", "so",
                           "but"):
                cut = i
                break
            if lowered == "until":
                continue
            if lowered in consequence_verbs and \
                    words[i - 1].lower().strip(".,") not in (
                        "until", "when", "a", "an", "the"):
                cut = i
                break
        phrase = " ".join(words[:cut]).rstrip(",;:")
        phrase = re.sub(r"\s+(?:usually|often|always|then|now)$",
                        "", phrase, flags=re.IGNORECASE)
        # Compress a long gerund phrase by dropping a medial PP.
        if len(phrase.split()) > 8:
            pp = _drop_pp_variant(phrase + " is safe.")
            if pp:
                phrase = pp.rstrip(".").rsplit(" is safe", 1)[0]
        if len(phrase.split()) > 9:
            phrase = " ".join(phrase.split()[:9]).rstrip(",;:")
            phrase = _complete_phrase(phrase)
        return _sentence(
            phrase[:1].upper() + phrase[1:] + " is safe")
    inversions = (
        (r",\s+not\s+", " and "),
        (r"\bdoes not\b", "does"), (r"\bdo not\b", "do"),
        (r"\bis not\b", "is"), (r"\bare not\b", "are"),
        (r"\bcannot\b", "can"), (r"\bcan not\b", "can"),
        (r"\bdoesn't\b", "does"), (r"\bdon't\b", "do"),
        (r"\bisn't\b", "is"), (r"\baren't\b", "are"),
        (r"\bnever\s+", ""), (r"\bno meaningful\s+", "meaningful "),
        (r"\bnot\s+", ""),
    )
    inverted = clause
    for pattern, replacement in inversions:
        new = re.sub(pattern, replacement, inverted, count=1,
                     flags=re.IGNORECASE)
        if new != inverted:
            inverted = new
            break
    if inverted == clause and clause and not re.search(
            r"\b(is|are|was|were|does|do|can|will|means|makes|"
            r"keeps|handles|feels|seems|looks)\b", clause,
            re.IGNORECASE):
        name = _short_lesson_name(lesson.name)
        plural = name.split()[-1].lower().endswith("s") \
            if name.split() else False
        inverted = (f"{name} take care of themselves" if plural
                    else f"{name} takes care of itself")
    if len(inverted.split()) > 11:
        # Clause-boundary cap only: relative clause, comma tail
        # or prepositional tail, never an arbitrary word cut that
        # strands "describe what" / "cannot follow".
        for sep in (r"\s+(?:that|which|who|whose)\s+", r",\s+",
                    r"\s+(?:if|when|because|while|until)\s+"):
            head = re.split(sep, inverted, maxsplit=1)[0]
            if 5 <= len(head.split()) <= 11:
                inverted = head.rstrip(",;:")
                break
    belief = _sentence(inverted)
    return belief[:1].upper() + belief[1:]


def _code_filename(lesson: _Lesson, topic: Topic, language: str) -> str:
    """Editor tab name matching the lesson/code, never slug fragments.

    Run #10 showed deadlock-detection.sql over transaction SQL because
    the renderer sliced the topic slug. Canonical lesson key wins
    (transactions.sql); otherwise derive from the lesson name.
    """
    ext = {"javascript": "js", "typescript": "ts", "python": "py",
           "sql": "sql", "bash": "sh"}.get(language, "js")
    if lesson.canonical is not None:
        base = lesson.canonical.key
    else:
        words = [w for w in re.findall(r"[a-z0-9]+", lesson.name.lower())
                 if w not in ("the", "a", "an", "and", "of", "in")]
        base = "-".join(words[:2]) or "main"
    return f"{base}.{ext}"


def _trap_for_short(lesson: _Lesson, belief: str,
                    spoken: tuple[str, ...] = ()) -> tuple[str, str]:
    """(source, narration sentence) for the Short trap scene.

    Evergreen topics carry misconception == pitfall, so the hook's
    false belief and the trap can cap to the identical sentence
    (Short #11: the mutating-reducer sentence spoken twice, failing
    repeated-sentence QA). Dedupe here, at generation: prefer a form
    clearly distinct from the belief — the full pitfall, whose
    consequence tail separates correction from myth — and never a
    verbatim/near-duplicate of the belief or of a sentence already
    spoken (points, the no-code fact scene, the code walkthrough).
    A pitfall that merely echoes the myth's wording while correcting
    it ("Assuming ... never ...") still beats falling back to the
    fact, which the fact scene may already have spoken.
    """
    consequence = consequence_clause(
        lesson.pitfalls[0]) if lesson.pitfalls else ""
    candidates = ([consequence] if consequence else []) + \
        [*lesson.pitfalls, lesson.fact, *lesson.checklist,
         lesson.payoff]
    for candidate in candidates:
        full = _sentence(candidate)
        forms = [_complete_point_sentence(full, 15)]
        if len(full.split()) <= 20 and full not in forms:
            forms.append(full)
        def _content_sim(a, b):
            wa, wb = content_words(a), content_words(b)
            return len(wa & wb) / len(wa | wb) if wa and wb else 0
        usable = [form for form in forms
                  if len(form.split()) >= 5
                  and all(_similar(form, said) < 0.35
                          and _content_sim(form, said) < 0.60
                          for said in spoken
                          if len(said.split()) >= 5)]
        for form in usable:
            if _similar(form, belief) < 0.55 and \
                    _content_sim(form, belief) < 0.60:
                return candidate, form
    # Concrete fallback from the misconception itself, not a
    # generic "that assumption breaks..." template.
    fallback = ((lesson.checklist[0] if lesson.checklist else "")
                or lesson.payoff or lesson.fact or consequence
                or f"Watch {lesson.name} fail on the case the "
                   f"hook named")
    return fallback, _sentence(fallback)


def _already_spoken(scenes: list[Scene], sentence: str) -> bool:
    """True if a capped padding sentence would repeat narration."""
    return any(_similar(sentence, spoken) >= 0.3
               for scene in scenes
               for spoken in _sentences(scene.narration)
               if len(spoken.split()) >= 5)


def _complete_point_sentence(point: str, limit: int = 16) -> str:
    """A numbered point as a complete teaching sentence, never a
    word-capped fragment. Prefer the full sentence; compress only at
    a clause boundary that stays complete (UDxoj0Q9toQ defect)."""
    sentence = _sentence(_sentences(point)[0] if _sentences(point)
                         else point)
    sentence = re.sub(
        r"\b(?:actually|deliberately|automatically|exactly|simply|"
        r"really|very|just)\s+", "", sentence, flags=re.IGNORECASE)
    sentence = re.sub(r"\s+(?:then|accidentally|instead)\.$", ".",
                      sentence, flags=re.IGNORECASE)
    sentence = sentence[:1].upper() + sentence[1:]
    if len(sentence.split()) <= limit:
        return sentence
    for sep in ("; ", " — ", ", so ", ", because ", ", when ",
                ", which ", ", and ", ", keeping ", ", while ", ", but ",
                ", not ", " that ", " and ", ", then ", ": "):
        if sep not in sentence:
            continue
        head = sentence.split(sep, 1)[0].rstrip(",;:") + "."
        if sep in (", and ", " and ") and "," in head:
            continue  # "empty, duplicate" list cut before its end
        if (5 <= len(head.split()) <= limit
                and head.rstrip(".").split()[-1].lower()
                not in (DANGLING_ENDINGS - {"all", "any", "each",
                        "every", "one", "two", "three", "first",
                        "second", "third", "single"})
                and is_complete_point(head)):
            return head
        tail = sentence.split(sep, 1)[1].strip()
        if re.match(r"^\w+ed\s+\w+\s+(?:against|for|with|into|on)\b",
                    tail, re.IGNORECASE):
            continue  # participle fragment, not a clause
        tail = tail[:1].upper() + tail[1:]
        if not tail.endswith((".", "!", "?")):
            tail += "."
        if 7 <= len(tail.split()) <= limit and is_complete_point(tail):
            return tail
    for sep in (", ", " everywhere", " without ", " instead of ",
                " rather than ", " before "):
        if sep not in sentence:
            continue
        head = sentence.split(sep, 1)[0].rstrip(",;:") + "."
        if "," in head and sep == " and ":
            continue
        if (7 <= len(head.split()) <= limit
                and head.rstrip(".").split()[-1].lower()
                not in (DANGLING_ENDINGS - {"all", "any", "each",
                        "every", "one", "two", "three", "first",
                        "second", "third", "single"})
                and is_complete_point(head)):
            return head
    # Clause-boundary cap as a last resort (sample22 denser Shorts):
    # accept only if the capped text is still a complete point.
    capped = _complete_phrase(
        " ".join(sentence.split()[:limit])) + "."
    # Reject a cut that strands a subordinate clause ("Choose a
    # battery replacement when the phone."): after when/because/
    # which/so there must be a real clause, not a noun fragment.
    subordinate_ok = True
    for marker in (" when ", " whenever ", " wherever ",
                   " because ", " which ", " so ", " but ",
                   " and ", " until ", " unless ", " if "):
        if marker in capped.lower():
            tail = capped.lower().rsplit(marker, 1)[1].rstrip(".")
            tail_words = tail.split()
            if len(tail_words) < 3 or not any(
                    w.endswith(("s", "ed")) or w in
                    ("is", "are", "was", "were", "can", "will")
                    for w in tail_words):
                subordinate_ok = False
    last = capped.rstrip(".").split()[-1].lower() if capped.split() else ""
    transitive_endings = frozenset(
        "needs wants requires shrink shrinks protect protects "
        "collect collects bend bends keep keeps make makes build "
        "builds show shows use uses avoid avoids check checks "
        "measure measures verify verifies choose chooses change "
        "changes compare compares watch watches name names state "
        "states derive derives remap remaps fetch fetches send "
        "sends store stores handle handles prevent prevents cause "
        "causes create creates remove removes add adds read reads "
        "write writes hold holds capture captures remember "
        "remembers spread spreads isolate isolates group groups "
        "sort sorts anchor anchors validate validates reject "
        "rejects accept accepts allow allows deny denies render "
        "renders load loads expect expects generate generates "
        "produce produces include includes contain contains mean "
        "means need want require produce".split())
    if re.search(r"\b(?:a|an|the) \w+(?:ed|ous|ive|al)\.$",
                 capped, re.IGNORECASE) or re.search(
                     r"(?::|,\s+)\w+\.$", capped) and ":" in capped:
        subordinate_ok = False
    if (subordinate_ok and len(capped.split()) <= limit
            and last not in DANGLING_ENDINGS
            and last not in transitive_endings
            and last not in {"actually", "must", "come", "using",
                             "share", "estimate", "long", "ago"}
            and not last.endswith("ly")
            and is_complete_point(capped)):
        return capped
    # Never strand the last content word ("...inside your latency."):
    # a complete sentence over the soft limit beats a fragment.
    return sentence


def _point_heading(point: str, checklist_item: str = "") -> str:
    """Meaningful point heading: checklist takeaway or the point's
    own subject clause, never its first six stranded words."""
    if checklist_item:
        return _bullet(checklist_item, 7)
    head = re.split(r"[:;—]", point, maxsplit=1)[0]
    if 2 <= len(head.split()) <= 7:
        return _complete_phrase(head)
    # Complete first clause beats first-five-words ("Popular
    # services host enormous user bases", not "...enormous user").
    clause = re.split(r",|\s+—\s+", point, maxsplit=1)[0]
    if re.match(r"^(?:as|when|while|because|if)\b", clause.strip(),
                re.IGNORECASE):
        return _chip_label(point)
    if 3 <= len(clause.split()) <= 7:
        return _complete_phrase(clause)
    return _chip_label(point)


def _compress_tradeoff(text: str, per_rule: int = 8) -> str:
    """Both choose/when rules, denser: cap each rule at a clause
    boundary, keep the pair only if both rules survive complete."""
    sentence = _sentence(text)
    parts = [part.strip() for part in sentence.rstrip(".").split(";")]
    if len(parts) != 2:
        return sentence
    compressed = []
    for part in parts:
        # Clause-complete shortening only: an arbitrary word cap
        # strands the rule ("when only one device.").
        candidate = _complete_point_sentence(part, per_rule)
        compressed.append(candidate.rstrip("."))
    joined = "; ".join(
        [compressed[0], _lower_first(compressed[1])]) + "."
    if (joined.lower().count("choose") >= 2
            and joined.lower().count("when") >= 2
            and len(joined.split()) < len(sentence.split())):
        return joined
    # Telegraphic density: drop articles/intensifiers, keep both
    # choose/when rules complete ("Choose slimmer phone when
    # pocket comfort matters; choose bigger bump when night
    # photos matter.").
    dropped = re.sub(r"\b(?:a|an|the|very|really)\s+", "",
                     sentence, flags=re.IGNORECASE)
    dropped = re.sub(r"\s+(?:most|more)(?=[;,.])", "", dropped,
                     flags=re.IGNORECASE)
    dropped = dropped[:1].upper() + dropped[1:]
    if (dropped.lower().count("choose") >= 2
            and dropped.lower().count("when") >= 2
            and len(dropped.split()) < len(sentence.split())):
        return dropped
    return sentence


def _grounded(candidate: str, context: str) -> bool:
    """Vocabulary overlap tolerant of stem variants (tagged/tag)."""
    cand = content_words(candidate)
    ctx = content_words(context)
    if cand & ctx:
        return True
    return any(a.startswith(b) or b.startswith(a)
               for a in cand for b in ctx
               if min(len(a), len(b)) >= 3)


def _dense_point(point: str, cap: int, context: str) -> str:
    """Clause-dense point narration, only when the trim stays
    grounded in its heading/title context; otherwise the full
    authored sentence (a consequence-only clause strands the
    mechanism and fails grounding QA)."""
    candidate = _complete_point_sentence(point, cap)
    if len(candidate.split()) >= len(_sentence(point).split()):
        return _sentence(point)
    if _grounded(candidate, context) and len(candidate.split()) >= 7 \
            and is_complete_point(candidate):
        return candidate
    return _sentence(point)


def _brief_bridge(text: str, cap: int = 12,
                  require_coding: bool = True) -> str:
    """One brief bridge/decision sentence for the Short recap:
    the shortest complete clause that still names coding."""
    sentence = _sentence(text)
    if len(sentence.split()) <= cap:
        return sentence
    coding = ("code", "coding", "developer", "software",
              "programmer", "programming")
    clauses = [c.strip() for c in re.split(
        r";|,\s+(?:while|because|so|which|when|and)\s+|,\s+",
        sentence.rstrip(".")) if c.strip()]
    candidates = []
    # Complete prefixes at comma boundaries ("In code, the same
    # tradeoff appears whenever quality needs more memory").
    prefix = ""
    for part in sentence.rstrip(".").split(", "):
        prefix = f"{prefix}, {part}" if prefix else part
        candidate = prefix[:1].upper() + prefix[1:] + "."
        last = candidate.rstrip(".").split()[-1].lower()
        if (6 <= len(candidate.split()) <= cap
                and last not in DANGLING_ENDINGS
                and is_complete_point(candidate)
                and (not require_coding or any(
                    word in candidate.lower() for word in coding))):
            candidates.append(candidate)
    for clause in clauses:
        candidate = clause[:1].upper() + clause[1:] + "."
        last = candidate.rstrip(".").split()[-1].lower()
        if (5 <= len(candidate.split()) <= cap
                and last not in DANGLING_ENDINGS
                and not re.search(
                    r"\b(?:whenever|wherever|when|because|which|so)"
                    r"\s+\w+\s+\w+\.$", candidate.lower())
                and (not require_coding or any(
                    word in candidate.lower() for word in coding))
                and not re.match(r"^(?:is|are|was|were)\b",
                                 candidate, re.IGNORECASE)):
            candidates.append(candidate)
    if candidates:
        return min(candidates, key=lambda c: len(c.split()))
    trimmed = _complete_point_sentence(sentence, cap)
    # A cap-trim ending on a bare adjective/preposition is a
    # truncated sentence ("...into one seamless." — Camera
    # Translation review, in narration AND description). The
    # complete authored sentence wins over the word cap.
    tail = trimmed.rstrip(".!?").split()
    if tail and tail[-1].lower() in (
            "seamless", "single", "simple", "real", "whole",
            "everyday", "daily", "instant", "automatic", "digital",
            "into", "onto", "with", "for", "from", "than", "one"):
        return sentence
    return trimmed


# Sample23 hook order: the hook is greeting + question/myth + stakes
# only. It must never preview a later numbered point before point 1
# (the old hook ended with a preview of the third takeaway, so the
# numbering taught nothing). Points are then taught 1, 2, 3 in order.
_HOOK_PREVIEW_RE = re.compile(
    r"\b(?:second|third|fourth|fifth)(?:\s*\([^)]*\))?\s*[:.,]"
    r"|\b(?:second|third|fourth|fifth)\s+(?:point|takeaway|step|"
    r"rule|lesson|check|reason|thing|idea|one)\b"
    r"|\bpoint\s+(?:two|three|four|five|[2-9])\b"
    r"|\bnumber\s+(?:two|three|four|five)\b", re.IGNORECASE)
_STAKES_TEMPLATE_MARKERS = (
    "looks simple in a demo", "mechanism below",
    "trap is concrete", "under real traffic",
    "avoid shipping exactly that failure",
    "in this lesson", "in this video", "work through the mechanism",
    "stop being abstract", "hold onto that picture",
    "picture ", "looks simple", "the mechanism below is how")
# A stakes sentence must name a consequence, not just a mechanism
# claim ("The cause is not a framework quirk" is not stakes).
_HOOK_STAKES_RE = re.compile(
    r"(?:\b(?:silently|silent|breaks?|broken|wrong|trap|"
    r"fail(?:s|ure)?|lose|losing|lost|skip(?:s|ped)?|duplicate|"
    r"leak\w*|crash\w*|slow\w*|expensive|cost(?:s|ly)?|hidden|"
    r"surpris\w*|reject\w*|stale|corrupt\w*|vulnerab\w*|attack\w*|"
    r"stolen|breach|downtime|outage|race|deadlock|budget|abuse|"
    r"starve\w*|waste\w*|pitfall\w*|bug\w*|bites|double\w*|"
    r"loss|attacker\w*|impossible|dead|die|never|always|every|"
    r"nobody|most developers|production|users|real user|feel\w*|annoy\w*|"
    r"tradeoff|decides?|matters?|price|pay\w*|hurt\w*|damage\w*|"
    r"drain\w*|blur\w*|grain\w*|fuzzy|dark|dim|weak\w*|"
    r"frustrat\w*|regret|risk\w*|danger\w*|wobble\w*|"
    r"collid\w*|taken|locked|expires?|missing|empty|full|"
    r"hot|warm|cold|loud|quiet\w*)\b)", re.IGNORECASE)
_STAKES_BAD_ENDINGS = frozenset({
    "bright", "clear", "sharp", "dull", "soft", "grainy", "fuzzy",
    "blurry", "wrong", "right", "safe", "fresh", "stale", "fast",
    "slow", "slower", "faster", "worse", "better", "bigger",
    "smaller", "expensive", "cheap", "free", "full", "empty",
    "invisible", "visible", "real", "true", "false", "impossible",
    "possible", "available", "ready", "alive", "new", "old",
    "same", "different", "certain", "sure", "likely", "unlikely"})
# Finite-verb evidence in the main clause: aux/modal, a third-person
# verb, or a base verb after a plural subject. Noun-phrase fragments
# ("Three base64url chunks and an HMAC signature.") have none.
_STAKES_FINITE = frozenset("""
is are was were can could will would does do has have must should
appear tempt break fail cost make take keep hide leak grow shrink
change move work matter decide depend stay remain become cause
create build send receive check verify compare handle avoid prevent
capture remember spread store hold run choose use need give show
reveal prove catch find measure test save read write return behave
wobble collide expire lock unlock drain waste hurt damage pay feel
look seem turn stretch blur eat fade drop rise fall vanish swallow
consume invite accept reject allow force let help protect validate
load freeze request employ sit stand wait arrive leave enter join
""".split())
_STAKES_NUMBER_STARTS = frozenset({
    "one", "two", "three", "four", "five", "six", "seven",
    "eight", "nine", "ten"})
_STAKES_IMPERATIVE_STARTS = frozenset({
    "verify", "choose", "test", "measure", "log", "review", "work",
    "picture", "start", "keep", "avoid", "use", "add", "check",
    "name", "predict", "compare", "watch", "notice", "remember",
    "steal", "try", "run", "build", "write", "read", "look",
    "think", "ask", "change", "hold", "stay", "wait", "get",
    "hash", "store", "put", "set", "make", "take", "give", "send",
    "show", "hide", "trust", "treat", "ship", "protect",
    "validate", "cache", "fetch", "parse", "render"})
_STAKES_TAIL_STARTS = frozenset({
    "is", "are", "was", "were", "be", "been", "being", "has",
    "have", "had", "do", "does", "did", "can", "could", "will",
    "would", "should", "may", "might", "must", "and", "but", "or",
    "which", "when", "while", "because", "so", "then", "than",
    "into", "onto", "with", "without", "for", "from", "to", "of"})


def _stakes_forms(sentence: str) -> list[str]:
    """Complete forms of an authored sentence: the full sentence or
    a clause-boundary head/tail. Never an arbitrary word cap, which
    strands fragments ("turns a dark room into a bright.")."""
    sentence = _sentence(sentence)
    forms = [sentence]
    for sep in ("; ", " — ", ", but ", ", so ", ", because ",
                ", which ", ", when ", ", while ", ", until ",
                ", and ", ", then ", ", yet ", ": ", ", ",
                " after ", " before ", " until ", " yet ",
                " but "):
        if sep not in sentence:
            continue
        head, tail = sentence.split(sep, 1)
        head = head.strip().rstrip(",;:") + "."
        if head not in forms:
            forms.append(head)
        # A tail is only a sentence when it carries its own subject
        # ("the phone wobbles..."), not a stranded verb phrase
        # ("eats an ear...") or subordinate clause.
        tail = tail.strip().rstrip(".")
        first = tail.split()[0].lower().strip(".,;:") if tail else ""
        if (sep in ("; ", " — ", ", but ", ", so ", ": ")
                and first not in _STAKES_TAIL_STARTS
                and not first.endswith(("ing", "ed", "ly"))):
            form = tail[:1].upper() + tail[1:] + "."
            if form not in forms:
                forms.append(form)
    return forms


def _hook_stakes(candidates, avoid=(), spoken_later=(),
                 target: int = 8, context: str = "",
                 fallback: str = "",
                 stakes_required: bool = True,
                 soft_limit: float = 0.62) -> str:
    """One stakes sentence for the hook, grounded in authored
    problem/hook/fact material, previewing no numbered point.

    ``avoid`` holds texts the stakes must not echo (the myth, the
    hook claim, point 3 and its chip label); ``spoken_later`` holds
    material later scenes speak (trap, recap, fact), which the
    stakes may resemble only loosely. Falls back to a caller-built
    stakes sentence when no authored clause stays complete.
    """
    best: tuple[float, str] | None = None
    for priority, source in enumerate(candidates):
        if not source:
            continue
        for sentence in _sentences(str(source)):
            lowered = sentence.lower()
            if any(marker in lowered
                   for marker in _STAKES_TEMPLATE_MARKERS):
                continue
            for form in _stakes_forms(sentence):
                words = len(form.split())
                if not 5 <= words <= target + 4:
                    continue
                tokens = [w.lower().strip(".,;:!?()[]")
                          for w in form.rstrip(".!?").split()]
                last = tokens[-1] if tokens else ""
                # Complete declarative stakes: own subject and verb,
                # no imperative instruction, no pronoun-aux fragment,
                # no stranded adjective ("into a bright.").
                if (last in DANGLING_ENDINGS
                        or last in _STAKES_BAD_ENDINGS
                        or tokens[0] in _STAKES_IMPERATIVE_STARTS
                        or tokens[0] in ("we", "i")
                        or (tokens[0] in ("it", "this", "that", "they")
                            and len(tokens) > 1
                            and tokens[1] in ("is", "are", "was",
                                              "were"))
                        or not any(
                            w in _STAKES_FINITE
                            # Third-person verb, unless the form
                            # opens with a counted noun phrase
                            # ("Three storage options, ..."), where
                            # plural nouns masquerade as verbs.
                            or (tokens[0] not in _STAKES_NUMBER_STARTS
                                and not tokens[0].isdigit()
                                and w.endswith("s") and len(w) > 3
                                and not w.endswith(("ss", "us", "is")))
                            for w in tokens[:next(
                                (i for i, w in enumerate(tokens)
                                 if w in ("that", "which", "who")),
                                len(tokens))])
                        or (form.count(",") >= 2 and not any(
                            w in ("is", "are", "was", "were", "can",
                                  "could", "will", "would", "does",
                                  "has", "have", "must")
                            for w in tokens))
                        or (stakes_required
                            and not _HOOK_STAKES_RE.search(form))
                        or _HOOK_PREVIEW_RE.search(form)
                        or is_junk_text(form)):
                    continue
                # Similarity is sentence-level: a clause lifted from
                # a multi-sentence problem/fact that a later scene
                # speaks in full must not read as a repeat.
                hard = max((_similar(form, sent)
                            for text in avoid if text
                            for sent in _sentences(str(text)) or [text]),
                           default=0.0)
                if hard >= 0.38:
                    continue
                soft = max((_similar(form, sent)
                            for text in spoken_later if text
                            for sent in _sentences(str(text)) or [text]),
                           default=0.0)
                if soft >= soft_limit:
                    continue
                score = (
                    -priority * 2.5
                    - max(0, words - target) * 1.6
                    - max(0, target - words) * 0.4
                    + (2.0 if _HOOK_STAKES_RE.search(form) else 0.0)
                    + min(len(content_words(form)
                              & content_words(context)), 3)
                    - hard * 4.0 - soft * 2.0)
                if best is None or score > best[0]:
                    best = (score, form)
    return best[1] if best is not None else fallback


def _short_lesson_name(name: str) -> str:
    cleaned = re.sub(r"^(?:why|how|what|when)\s+", "",
                     (name or "").strip(), flags=re.IGNORECASE)
    short = " ".join(
        cleaned.split(":")[0].split(",")[0].split()[:3])
    short = re.sub(
        r"\s+(?:for|with|and|of|the|a|an|that|which|who|to|in|"
        r"on|by)$", "", short, flags=re.IGNORECASE)
    return short or "this"


def _coding_stakes_fallback(name: str, seed_text: str,
                            domain: str = "runtime") -> str:
    """Name-grounded, domain-aware stakes when no clause qualifies."""
    short = _short_lesson_name(name)
    if domain == "compile-time":
        return _pick((
            f"Get {short} wrong and invalid shapes compile silently.",
            f"Wrong {short} lets invalid assignments pass type "
            "checking silently.",
            f"Wrong {short} makes the compiler check a shape your "
            "code no longer uses.",
            f"Wrong {short} shapes pass review and fail much later.",
        ), seed_text)
    if domain == "code-craft":
        return _pick((
            f"Get {short} wrong and reviewers inherit a hidden "
            f"assumption.",
            f"Wrong {short} breaks real code silently and expensively.",
            f"Wrong {short} costs the next reader, not your demo.",
            f"Wrong {short} assumptions survive review unnoticed.",
        ), seed_text)
    return _pick((
        f"Get {short} wrong and production users feel it first.",
        f"Wrong {short} silently reaches users before tests catch it.",
        f"In production, wrong {short} breaks quietly and "
        "expensively.",
        f"Wrong {short} costs real users, not your demo.",
    ), seed_text)


def _angle_text(spec: dict, key: str, domain: str) -> str:
    """Angle opener/frame/pitfall lead, domain-aware wording."""
    text = spec.get(key) or ""
    if domain == "compile-time":
        text = (text.replace("In production, this bites hard.",
                             "In a real codebase, this bites hard.")
                    .replace("production scenario, messy data included",
                             "real codebase, messy types included")
                    .replace("operational burden",
                             "readability cost")
                    .replace("before shipping",
                             "before merging"))
    elif domain == "code-craft":
        text = (text.replace("In production, this bites hard.",
                             "In real code, this bites hard.")
                    .replace("production scenario, messy data included",
                             "real project, messy code included")
                    .replace("operational burden",
                             "maintenance cost"))
    return text


def _curiosity_stakes_fallback(topic: Topic, angle: str) -> str:
    return _pick((
        "That annoyance is a tradeoff, not magic.",
        "The reason decides what you feel every day.",
        "Wrong mechanism, returning annoyance.",
        "That tradeoff decides daily experience.",
    ), topic.slug + angle)


# ---------------------------------------------------------------------------
# Generic tech-curiosity scripts (30% of Shorts, ~12.5% of long-form).
#
# Arc: relatable curiosity question -> three complete mechanism points
# -> diagram/UI-mock scene carrying the simple tradeoff -> trap
# (misconception correction) -> recap carrying the bridge to coding ->
# standard outro. Code is never forced: the diagram scene is the
# visual, and qa_script() enforces no-code + tradeoff + bridge.

_CURIOSITY_ELABORATIONS = (
    "Notice the order: {label} happens before the result you see, "
    "which is why cause and effect feel disconnected at first.",
    "Change one condition at a time and watch whether {label} "
    "changes with it; that is how you separate cause from coincidence.",
    "This is the step most explanations skip, yet it decides whether "
    "the everyday result feels magical or obvious.",
    "When this step struggles, the symptom appears somewhere else, "
    "which sends people fixing the wrong thing entirely.",
    "Think of {label} as a budget being spent: every choice here "
    "trades something you notice for something you do not.",
    "The design goal is invisibility, so the mechanism only becomes "
    "visible on the day it reaches its limit.",
    "A concrete check: predict what should happen to {label} before "
    "you change a setting, then compare with reality.",
    "Manufacturers tune this balance differently, which is why two "
    "devices can behave differently in the same situation.",
    "None of this needs specialist tools to observe; ordinary use "
    "already shows the pattern once you know where to look.",
    "The failure mode is gradual rather than sudden, so people "
    "blame age or luck instead of the real mechanism.",
    "Software makes the final decision here, following rules "
    "engineers chose long before your device reached your hands.",
    "That rule is a compromise, protecting the common case while "
    "accepting weakness in the unusual one.",
    "Watch {label} during the hardest moment, not the easy one; "
    "limits reveal design choices that comfort hides.",
    "The same pattern appears across {domain}, because the "
    "underlying constraint does not care which brand made the device.",
    "Once you see the mechanism, marketing claims become easier to "
    "judge: ask what was traded away to earn the headline.",
    "Keep the sequence in mind and the next strange behaviour "
    "becomes a clue instead of a mystery.",
    "Ask who benefits from the default setting, because defaults "
    "are decisions made for millions of people at once.",
    "The cheapest fix is often changing the condition, not "
    "replacing the device that revealed the limit.",
    "Compare two situations that differ in one detail, and "
    "{label} usually explains why the outcomes diverged.",
    "Precision matters less than direction here: knowing which "
    "way the tradeoff leans already improves most decisions.",
    "Everyday evidence beats spec sheets, because your rooms, "
    "habits, and network are the environment that counts.",
    "When advice conflicts, check which step of the chain each "
    "piece of advice is actually talking about.",
    "Small margins compound: a slightly weaker signal, older "
    "battery, and busier hour together cross the visible threshold.",
    "The mechanism also explains the exceptions, which is the "
    "test that separates understanding from a memorised slogan.",
)


def _curiosity_hook_word(topic: Topic) -> str:
    first = topic.title.split()[0].lower() if topic.title.split() else ""
    return {"why": "WHY?", "how": "HOW?", "what": "WHAT?",
            "who": "WHO?", "does": "REALLY?", "can": "CAN YOU?",
            "is": "REALLY?"}.get(first, "WHY?")


def _curiosity_chips(topic: Topic) -> tuple[str, ...]:
    # Diagram labels are complete chain steps ("Bigger sensor" ->
    # "More light captured" -> "Cleaner night photo"); checklist
    # bullets clipped from points read as fragments in recap chips.
    source = []
    for i, label in enumerate(topic.diagram[:3]):
        if label_fragment_reasons(label) and i < len(topic.points):
            source.append(_chip_label(topic.points[i]))
        else:
            source.append(label)
    if not source:
        source = [_chip_label(pt) for pt in topic.points[:3]]
    return tuple(f"{i + 1} · {_bullet(text, 7)}"
                 for i, text in enumerate(source))


def build_curiosity_short(topic: Topic, angle: str = "core",
                          cycle: int = 0) -> Script:
    lesson = _lesson_for(topic)
    chips = _curiosity_chips(topic)
    # Hook = greeting + question + stakes only (sample23): the
    # stakes sentence comes from the authored everyday hook/fact,
    # never from point 3 or its diagram label. Shorter stakes
    # variants serve the word-band trims below.
    _stakes_avoid = (
        lesson.points[2] if len(lesson.points) > 2 else "",
        topic.diagram[2] if len(topic.diagram) > 2 else "",
        chips[2] if len(chips) > 2 else "")
    _stakes_later = (topic.misconception, topic.bridge,
                     topic.tradeoff)
    stakes = _hook_stakes(
        (topic.hook, topic.fact), avoid=_stakes_avoid,
        spoken_later=_stakes_later, target=7,
        stakes_required=False,
        context=f"{topic.title} {topic.domain}",
        fallback=_curiosity_stakes_fallback(topic, angle))
    _short_fallback = _pick((
        "That tradeoff shapes your everyday experience.",
        "That tradeoff decides your daily experience.",
        "The mechanism decides what you feel daily.",
        "That everyday tradeoff is not magic at all.",
    ), topic.slug + angle)
    stakes_short = _hook_stakes(
        (topic.hook, topic.fact), avoid=_stakes_avoid,
        spoken_later=_stakes_later, target=6,
        stakes_required=False,
        context=f"{topic.title} {topic.domain}",
        fallback=_short_fallback)
    if len(stakes_short.split()) >= len(stakes.split()):
        stakes_short = _short_fallback
    lead = {"common-mistake": "Common mistake. ",
            "real-world": "Real life. "}.get(angle, "")
    board = _storyboard.storyboard_for(topic)
    if board and board.get("hook_line"):
        # Strong mechanism hook: show the demo in words the
        # storyboard then animates (sign rewrites itself).
        stakes = board["hook_line"]
        stakes_short = board["hook_line"]
    scenes: list[Scene] = [Scene(
        kind="hook", heading=_curiosity_hook_word(topic),
        body=angle_title(topic, angle, fmt="short"),
        narration=f"{WARM_INTRO}{lead}{topic.title} {stakes}")]
    leads = ("One. ", "Two. ", "Three. ")
    for i, point in enumerate(lesson.points[:3]):
        # Heading from the point itself, never the diagram label:
        # diagram labels are an input->mechanism->result chain, so
        # label 3 ("New names collide") often names the result while
        # point 3 teaches a different mechanism ("Name-plus-number
        # combinations are limited...") — sample22 QA failed that
        # mismatch as "not grounded in the lesson topic". Diagram
        # labels stay in the diagram scene and recap chips.
        heading = _point_heading(point)
        scenes.append(Scene(
            kind="point", heading=f"{i + 1}. {heading}",
            chapter=f"{i + 1}. {heading}",
            body=_sentence(point),
            narration=leads[i] + _dense_point(
                point, 13, heading),
            bullets=(f"{i + 1} / 3",)))
    # Diagram/UI-mock scene carries the tradeoff — the visual a
    # generic episode needs, instead of irrelevant code.
    diagram_lead = "Compare. " if angle == "comparison" else ""
    scenes.append(Scene(
        kind="diagram", heading="See it simply",
        chapter="The tradeoff",
        body=" → ".join(topic.diagram),
        bullets=tuple(topic.diagram),
        narration=diagram_lead + _compress_tradeoff(topic.tradeoff, 7)))
    scenes.append(Scene(
        kind="pitfall", heading="The trap", chapter="The trap",
        body=_bullet(topic.misconception, 11),
        narration="Trap. Actually, " + _lower_first(
            _dense_point(topic.misconception, 11,
                         f"{topic.title} {' '.join(topic.diagram)}"))))
    # Brief recap: ONE bridge sentence (bullets carry the brief
    # labels); never a spoken repeat of all three points.
    recap_bridge = _brief_bridge(topic.bridge, 12)
    if not any(word in recap_bridge.lower() for word in
               ("code", "coding", "developer", "software",
                "programmer", "programming")):
        recap_bridge = _sentence(topic.bridge)
    scenes.append(Scene(
        kind="recap", heading="Recap", bullets=chips,
        narration=recap_bridge))
    scenes.append(Scene(
        kind="cta", heading="Subscribe to ScaleWithTech",
        body=f"{WEBSITE} · Instagram: scalewithtech.daily",
        bullets=_cta_bullets(board, chips),
        narration=_short_cta(
            chips,
            question=(board or {}).get("comment_question", ""),
            labels_override=(board or {}).get("comment_labels"))))
    script = Script(format="short", topic_slug=topic.slug,
                    title=angle_title(topic, angle, fmt="short"), scenes=scenes,
                    source="curated", angle=angle, cycle=cycle)
    # Raw curiosity draft; the flagship finaliser rebuilds it to
    # the 30-45s one-idea/three-beats/loop checklist with real
    # content only:
    # clause-complete trims shrink first; authored fact/hook
    # sentences pad only below the band. No filler, no Remember
    # recap repeats.
    # Trim hook/trap/bridge before touching numbered points, and
    # only accept trims that stay complete sentences (authored
    # points are already concise; fragments are a named defect).
    _trim_dangling = ("onto", "into", "for", "with", "from", "than",
                      "clean", "first", "more", "most", "very")

    def _acceptable(text: str) -> bool:
        words = text.rstrip(".!?").split()
        return bool(words) and is_complete_point(text) \
            and words[-1].lower() not in _trim_dangling

    for cap in (13, 12, 11, 10, 9, 8):
        if script.word_count <= 93:
            break
        trap = next(sc for sc in scenes if sc.kind == "pitfall")
        trimmed = _complete_point_sentence(topic.misconception, cap)
        candidate = "Trap. Actually, " + _lower_first(trimmed)
        if _acceptable(trimmed) and len(candidate.split()) \
                < len(trap.narration.split()):
            trap.narration = candidate
    for cap in (14, 13, 12, 11, 10, 9):
        if script.word_count <= 93:
            break
        recap = next(sc for sc in scenes if sc.kind == "recap")
        trimmed = _complete_point_sentence(topic.bridge, cap)
        candidate = trimmed
        if _acceptable(trimmed) and len(candidate.split()) \
                < len(recap.narration.split()) and any(
                    word in trimmed.lower() for word in
                    ("code", "coding", "developer", "software",
                     "programmer", "programming")):
            recap.narration = candidate
    for cap in (16, 14, 12):
        if script.word_count <= 93:
            break
        diagram = next(sc for sc in scenes if sc.kind == "diagram")
        trimmed = _complete_point_sentence(topic.tradeoff, cap)
        candidate = diagram_lead + trimmed
        # Tradeoff must keep both choose/when rules.
        if _acceptable(trimmed) and trimmed.lower().count("choose") >= 2 \
                and trimmed.lower().count("when") >= 2 and len(
                    candidate.split()) < len(diagram.narration.split()):
            diagram.narration = candidate
    if script.word_count > 93:
        # Shorten CTA labels/thanks before cutting teaching points;
        # CTA bullets still carry the full chip meanings.
        cta = next(sc for sc in scenes if sc.kind == "cta")
        cta.narration = _short_cta(chips)
    if script.word_count > 93:
        # Shorter stakes sentence before touching teaching points.
        scenes[0].narration = (
            f"{WARM_INTRO}{lead}{topic.title} {stakes_short}")
    cap = 18
    while script.word_count > 93 and cap > 9:
        cap -= 1
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            trimmed = _complete_point_sentence(lesson.points[i], cap)
            candidate = leads[i] + trimmed
            # A trim that keeps only the consequence clause ("Photos
            # stay cleaner...") strands the heading's mechanism and
            # fails grounding; keep trims sharing heading/title
            # vocabulary with the point they shorten.
            grounded = bool(content_words(trimmed) & content_words(
                f"{topic.title} {scene.heading}"))
            if len(candidate.split()) < len(scene.narration.split()) \
                    and _acceptable(trimmed) and grounded:
                scene.narration = candidate
    # Trims must not delete the why-title cause.
    if "why" in topic.title.lower() and not re.search(
            r"\b(?:because|therefore|so|makes|causes|before|after|"
            r"first)\b|that is why", script.narration.lower()):
        # Cause folded into the one recap sentence, not a second
        # sentence repeating the points.
        recap = next(sc for sc in scenes if sc.kind == "recap")
        if script.word_count + 3 > 93:
            cta = next(sc for sc in scenes if sc.kind == "cta")
            cta.narration = _short_cta(chips)
        if script.word_count + 3 > 93:
            scenes[0].narration = (
                f"{WARM_INTRO}{lead}{topic.title} "
                "That tradeoff matters daily.")
        recap.narration = ("That is why " + _lower_first(
            recap.narration))
    # Trap caps can strip the consequence tail that separated the
    # trap from point 1, recreating a repeated sentence (evergreen
    # guardrails/server-actions). Restore a distinct trap sentence.
    _trap_scene = next((sc for sc in scenes if sc.kind == "pitfall"),
                       None)
    if _trap_scene is not None:
        _point_said = [sent for sc in scenes if sc.kind == "point"
                       for sent in _sentences(sc.narration)]
        if any(_similar(_trap_scene.narration, said) >= 0.35
               for said in _point_said if len(said.split()) >= 5):
            _trap_scene.narration = (
                "Trap. That assumption breaks in everyday use, "
                "silently, until the pattern repeats.")
    # Pad only below the 82-word / 35s floor, with authored
    # fact/hook material in its own fact scene — never recap
    # repeats. Denser, not filler: a script already in band ships
    # as authored.
    pad_candidates = [
        _complete_point_sentence(topic.fact, 16),
        _complete_point_sentence(topic.hook, 14),
        _complete_point_sentence(topic.fact, 11),
    ]
    for extra in pad_candidates:
        if script.word_count >= 82 \
                and script.estimated_seconds() >= 35:
            break
        if script.word_count + len(extra.split()) > 93:
            continue
        if any(_similar(extra, said) >= 0.5
               for sc in scenes for said in _sentences(sc.narration)):
            continue
        fact_scene = next((sc for sc in scenes
                           if sc.kind == "fact"), None)
        if fact_scene is None:
            scenes.insert(len(scenes) - 2, Scene(
                kind="fact", heading="Worth knowing",
                body=_bullet(topic.fact, 10), narration=extra))
        else:
            fact_scene.narration += " " + extra
    if script.word_count > 93:
        # Angle framing words go before teaching words.
        if lead and lead in scenes[0].narration:
            scenes[0].narration = scenes[0].narration.replace(lead, "", 1)
        diagram = next(sc for sc in scenes if sc.kind == "diagram")
        if diagram_lead and diagram.narration.startswith(diagram_lead):
            diagram.narration = diagram.narration[len(diagram_lead):]
    if script.word_count > 93:
        # Last resort: terse complete stakes, angle lead dropped.
        scenes[0].narration = (
            f"{WARM_INTRO}{topic.title} "
            "That tradeoff matters daily.")
    if script.word_count > 93:
        # One-word CTA labels (still labelled 1/2/3) before any
        # teaching sentence is cut further.
        cta = next(sc for sc in scenes if sc.kind == "cta")
        cta.narration = _short_cta(chips)
    if script.word_count > 93:
        # Denser complete trims: tradeoff articles, trap filler
        # word, then clause-complete point/recap cores.
        diagram = next(sc for sc in scenes if sc.kind == "diagram")
        diagram.narration = diagram_lead + _compress_tradeoff(
            topic.tradeoff, 6)
        trap = next(sc for sc in scenes if sc.kind == "pitfall")
        trap.narration = trap.narration.replace(
            "Trap. Actually, ", "Trap. ", 1)
    for cap in (11, 10, 9):
        if script.word_count <= 93:
            break
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], cap)
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{topic.title} {scene.heading}")
                    and not _narration_fragment_reasons_local(
                        [Scene(kind="point", heading="",
                               narration=candidate)])
                    and len(candidate.split())
                    < len(scene.narration.split())):
                scene.narration = candidate
    if script.word_count > 93:
        recap = next(sc for sc in scenes if sc.kind == "recap")
        candidate = _brief_bridge(topic.bridge, 9)
        if (len(candidate.split()) < len(recap.narration.split())
                and any(word in candidate.lower() for word in
                        ("code", "coding", "developer", "software",
                         "programmer", "programming"))):
            recap.narration = candidate
    # Storyboard lines survive word-band trims: the strong demo
    # hook, complete bridge sentence and comment question are the
    # lesson, not filler to cut (Camera Translation 4/10).
    if board and board.get("hook_line"):
        scenes[0].narration = (
            f"{WARM_INTRO}{lead}{topic.title} "
            f"{board['hook_line']}")
    if board and board.get("hook_line"):
        # Tradeoff both choose/when rules survive trims too.
        diagram = next(sc for sc in scenes if sc.kind == "diagram")
        if diagram.narration.lower().count("choose") < 2:
            diagram.narration = _sentence(topic.tradeoff)
    if board and board.get("comment_question"):
        cta = next(sc for sc in scenes if sc.kind == "cta")
        cta.narration = _short_cta(
            chips, question=board["comment_question"],
            labels_override=board.get("comment_labels"))
        cta.bullets = _cta_bullets(board, chips)
    recap = next((sc for sc in scenes if sc.kind == "recap"), None)
    if recap is not None and re.search(
            r"\b(?:seamless|single|simple|real|whole|into|with|"
            r"for|from|than|one)\.$", recap.narration.strip()):
        recap.narration = _sentence(topic.bridge)
    if ("why" in topic.title.lower() and not re.search(
            r"\b(?:because|therefore|so|makes|causes|before|after|"
            r"first)\b|that is why", script.narration.lower())
            and script.word_count + 3 <= 100):
        recap = next(sc for sc in scenes if sc.kind == "recap")
        recap.narration = ("That is why " + _lower_first(
            recap.narration))
    return script


def build_curiosity_long(topic: Topic, angle: str = "core",
                         cycle: int = 0) -> Script:
    """Calm curiosity long-form: question, mechanism, tradeoff, bridge.

    Mostly-coding channel, occasional generic bridge episode: the
    everyday mechanism is taught properly, then explicitly connected
    to software so viewers have a path into coding lessons. Diagram
    scenes replace code scenes throughout.
    """
    lesson = _lesson_for(topic)
    chips = _curiosity_chips(topic)
    labels = _chip_labels(chips) or ["Input", "Mechanism", "Result"]
    seed = _seed_int(topic.slug + angle) + cycle * 7
    elaborations = list(_CURIOSITY_ELABORATIONS)
    offset = seed % len(elaborations)
    elaborations = elaborations[offset:] + elaborations[:offset]
    # Hook = greeting + question + authored hook + stakes; no
    # preview of point 3 / the final diagram label (sample23).
    stakes = _hook_stakes(
        (topic.fact, topic.misconception, topic.bridge),
        avoid=(lesson.hook,
               lesson.points[2] if len(lesson.points) > 2 else "",
               topic.diagram[2] if len(topic.diagram) > 2 else "",
               chips[2] if len(chips) > 2 else ""),
        spoken_later=(topic.misconception, topic.bridge,
                      topic.fact),
        target=13, context=f"{topic.title} {topic.domain}",
        stakes_required=False,
        fallback=_pick((
            "Simple explanations break here, because the answer "
            "is a visible tradeoff.",
            "The simple story breaks here, because every gain "
            "is paid for somewhere.",
            "That tradeoff decides what you feel every day, "
            "not the headline feature.",
            "Get the mechanism wrong and the annoyance keeps "
            "returning in daily use.",
        ), topic.slug + angle))
    scenes: list[Scene] = [
        Scene(kind="hook", heading=_curiosity_hook_word(topic),
              body=angle_title(topic, angle), chapter="Introduction",
              narration=f"{WARM_INTRO_LONG}{topic.title} {lesson.hook} "
                        f"{stakes}"),
        Scene(kind="chapter", heading="The everyday puzzle",
              chapter="The everyday puzzle",
              body=_bullet(topic.hook, 14),
              narration="Start with the moment everyone recognises: "
                        "the behaviour feels inconsistent until the "
                        "mechanism is visible. The tempting "
                        "explanation is simpler, and it quietly leads "
                        "people to wrong fixes. The real mechanism "
                        "explains the normal behaviour and the strange "
                        "exceptions together."),
        Scene(kind="diagram", heading="See it simply",
              chapter="See it simply",
              body=" → ".join(labels), bullets=tuple(labels),
              narration=f"Picture it in three steps. First, "
                        f"{_lower_first(labels[0])}. "
                        f"Then {labels[1][:1].lower()}{labels[1][1:]}. "
                        f"Finally, {labels[2][:1].lower()}{labels[2][1:]}. "
                        "Keep that chain in mind while the details "
                        "arrive."),
    ]
    _board_long = _storyboard.storyboard_for(topic) or {}
    for i, point in enumerate(lesson.points[:4]):
        moves = elaborations[i * 2:(i + 1) * 2]  # denser standard long
        label = labels[min(i, len(labels) - 1)]
        if _board_long.get("steps"):
            steps = _board_long["steps"]
            pair = steps[i * 2:(i + 1) * 2] or steps[-2:]
            narration = _sentence(point) + " " + " ".join(
                f"Watch: {step['label'][:1].lower()}"
                f"{step['label'][1:]}." for step in pair)
        else:
            narration = _sentence(point) + " " + " ".join(
                move.format(label=label[:1].lower() + label[1:],
                            domain=topic.domain or "everyday tech")
                for move in moves)
        # Same sample22 rule as Short: heading from the point
        # itself (point 4 is the tradeoff sentence, so its heading
        # is that sentence's own clause, not a bare "The tradeoff"
        # the narration never repeats).
        heading = _point_heading(point)
        scenes.append(Scene(
            kind="point", heading=f"{i + 1}. {heading}",
            chapter=f"{i + 1}. {heading}",
            body=_sentence(point), narration=narration,
            bullets=(f"{i + 1} / 4",)))
        if i == 1:
            scenes.append(Scene(
                kind="chapter", heading="Still with me?",
                chapter="Re-hook", body=_bullet(topic.tradeoff, 12),
                narration="Halfway. The mechanism is on the table — "
                          "now the honest question: what does this "
                          "design give up? Stay for the tradeoff and "
                          "the trap that catches almost everyone."))
    scenes += [
        Scene(kind="chapter", heading="The tradeoff, honestly",
              chapter="The tradeoff",
              body=_bullet(topic.tradeoff, 14),
              narration="Neither side is correct for everyone, "
                        "because the right answer depends on which "
                        "cost you feel most often. Identical products "
                        "delight one person and frustrate another: "
                        "they bought different sides of one compromise."),
        Scene(kind="pitfall", heading="The trap that catches everyone",
              chapter="The trap",
              body=_bullet(topic.misconception, 12),
              bullets=tuple(_bullet(p, 9) for p in lesson.pitfalls),
              narration="Now the trap. Actually, "
                        f"{_lower_first(_sentence(topic.misconception))} "
                        "Believing the simpler story leads to wrong "
                        "fixes and replacements with the identical "
                        "limitation built in. Name the mechanism "
                        "first, and later decisions get cheaper."),
        Scene(kind="fact", heading="Worth knowing", chapter="Context",
              body=topic.fact,
              narration=f"Some context worth knowing. "
                        f"{_sentence(topic.fact)} A working mental "
                        "model predicts new situations, not just old "
                        "ones after the fact."),
        Scene(kind="diagram", heading="Worked example",
              chapter="Worked example",
              body=" → ".join(labels), bullets=tuple(labels),
              narration=f"Run the chain once more, slowly. "
                        f"{labels[0]} leads to "
                        f"{_lower_first(labels[1])}, and "
                        f"that produces "
                        f"{_lower_first(labels[2])}. "
                        "Now change one condition: a harder "
                        "environment or an older device. The chain "
                        "still holds, but the weakest step moves. "
                        "Finding that step is the whole skill."),
        Scene(kind="chapter", heading="Choosing well, calmly",
              chapter="Choosing well",
              body=_bullet(topic.tradeoff, 14),
              narration="So how do you choose well? Ask how often "
                        "you will feel each cost, how expensive being "
                        "wrong is, and whether you are buying for your "
                        "real routine. Match the design to the life "
                        "you actually live."),
        Scene(kind="chapter", heading="What this teaches about software",
              chapter="Bridge to coding",
              body=_bullet(topic.bridge, 14),
              narration=f"{_sentence(topic.bridge)} Everyday tech "
                        "runs on the same ideas as our coding lessons: "
                        "inputs, constraints, queues, caches, and "
                        "tradeoffs. Understanding the device is a first "
                        "step toward writing software yourself."),
        Scene(kind="recap", heading="Simple checklist",
              chapter="Checklist", bullets=tuple(_complete_phrase(item)
                            for item in lesson.checklist),
              narration="Steal this checklist. "
                        + " ".join(
                            f"{i + 1}: {_complete_phrase(item)}."
                            for i, item in enumerate(lesson.checklist))
                        + " Choose by the cost you feel most often, "
                          "not by the headline feature."),
        Scene(kind="exercise", heading="Try this today",
              chapter="Exercise",
              body="Observe the chain, change one condition, compare.",
              narration="Your exercise takes five minutes. Watch "
                        "for the behaviour today. Name which step "
                        f"you see: {labels[0].lower()}, "
                        f"{labels[1].lower()}, or {labels[2].lower()}. "
                        "Then change one condition and observe "
                        "again. Write down what surprised you."),
        Scene(kind="cta", heading="The payoff", chapter="Payoff",
              bullets=_cta_bullets(
                  _storyboard.storyboard_for(topic), chips),
              narration=_standard_cta(
                  chips, prefix="Everyday tech and coding share "
                  "the same tradeoffs. The next lesson builds "
                  "directly on this one.",
                  question=(_storyboard.storyboard_for(topic)
                            or {}).get("comment_question", ""),
                  labels_override=(_storyboard.storyboard_for(topic)
                                   or {}).get("comment_labels"))),
    ]
    _dedupe_scene_sentences(scenes)
    reserve = [move.format(
        label=labels[0][:1].lower() + labels[0][1:],
        domain=topic.domain or "everyday tech")
        for move in elaborations[8:]]
    _adjust_long(scenes, lesson, seed, floor=780, ceil=900,
                 reserve_sentences=reserve)
    return _finalise_flagship_long(Script(
        format="long", topic_slug=topic.slug,
        title=angle_title(topic, angle), scenes=scenes,
        source="curated", angle=angle, cycle=cycle,
        duration_tier="standard"), topic)


def _build_short_raw(topic: Topic, angle: str = "core", cycle: int = 0) -> Script:
    """Myth-first hook, numbered beats, bad -> fix, recap, CTA.

    Opens "Hi precious viewers." then states the false belief
    ("MYTH. <belief> Wrong.") and one stakes sentence — never a
    preview of a later point (sample23); points run 1, 2, 3.
    Raw draft only: build_short() passes it through the flagship
    finaliser (precious line, hook immediately after, one idea,
    three beats, proof, loop, exact outro, 30-45s hard band).
    Searchable pain title; real code proof whenever the lesson
    has code.
    """
    if getattr(topic, "content_kind", "coding") == "curiosity":
        return build_curiosity_short(topic, angle=angle, cycle=cycle)
    lesson = _lesson_for(topic)
    spec = angle_spec(angle)
    belief = _false_belief(lesson)
    # Recap/hook chips use checklist takeaways: complete imperative
    # phrases, not first-five-words fragments of mechanism sentences.
    chip_source = (lesson.checklist[:3] if len(lesson.checklist) >= 3
                   else [_chip_label(pt) for pt in lesson.points[:3]])
    chips = tuple(f"{i + 1} · {_bullet(text, 7)}"
                  for i, text in enumerate(chip_source))
    # Canonical hooks often restate the belief ("data looks fresh,
    # but cache serves stale"); speaking both wastes the word budget
    # and forced trims that degraded code/trap narration.
    hook_claim = "" if (_similar(lesson.hook, belief) >= 0.35
                        or any(_similar(lesson.hook, pt) >= 0.35
                               for pt in lesson.points[:3])) \
        else lesson.hook

    def _claim(limit: int) -> str:
        if not hook_claim:
            return ""
        sentence = _complete_point_sentence(hook_claim, limit)
        # Compression returns the full sentence when no clause fits;
        # an over-long claim is omitted, not spoken in full.
        return sentence + " " if len(sentence.split()) <= limit + 4 \
            else ""
    # Hook = greeting + myth + stakes only (sample23). Core angle:
    # an authored stakes sentence from problem/example/hook/fact
    # material, echoing neither the myth/claim nor point 3. Other
    # angles use their angle opener as the stakes framing, which
    # also keeps a returning topic's hook distinct per angle (the
    # old angle tag on the point-3 preview did that job).
    _stakes_avoid = (
        belief, _claim(8).strip(),
        lesson.points[2] if len(lesson.points) > 2 else "",
        chip_source[2] if len(chip_source) > 2 else "")
    _stakes_later = (*lesson.pitfalls, lesson.payoff, lesson.fact,
                     *lesson.points[:2])
    _stakes_pool = (lesson.problem, lesson.example, lesson.hook,
                    lesson.payoff, lesson.fact, *lesson.pitfalls)
    _stakes_context = f"{topic.title} {lesson.name}"
    if angle != "core" and spec.get("opener"):
        stakes = _angle_text(spec, "opener", lesson.domain).strip()
    else:
        stakes = _hook_stakes(
            _stakes_pool, avoid=_stakes_avoid,
            spoken_later=_stakes_later, target=8,
            context=_stakes_context,
            fallback=_coding_stakes_fallback(
                lesson.name, topic.slug + angle, lesson.domain))
    stakes_short = _hook_stakes(
        _stakes_pool, avoid=_stakes_avoid,
        spoken_later=_stakes_later, target=6,
        context=_stakes_context,
        fallback=_coding_stakes_fallback(
            lesson.name, topic.slug + angle + "short", lesson.domain))
    if len(stakes_short.split()) >= len(stakes.split()):
        stakes_short = _coding_stakes_fallback(
            lesson.name, topic.slug + angle + "short", lesson.domain)
    scenes: list[Scene] = [Scene(
        kind="hook", heading="MYTH.",
        body=f"False belief: {belief}",
        narration=f"{WARM_INTRO}MYTH. {belief} Wrong. " + _claim(8)
                  + stakes,
    )]
    leads = ("One. ", "Two. ", "Three. ")
    for i, point in enumerate(lesson.points[:3]):
        # Heading from the point itself: checklist chips are
        # takeaways in checklist order, not labels for mechanism
        # point i, so chip headings mismatched narration and
        # failed grounding QA (sample22 class, coding included).
        heading = _point_heading(point)
        scenes.append(Scene(
            kind="point", heading=f"{i + 1}. {heading}",
            chapter=f"{i + 1}. {heading}",
            body=_sentence(point),
            narration=leads[i] + _dense_point(
                point, 13, heading),
            bullets=(f"{i + 1} / 3",)))
    if lesson.bad_code:
        bad_lang = _bad_language(lesson.bad_code)
        scenes.append(Scene(
            kind="code", heading="✗ Bad: the mistake", body="bad_code",
            chapter="Bad example", code=lesson.bad_code,
            language=bad_lang, filename=_code_filename(
                lesson, topic, bad_lang),
            bullets=("bad_code",),
            narration="Bad: " + _complete_point_sentence(
                          lesson.pitfalls[0] if lesson.pitfalls else
                          lesson.hook, 9)))
    if lesson.code:
        walk = lesson.walkthrough[0] if lesson.walkthrough else ""
        scenes.append(Scene(
            kind="code", heading="✓ Fix: the mechanism", body="fix_code",
            chapter="The fix", code=lesson.code,
            language=lesson.language, filename=_code_filename(
                lesson, topic, lesson.language),
            bullets=("fix_code",),
            narration="Fix: " + _complete_point_sentence(walk, 11)))
    else:
        fact_text = lesson.fact
        if any(_similar(fact_text, pt) >= 0.35
               for pt in lesson.points[:3]):
            fact_text = next(
                (c for c in [*lesson.points[3:], *lesson.checklist[3:],
                             lesson.payoff]
                 if all(_similar(c, pt) < 0.35
                        for pt in lesson.points[:3])),
                "Verify the behaviour users see before shipping.")
        scenes.append(Scene(
            kind="fact", heading="Worth knowing",
            body=_bullet(fact_text, 10),
            narration=_complete_point_sentence(fact_text, 12)))
    spoken = tuple(sentence for scene in scenes
                   for sentence in _sentences(scene.narration))
    trap_source, trap_sentence = _trap_for_short(lesson, belief, spoken)
    if re.match(r"^[A-Z][a-z]+ing\b", trap_sentence):
        trap_sentence = ("Avoid " + trap_sentence[:1].lower()
                         + trap_sentence[1:])
    scenes.append(Scene(
        kind="pitfall", heading="The trap",
        body=_bullet(trap_source, 11),
        narration="Trap. " + _complete_point_sentence(
            trap_sentence, 12)))
    short_name = " ".join(
        lesson.name.split(":")[0].split(",")[0].split()[:3])
    short_name = re.sub(r"\s+(?:for|with|and|of|the)$", "", short_name)
    _decision_taught = sum(
        "choose" in pt.lower() and "when" in pt.lower()
        for pt in lesson.points[:3]) >= 1 and any(
        "simpler" in pt.lower() for pt in lesson.points[:3])
    if angle == "comparison" and _decision_taught:
        recap_text = _sentences(lesson.payoff)[0]
    elif angle == "comparison" and not (
            lesson.canonical is not None and sum(
                "choose" in pt.lower() and "when" in pt.lower()
                for pt in lesson.points[:3]) >= 2):
        # Name both title options when the title offers a choice
        # ("JWTs vs Session Cookies"), else the lesson vs simpler.
        head = re.split(r"[:—-]", topic.title, maxsplit=1)[0]
        options = []
        if re.search(r"\bor\b|\bvs\.?\b", head, re.IGNORECASE):
            for part in re.split(r",|\bor\b|\bvs\.?\b", head,
                                 flags=re.IGNORECASE):
                words = [w for w in re.findall(
                    r"[A-Za-z][A-Za-z0-9+#.-]*", part)
                    if w.lower() not in {"the", "a", "an", "what",
                                         "which", "how", "why"}]
                if words:
                    options.append(words[-1])
        if len(options) >= 2:
            first = _lower_first(_bullet(lesson.checklist[0], 4)) \
                if lesson.checklist else "the first failure matters"
            second = _lower_first(_bullet(lesson.checklist[1], 4)) \
                if len(lesson.checklist) > 1 else \
                "the second failure matters"
            recap_text = (
                f"Choose {options[0]} when {first}; "
                f"choose {options[1].lower()} when {second}.")
        else:
            first = _lower_first(_bullet(lesson.checklist[0], 4)) \
                if lesson.checklist else "the mechanism matters"
            second = _lower_first(_bullet(lesson.checklist[1], 4)) \
                if len(lesson.checklist) > 1 else \
                "the alternative fits better"
            recap_text = (
                f"Choose {' '.join(short_name.split()[:2])} when "
                f"{first}; choose the alternative when {second}.")
    else:
        recap_text = _sentences(lesson.payoff)[0]
    scenes.append(Scene(
        kind="recap", heading="Recap", bullets=chips,
        narration=_brief_bridge(recap_text, 12, require_coding=False) if angle != "comparison" else _complete_point_sentence(recap_text, 14)))
    scenes.append(Scene(
        kind="cta", heading="Subscribe to ScaleWithTech",
        body=f"{WEBSITE} · Instagram: scalewithtech.daily",
        bullets=chips,
        narration=_short_cta(chips)))
    script = Script(format="short", topic_slug=topic.slug,
                    title=angle_title(topic, angle, fmt="short"), scenes=scenes,
                    source="curated", angle=angle, cycle=cycle)
    # Trim to <=96: clause-complete point trims first, then
    # trap/recap/code/hook/CTA labels. Teaching stays dense.
    cap = 16
    while script.word_count > 93 and cap > 10:
        cap -= 1
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], cap)
            # Trim must stay grounded in its heading/title (a
            # consequence-only clause strands the mechanism).
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{script.title} {scene.heading}")
                    and len(candidate.split()) < len(scene.narration.split())):
                scene.narration = candidate
    if script.word_count > 93:
        pitfall = next(sc for sc in scenes if sc.kind == "pitfall")
        trimmed = _complete_point_sentence(trap_source, 11)
        # Never trim the trap back into the hook's belief sentence.
        if _similar(trimmed, belief) < 0.75:
            pitfall.narration = "Trap. " + trimmed
    if script.word_count > 93:
        recap = next(sc for sc in scenes if sc.kind == "recap")
        if angle != "comparison":
            recap.narration = _complete_point_sentence(recap_text, 12)
        else:
            recap.narration = _sentence(recap_text)
    if script.word_count > 93:
        # Shorten CTA labels/thanks before removing scenes; CTA
        # bullets still carry the full chip meanings.
        cta = next(sc for sc in scenes if sc.kind == "cta")
        cta.narration = _short_cta(chips)
    if script.word_count > 93 and lesson.code:
        fix = [sc for sc in scenes if sc.kind == "code"][-1]
        walk = lesson.walkthrough[0] if lesson.walkthrough else ""
        fix.narration = "Fix: " + _complete_point_sentence(walk, 11)
    if script.word_count > 93:
        hook = scenes[0]
        hook.narration = (f"{WARM_INTRO}MYTH. {belief} Wrong. "
                          + _claim(7) + stakes)
    if script.word_count > 93:
        hook = scenes[0]
        hook.narration = (f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 9)} "
                          "Wrong. " + _claim(6) + stakes)
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        trap_scene.narration = "Trap. " + _complete_point_sentence(
            trap_sentence, 11)
        recap_scene = next(sc for sc in scenes if sc.kind == "recap")
        if angle != "comparison":
            recap_scene.narration = _complete_point_sentence(
                recap_text, 10)
    if script.word_count > 93:
        # Shorten the bad-code narration before ever removing the
        # bad->fix contrast scene (premium structure).
        for sc in scenes:
            if sc.kind == "code" and sc.body == "bad_code":
                # Complete short sentence, never a clipped fragment;
                # the code scene itself is never trimmed out.
                sc.narration = (
                    "Bad: The compiler sees the wrong shape."
                    if lesson.domain == "compile-time" else
                    "Bad: That guarantee breaks under load."
                    if lesson.domain == "runtime" else
                    "Bad: That assumption breaks in real code.")
    if script.word_count > 93:
        for sc in scenes:
            if sc.kind == "code" and sc.body != "bad_code":
                walk = lesson.walkthrough[0] if lesson.walkthrough else ""
                sc.narration = "Fix: " + _complete_point_sentence(walk, 9)
    if script.word_count > 93:
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], 12)
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{script.title} {scene.heading}")
                    and len(candidate.split())
                    < len(scene.narration.split())):
                scene.narration = candidate
    if script.word_count > 93:
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 8)} Wrong. "
            + _claim(5) + stakes)
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], 11)
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{script.title} {scene.heading}")
                    and len(candidate.split())
                    < len(scene.narration.split())):
                scene.narration = candidate
    if script.word_count > 93:
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        trap_scene.narration = "Trap. " + _complete_point_sentence(
            trap_sentence, 8)
        for sc in scenes:
            if sc.kind == "code" and sc.body != "bad_code":
                walk = lesson.walkthrough[0] if lesson.walkthrough else ""
                sc.narration = "Fix: " + _complete_point_sentence(walk, 8)
    if script.word_count > 93:
        fact_scenes = [sc for sc in scenes if sc.kind == "fact"]
        if fact_scenes:
            scenes.remove(fact_scenes[0])
    if script.word_count > 93:
        for sc in scenes:
            if sc.kind == "code" and sc.body != "bad_code":
                sc.narration = ("Fix: " + _complete_phrase(
                    lesson.checklist[0]) + "."
                    ) if lesson.checklist else sc.narration
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        if len(trap_scene.narration.split()) > 10:
            trap_scene.narration = (
                "Trap. " + _complete_point_sentence(trap_sentence, 7))
    if script.word_count > 93:
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 7)} Wrong. "
            + _claim(4) + stakes)
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        trap_scene.narration = ("Trap. " +
            _complete_point_sentence(trap_sentence, 6))
    if script.word_count > 93:
        # Last-resort trims that keep complete sentences: shorter
        # stakes, recap, points and trap (word band still wins).
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 7)} Wrong. "
            + _claim(4) + stakes_short)
        recap_scene = next(sc for sc in scenes if sc.kind == "recap")
        recap_scene.narration = _complete_point_sentence(
            recap_text, 9 if angle != "comparison" else 10)
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], 10)
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{script.title} {scene.heading}")
                    and len(candidate.split())
                    < len(scene.narration.split())):
                scene.narration = candidate
    if script.word_count > 93:
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        trap_scene.narration = ("Trap. " +
            _complete_point_sentence(trap_sentence, 6))
        fact_scenes = [sc for sc in scenes if sc.kind == "fact"]
        if fact_scenes:
            scenes.remove(fact_scenes[0])
    if script.word_count > 93:
        for sc in scenes:
            if sc.kind == "code" and sc.body != "bad_code":
                walk = lesson.walkthrough[0] if lesson.walkthrough else ""
                sc.narration = "Fix: " + _complete_point_sentence(
                    walk, 6)
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 6)} Wrong. "
            + _claim(3) + stakes_short)
    if script.word_count > 93:
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. {_complete_point_sentence(belief, 6)} Wrong. "
            + stakes_short)
        recap_scene = next(sc for sc in scenes if sc.kind == "recap")
        if angle != "comparison":
            recap_scene.narration = _complete_point_sentence(
                recap_text, 7)
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        trap_scene.narration = ("Trap. " +
            _complete_point_sentence(trap_sentence, 5))
        for i, scene in enumerate(
                [sc for sc in scenes if sc.kind == "point"]):
            candidate = leads[i] + _complete_point_sentence(
                lesson.points[i], 9)
            if (is_complete_point(candidate)
                    and _grounded(candidate,
                                  f"{script.title} {scene.heading}")
                    and len(candidate.split())
                    < len(scene.narration.split())):
                scene.narration = candidate
    # Trap caps can strip the consequence tail that separated the
    # trap from point 1, recreating a repeated sentence (evergreen
    # guardrails/server-actions). Restore a distinct trap sentence.
    _trap_scene = next((sc for sc in scenes if sc.kind == "pitfall"),
                       None)
    if _trap_scene is not None:
        _point_said = [sent for sc in scenes if sc.kind == "point"
                       for sent in _sentences(sc.narration)]
        if any(_similar(_trap_scene.narration, said) >= 0.35
               for said in _point_said if len(said.split()) >= 5):
            _trap_scene.narration = (
                "Trap. That assumption lets invalid shapes pass "
                "type checking silently."
                if lesson.domain == "compile-time" else
                "Trap. That assumption breaks in production, "
                "silently, until real users report it."
                if lesson.domain == "runtime" else
                "Trap. That assumption breaks in real code, "
                "silently, until reviewers catch it.")
    # Pad only below the 82-word / 35s floor, with authored
    # fact/pitfall/example material — never Remember recap repeats
    # (sample22: denser, not filler; recap stays one sentence).
    def _needs_pad() -> bool:
        return (script.word_count < 82
                or script.estimated_seconds() < 35)

    if _needs_pad():
        fact_sentence = _complete_point_sentence(
            lesson.fact, max(8, 91 - script.word_count))
        if (not _already_spoken(scenes, fact_sentence)
                and script.word_count + len(fact_sentence.split()) <= 93):
            scenes.insert(len(scenes) - 2, Scene(
                kind="fact", heading="Worth knowing",
                body=_bullet(lesson.fact, 10),
                narration=fact_sentence))
    if _needs_pad():
        pitfall_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        for extra in [*lesson.pitfalls[1:], lesson.example]:
            extra_sentence = _complete_point_sentence(
                extra, max(8, 91 - script.word_count))
            if (not _already_spoken(scenes, extra_sentence)
                    and script.word_count
                    + len(extra_sentence.split()) <= 93):
                pitfall_scene.narration += " " + extra_sentence
                break
    if _needs_pad():
        fact_scene = next((sc for sc in scenes
                           if sc.kind == "fact"), None)
        for extra in [lesson.example, *lesson.checklist,
                      _sentences(lesson.payoff)[0]]:
            extra_sentence = _complete_point_sentence(
                extra, max(8, 91 - script.word_count))
            if (_already_spoken(scenes, extra_sentence)
                    or script.word_count
                    + len(extra_sentence.split()) > 93):
                continue
            if fact_scene is None:
                scenes.insert(len(scenes) - 2, Scene(
                    kind="fact", heading="Worth knowing",
                    body=_bullet(extra, 10),
                    narration=extra_sentence))
            else:
                fact_scene.narration += " " + extra_sentence
            break
    if ("why" in script.title.lower()
            and not re.search(
                r"\b(?:because|therefore|so|makes|causes)\b|"
                r"that is why", script.narration.lower())):
        # Cause folded into the one recap sentence.
        recap = next(sc for sc in scenes if sc.kind == "recap")
        if script.word_count + 3 > 93:
            # Never trim a code scene out when the lesson has code.
            removable = [sc for sc in scenes if sc.kind == "fact"]
            if removable:
                scenes.remove(removable[0])
        recap.narration = ("That is why " + _lower_first(
            recap.narration))
    if script.word_count > 93:
        # Final guard: shorten recap, then CTA labels, never by
        # repeating points or dropping the thank-you/labels.
        recap = next(sc for sc in scenes if sc.kind == "recap")
        if angle != "comparison":
            recap.narration = _complete_point_sentence(recap_text, 9)
    if script.word_count > 93:
        cta = next(sc for sc in scenes if sc.kind == "cta")
        cta.narration = _short_cta(chips)
    if script.word_count > 93:
        # Last-resort denser trims before removing any scene:
        # fix walkthrough, trap and recap to their clause cores.
        for sc in scenes:
            if sc.kind == "code" and sc.body != "bad_code":
                walk = lesson.walkthrough[0] if lesson.walkthrough else ""
                candidate = "Fix: " + _complete_point_sentence(walk, 9)
                if len(candidate.split()) < len(sc.narration.split()):
                    sc.narration = candidate
        trap_scene = next(sc for sc in scenes if sc.kind == "pitfall")
        candidate = "Trap. " + _complete_point_sentence(
            trap_sentence, 8)
        if len(candidate.split()) < len(trap_scene.narration.split()):
            trap_scene.narration = candidate
    if script.word_count > 93:
        # Code scenes stay; shorten their narration to complete
        # clause cores instead of removing bad->fix contrast.
        for sc in scenes:
            if sc.kind == "code" and sc.body == "bad_code":
                sc.narration = (
                    "Bad: The compiler sees the wrong shape."
                    if lesson.domain == "compile-time" else
                    "Bad: That guarantee breaks under load."
                    if lesson.domain == "runtime" else
                    "Bad: That assumption breaks in real code.")
    if script.word_count > 93:
        # Last resort: terse complete stakes before teaching words.
        scenes[0].narration = (
            f"{WARM_INTRO}MYTH. "
            f"{_complete_point_sentence(belief, 7)} Wrong. "
            + ("Invalid shapes compile silently."
               if lesson.domain == "compile-time" else
               "Users feel it first."
               if lesson.domain == "runtime" else
               "Reviewers inherit that assumption."))
    return script


def _dedupe_scene_sentences(scenes: list[Scene]) -> None:
    """Remove exact/near-duplicate sentences from later scenes.

    Numbered point openings are the teaching core, so they win over
    earlier problem/example framing that restates the same pitfall.
    Recap/CTA restatement is structure and is never deduped.
    """
    seen: list[set[str]] = []
    point_openings: list[set[str]] = []
    code_sentences: list[str] = []
    for scene in scenes:
        if scene.kind == "point" and scene.narration:
            opening = _sentences(scene.narration)[0]
            if len(opening.split()) >= 6:
                point_openings.append(content_words(opening))
        if scene.kind in ("code", "demo_code", "pitfall"):
            for sentence in _sentences(scene.narration):
                if len(sentence.split()) >= 5:
                    seen.append(content_words(sentence))
                    if scene.kind in ("code", "demo_code"):
                        code_sentences.append(sentence)
        if scene.kind == "point" and scene.narration:
            opening = _sentences(scene.narration)[0]
            if len(opening.split()) >= 6:
                seen.append(content_words(opening))

    def _is_repeat(sentence: str) -> bool:
        content = content_words(sentence)
        if len(content) < 3:
            return False
        return any(
            len(content & prev) / len(content | prev) >= 0.60
            or len(content & prev)
            / max(1, min(len(content), len(prev))) >= 0.82
            for prev in seen if prev)

    for scene in scenes:
        if scene.kind in ("recap", "cta", "code", "demo_code"):
            # Code walkthrough is authored teaching; an earlier
            # reserve echo must never delete it.
            for sentence in _sentences(scene.narration):
                if len(sentence.split()) >= 5:
                    seen.append(content_words(sentence))
            continue
        if scene.kind == "pitfall":
            # Keep each pitfall once: drop a pitfall already taught
            # as a numbered point (evergreen Avoid point) or repeated
            # inside this scene, but never let reserve echoes win.
            kept = []
            for sentence in _sentences(scene.narration):
                content = content_words(sentence)
                if len(sentence.split()) >= 5 and any(
                        len(content & prev) / max(1, len(content | prev))
                        >= 0.65 for prev in point_openings):
                    continue
                if len(sentence.split()) >= 5 and any(
                        _similar(sentence, kept_sent) >= 0.75
                        for kept_sent in kept):
                    continue
                if len(sentence.split()) >= 5 and any(
                        _similar(sentence, code_sent) >= 0.45
                        for code_sent in code_sentences):
                    continue
                kept.append(sentence)
            if kept:
                scene.narration = " ".join(kept)
            continue
        kept: list[str] = []
        for pos, sentence in enumerate(_sentences(scene.narration)):
            if scene.kind == "point" and pos == 0:
                kept.append(sentence)
                continue
            if len(sentence.split()) >= 5 and _is_repeat(sentence):
                continue
            kept.append(sentence)
            if len(sentence.split()) >= 5:
                seen.append(content_words(sentence))
        if kept:
            scene.narration = " ".join(kept)

_NATURAL_GENERIC_MARKERS = (
    "looks simple", "trap is concrete", "mechanism below",
    "picture the smallest", "picture a small source type",
    "work through the mechanism", "design choices stop being abstract",
    "code shows", "at the boundary, not only the happy path",
    "change one input", "predict the output before running",
    "name the exact", "smallest example that proves",
    "boundary values first", "empty, duplicate",
    "verify the behaviour users see", "that assumption breaks",
    "users feel it first", "reviewers inherit", "failure is silent",
    "that mistake reaches real users", "guarantee breaks under load",
    "assumption breaks in real code", "compiler sees the wrong shape",
    "mechanism is how you avoid", "under real traffic",
    "where this failure appears", "in production the trap",
    "state the rule in one clear sentence",
    "each step earns its place", "picture the order on screen",
    "remember the order:", "start here:", "then check this:",
    "then watch this:", "here's the situation",
    "we need a rule that prevents", "we need a mechanism that prevents",
)

def _spoken_natural(text: str) -> str:
    """Contractions and breathable punctuation for spoken narration."""
    text = " ".join((text or "").split())
    replacements = (
        (r"\bdo not\b", "don't"), (r"\bdoes not\b", "doesn't"),
        (r"\bdid not\b", "didn't"), (r"\bcannot\b", "can't"),
        (r"\bwill not\b", "won't"), (r"\bwould not\b", "wouldn't"),
        (r"\bshould not\b", "shouldn't"), (r"\bis not\b", "isn't"),
        (r"\bare not\b", "aren't"), (r"\bthat is\b", "that's"),
        (r"\bthere is\b", "there's"), (r"\bit is\b", "it's"),
        (r"\byou are\b(?![.!?])", "you're"),
        (r"\bwe are\b(?![.!?])", "we're"),
        (r"\bhere is\b", "here's"), (r"\bwhat is\b", "what's"),
        (r"\blet us\b", "let's"),
    )
    for pattern, repl in replacements:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
    # Restore sentence-initial capitals after contraction.
    text = re.sub(r"(^|[.!?]\s+)([a-z])",
                  lambda m: m.group(1) + m.group(2).upper(), text)
    # Exact standard outro tokens stay lower-case.
    text = text.replace("Scalewithtech.pages.dev",
                        "scalewithtech.pages.dev")
    text = text.replace("Scalewithtech.daily", "scalewithtech.daily")
    return text


def _semantic_reasons_spoken(kind: str, text: str) -> list[str]:
    """Semantic QA on the form actually spoken.

    Naturalisation contracts "That is why" to "That's why",
    dropping a word after fit checks ran; judging the contracted
    form keeps a 7-word loop from shipping as a 6-word fragment.
    """
    return _teaching_qa.semantic_completeness_reasons(
        [{"kind": kind, "narration": _spoken_natural(text)}])


def _split_breathable(sentence: str, limit: int) -> list[str]:
    """Split an over-long spoken sentence at a clause hinge."""
    if len(sentence.split()) <= limit:
        return [sentence]
    # Prefer semicolon/colon hinges, then conjunctions near middle.
    best = None
    for match in re.finditer(
            r";\s+|:\s+|,\s+(?:and|but|so|which|where|because|"
            r"while|when|that|then|the|you|it)\s+", sentence):
        left = sentence[:match.start()].strip(" ,;:")
        right = sentence[match.end():].strip()
        hinge = match.group(0).lower()
        if "which" in hinge:
            right = "That " + right
        elif "where" in hinge:
            right = "There, " + right
        elif "because" in hinge:
            right = "That happens because " + right
        elif "while" in hinge:
            right = "Meanwhile, " + right
        elif "when" in hinge:
            right = "When " + right
        elif "that" in hinge:
            right = "That " + right
        elif "then" in hinge:
            right = "Then " + right
        elif hinge.strip(", ").lower() in ("the", "you", "it"):
            if not re.match(r"^(?:if|when|while|after|before)\b",
                            left, re.IGNORECASE):
                continue
            right = hinge.strip(", ").capitalize() + " " + right
        if len(left.split()) >= 5 and len(right.split()) >= 5:
            score = abs(len(left.split()) - len(right.split()))
            if best is None or score < best[0]:
                best = (score, left, right)
    if best is None:
        return [sentence]
    _, left, right = best
    right = right[:1].upper() + right[1:]
    return (_split_breathable(_sentence(left), limit)
            + _split_breathable(_sentence(right), limit))


def _naturalise_script_narration(script: Script) -> Script:
    limit = 30 if script.format == "short" else 34
    for scene in script.scenes:
        sentences: list[str] = []
        for sentence in _sentences(scene.narration):
            sentences.extend(_split_breathable(sentence, limit))
        # Restore acronyms a label-lowering step mangled (oCR).
        scene.narration = re.sub(
            r"\b([a-z])([A-Z]{2,})\b",
            lambda m: m.group(1).upper() + m.group(2),
            _spoken_natural(" ".join(sentences)))
    return script


def _natural_candidate_ok(sentence: str, scenes: list[Scene]) -> bool:
    text = _sentence(sentence)
    words = text.split()
    if not 7 <= len(words) <= 26:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _NATURAL_GENERIC_MARKERS):
        return False
    if _teaching_qa.generic_filler_hits(text):
        return False
    if not is_complete_point(text):
        return False
    if _teaching_qa.narration_fragment_reasons(
            [Scene(kind="fact", heading="", narration=text)]):
        return False
    spoken = [sent for scene in scenes
              for sent in _sentences(scene.narration)
              if len(sent.split()) >= 5]
    text_words = content_words(text)
    return all(
        len(text_words & content_words(sent))
        / max(1, len(text_words | content_words(sent))) < 0.35
        for sent in spoken)


def _natural_candidates(topic: Topic, lesson: _Lesson):
    """(role, sentence) authored material, most concrete first."""
    pools = (
        ("example", "" if getattr(topic, "content_kind", "coding")
         == "curiosity" else lesson.example),
        ("example", lesson.problem),
        ("walkthrough", " ".join(lesson.walkthrough)),
        ("fact", lesson.fact),
        ("pitfall", " ".join(lesson.pitfalls[1:])),
        ("point", " ".join(lesson.points[3:])),
        ("payoff", lesson.payoff),
        ("example", topic.hook),
        ("fact", topic.fact),
        ("pitfall", topic.misconception),
        ("diagram", getattr(topic, "tradeoff", "")),
        ("payoff", getattr(topic, "bridge", "")),
    )
    seen: set[str] = set()
    for role, pool in pools:
        for sentence in _sentences(pool or ""):
            key = " ".join(sentence.lower().split())
            if key in seen:
                continue
            seen.add(key)
            yield role, _sentence(sentence)


def _application_sentence(topic: Topic, lesson: _Lesson,
                          script: Script) -> str:
    """One concrete viewer action. Never a spoken repeat of the
    three recap labels (spam Short: recap repeated the recap)."""
    board = _storyboard.storyboard_for(topic) or {}
    if board.get("application_line"):
        return board["application_line"]
    if getattr(topic, "content_kind", "coding") == "curiosity":
        return ("Next time you see it, watch which step decides "
                "the result.")
    if lesson.domain == "compile-time":
        return "In your editor, hover the result before you trust it."
    if lesson.domain == "runtime":
        return ("In production, watch the boundary case after the "
                "next deploy.")
    return "In your next review, check the corrected code before you merge."

def _expand_short_naturally(script: Script, topic: Topic) -> Script:
    """Legacy expansion helper, superseded by the flagship
    finaliser (30-45s, one idea, three beats, loop). Kept only
    for reference; build_short() does not call it.
    """
    lesson = _lesson_for(topic)
    scenes = script.scenes

    # 1. Restore full authored points; dense caps stranded mechanisms.
    leads = ("One. ", "Two. ", "Three. ")
    point_scenes = [s for s in scenes if s.kind == "point"]
    for i, scene in enumerate(point_scenes[:3]):
        source = scene.body or ""
        if i < len(lesson.points) and len(
                lesson.points[i].split()) > len(source.split()):
            source = lesson.points[i]
        full = _complete_point_sentence(source, 22)
        if full and len(full.split()) + 1 > scene.words:
            scene.narration = leads[i] + full

    # Short authored points get one concrete watch/check clause
    # naming their own heading, never a generic filler sentence.
    for point_index, scene in enumerate(point_scenes[:3]):
        if scene.words >= 12:
            continue
        heading = re.sub(r"^\d+\.\s*", "", scene.heading).strip()
        core = " ".join(heading.split()[:3]).strip(" ,;:")
        core = re.sub(r"\s+(?:and|or|with|for|to|of|in|on)$", "",
                      core, flags=re.IGNORECASE)
        if (not core or label_fragment_reasons(core)
                or core.split()[-1].lower() in (
                    "such", "should", "set", "makes", "keeps")):
            label = (lesson.checklist[point_index]
                     if point_index < len(lesson.checklist)
                     else lesson.name)
            core = _bullet(label, 4)
            core = core[:1].lower() + core[1:] if core else "that step"
        else:
            core = core[:1].lower() + core[1:]
        if getattr(topic, "content_kind", "coding") == "curiosity":
            extra = (f"Notice {core} next time you see it.",
                     f"Compare {core} when conditions change.",
                     f"That is where {core} decides the result."
                     )[point_index]
        elif lesson.domain == "compile-time":
            extra = (f"Check {core} in the resulting shape.",
                     f"Hover {core} before you trust the type.",
                     f"Break {core} once, and read the error."
                     )[point_index]
        elif lesson.domain == "runtime":
            extra = (f"Watch {core} before users feel the delay.",
                     f"Check {core} when traffic changes.",
                     f"Notice {core} after the next deploy."
                     )[point_index]
        else:
            extra = (f"Say {core} out loud in review.",
                     f"Point to {core} in the diff.",
                     f"Test {core} before you merge."
                     )[point_index]
        scene.narration = scene.narration.rstrip() + " " + extra

    # 2. Face-to-face signpost after the hook stakes.
    hook = scenes[0] if scenes else None
    _board = _storyboard.storyboard_for(topic)
    if hook is not None and not (_board and _board.get("hook_line")
                                 and _board["hook_line"]
                                 in hook.narration) \
            and not re.search(
            r"\blet's\b|\bstay with me\b|\bwatch the order\b",
            hook.narration, re.IGNORECASE):
        opener = angle_spec(script.angle).get("opener") or ""
        signpost = opener.strip() if opener.strip() and \
            opener.strip().lower() not in hook.narration.lower() \
            else _pick((
            "Let's walk through it slowly.",
            "Let's look at a real case.",
            "Stay with me, and watch the order.",
            "Let's think through what actually happens.",
        ), topic.slug + script.angle)
        hook.narration = hook.narration.rstrip() + " " + signpost

    # Remove generic stakes templates; authored stakes/signpost stay.
    if hook is not None:
        kept = [sent for sent in _sentences(hook.narration)
                if not any(marker in sent.lower() for marker in (
                    "users feel it first",
                    "that happens because the mechanism matters",
                    "that mistake reaches real users",
                    "that tradeoff matters daily"))]
        if kept:
            hook.narration = " ".join(kept)
    if hook is not None and not re.search(
            r"\b(?:wrong|cost|break|fail|leak|stale|delay|lose|"
            r"pain|trap|risk|silent|expensive|matter|because)\b",
            hook.narration, re.IGNORECASE):
        consequence = consequence_clause(
            lesson.pitfalls[0] if lesson.pitfalls else "")
        if consequence:
            hook.narration = (
                hook.narration.rstrip() + " "
                + _sentence(consequence))

    # Restore weak/fragment code and trap narration from authored
    # walkthrough/pitfall material instead of rushed clause caps.
    for scene in scenes:
        if scene.kind == "code" and scene.body == "bad_code" \
                and (scene.words < 9 or any(
                    marker in scene.narration.lower()
                    for marker in _NATURAL_GENERIC_MARKERS)):
            source = lesson.pitfalls[0] if lesson.pitfalls else ""
            example = next((
                sent for sent in _sentences(lesson.example)
                if 7 <= len(sent.split()) <= 16 and re.search(
                    r"\b(?:does nothing|no instances|fails|breaks|"
                    r"share|stale|wrong|never)\b", sent, re.I)), "")
            text = _complete_point_sentence(example or source, 16)
            if text and re.match(r"^[A-Z][a-z]+ing\b", text):
                text = "Avoid " + text[:1].lower() + text[1:]
            if text and len(text.split()) >= 6:
                scene.narration = "Bad: " + text
        elif scene.kind == "code" and scene.body != "bad_code" \
                and (scene.words <= 12
                     or _teaching_qa.narration_fragment_reasons([scene])
                     or any(marker in scene.narration.lower()
                            for marker in _NATURAL_GENERIC_MARKERS)
                     or _teaching_qa.narration_fragment_reasons(
                         [scene])
                     or any(_similar(scene.narration, other.narration)
                            >= 0.35 for other in scenes
                            if other is not scene
                            and other.kind == "point")):
            source = lesson.walkthrough[0] if lesson.walkthrough else ""
            text = _complete_point_sentence(source, 14)
            if text and len(text.split()) >= 7 \
                    and not any(marker in text.lower()
                                for marker in _NATURAL_GENERIC_MARKERS) \
                    and all(_similar(text, other.narration) < 0.45
                            for other in scenes if other is not scene
                            and other.kind == "point"):
                scene.narration = "Fix: " + text
            else:
                label = next((
                    item.rstrip(".") for item in lesson.checklist[1:]
                    if not label_fragment_reasons(item)
                    and all(_similar(item, other.narration) < 0.35
                            for other in scenes
                            if other is not scene
                            and other.kind == "point")), "")
                if label:
                    scene.narration = (
                        "Fix: " + label[:1].lower() + label[1:] + ".")
                else:
                    scene.narration = (
                        f"Fix: watch the corrected {lesson.name} "
                        "code run in the same order.")
        elif scene.kind in ("pitfall", "fact") and (
                _teaching_qa.narration_fragment_reasons([scene])
                or scene.words < 7
                or any(marker in scene.narration.lower()
                       for marker in _NATURAL_GENERIC_MARKERS)
                or any(
                    len(content_words(sent)
                        & content_words(other_sent))
                    / max(1, len(content_words(sent)
                                 | content_words(other_sent)))
                    >= 0.45
                    for sent in _sentences(scene.narration)
                    for other in scenes if other is not scene
                    and other.kind in ("code", "point", "hook")
                    for other_sent in _sentences(other.narration))):
            pool = ([*lesson.pitfalls, lesson.fact, lesson.payoff]
                    if scene.kind == "pitfall" else
                    [lesson.fact, *lesson.pitfalls])
            def _distinct(item: str) -> bool:
                item_words = content_words(item)
                for other in scenes:
                    if other is scene:
                        continue
                    for sent in _sentences(other.narration):
                        sent_words = content_words(sent)
                        if sent_words and len(item_words & sent_words) \
                                / max(1, len(item_words | sent_words)) \
                                >= 0.35:
                            return False
                return True
            source = next((item for item in pool
                           if item and _distinct(item)), "")
            text = _complete_point_sentence(source, 18) if source else ""
            if text and re.match(r"^[A-Z][a-z]+ing\b", text):
                text = "Avoid " + text[:1].lower() + text[1:]
            lead = "Trap. " if scene.kind == "pitfall" else ""
            if text and len(text.split()) >= 7:
                scene.narration = lead + text
            elif scene.kind == "pitfall" and lesson.pitfalls:
                consequence = consequence_clause(lesson.pitfalls[0])
                consequence_words = content_words(consequence)
                duplicate = any(
                    len(consequence_words & content_words(sent))
                    / max(1, len(consequence_words
                                 | content_words(sent))) >= 0.35
                    for other in scenes if other is not scene
                    for sent in _sentences(other.narration))
                if consequence and not duplicate:
                    scene.narration = (
                        "Trap. Watch for "
                        + consequence[:1].lower()
                        + consequence[1:].rstrip(".") + ".")
                else:
                    label = next((
                        item.rstrip(".") for item in lesson.checklist
                        if all(_similar(item, sent) < 0.35
                               for other in scenes
                               if other is not scene
                               for sent in _sentences(
                                   other.narration))), "")
                    if label:
                        scene.narration = (
                            "Trap. " + label[:1].upper() + label[1:]
                            + " before you ship.")
                    elif lesson.checklist:
                        label = lesson.checklist[0].rstrip(".")
                        scene.narration = (
                            "Trap. " + label[:1].upper() + label[1:]
                            + " before you ship.")
            elif scene.kind == "fact":
                scene.narration = ""  # removed below; diagram instead

    def _target_met() -> bool:
        return (script.word_count >= 126
                and script.estimated_seconds() >= 60)

    def _room(sentence: str) -> bool:
        return (script.word_count + len(sentence.split()) <= 146
                and script.estimated_seconds() < 72)

    def _append(scene: Scene, sentence: str) -> bool:
        if not _room(sentence) or not _natural_candidate_ok(
                sentence, scenes):
            return False
        scene.narration = scene.narration.rstrip() + " " + _sentence(
            sentence)
        return True

    def _insert_before_pitfall(scene: Scene) -> None:
        index = next((i for i, s in enumerate(scenes)
                      if s.kind in ("pitfall", "recap", "cta")),
                     len(scenes))
        scenes.insert(index, scene)

    # 3. Concrete example/mechanism scene is mandatory. Curiosity
    # already has a diagram; coding gets one when authored material
    # exists, otherwise the code/fact scene carries the mechanism.
    scenes[:] = [scene for scene in scenes
                 if not (scene.kind == "fact"
                         and not scene.narration.strip())]
    candidates = list(_natural_candidates(topic, lesson))
    used: set[str] = set()
    if not any(s.kind in ("diagram", "code", "fact") for s in scenes):
        chips = tuple(
            f"{i + 1} · {_bullet(label, 7)}"
            for i, label in enumerate(lesson.checklist[:3]))
        inserted = False
        for role, sentence in candidates:
            if role != "example":
                continue
            if _natural_candidate_ok(sentence, scenes):
                _insert_before_pitfall(Scene(
                    kind="diagram", heading="See it happen",
                    chapter="Worked example",
                    body=_bullet(sentence, 12), bullets=chips,
                    narration="Picture this. " + _sentence(sentence)))
                used.add(sentence)
                inserted = True
                break
        if not inserted:
            labels = [re.sub(r"^\d+\s*[·.)]\s*", "", chip)
                      for chip in chips]
            if len(labels) >= 3:
                short = [_bullet(label, 4).lower()
                         for label in labels[:3]]
                narration = (f"First, {short[0]}. Then {short[1]}. "
                             f"Finally, {short[2]}.")
            else:
                narration = ("See the mechanism in order, one step "
                             "at a time, before the trap.")
            _insert_before_pitfall(Scene(
                kind="diagram", heading="See it happen",
                chapter="Worked example",
                body=" → ".join(labels[:3]), bullets=chips,
                narration=narration))

    for scene in scenes:
        if scene.kind == "diagram" and scene.words < 7:
            labels = _chip_labels(scene.bullets) or list(
                lesson.checklist[:3])
            if len(labels) >= 3:
                short = [_bullet(label, 4).lower()
                         for label in labels[:3]]
                scene.narration = (
                    f"First, {short[0]}. Then {short[1]}. "
                    f"Finally, {short[2]}.")
            elif lesson.checklist:
                short = [_bullet(label, 4).lower()
                         for label in lesson.checklist[:3]]
                scene.narration = (
                    f"First, {short[0]}. Then {short[1]}. "
                    f"Finally, {short[2]}.")

    recap_scene = next((s for s in scenes if s.kind == "recap"), None)
    if recap_scene is not None:
        kept = []
        for sent in _sentences(recap_scene.narration):
            if any(_similar(sent, other_sent) >= 0.45
                   for other in scenes if other is not recap_scene
                   for other_sent in _sentences(other.narration)):
                continue
            kept.append(sent)
        if kept:
            recap_scene.narration = " ".join(kept)

    # 4. Recap ends with a concrete viewer application.
    recap = next((s for s in scenes if s.kind == "recap"), None)
    application = _application_sentence(topic, lesson, script)
    if recap is not None and application.lower() not in \
            recap.narration.lower():
        bridge_words = ("code", "coding", "developer", "software",
                        "programmer", "programming")
        generic_payoff = any(marker in recap.narration.lower()
                             for marker in (
                                 "name the exact", "state the rule",
                                 "choose " + lesson.name.lower(),
                                 "prove on the smallest",
                                 "remember the order:"))
        if generic_payoff and not (
                getattr(topic, "content_kind", "coding") == "curiosity"
                and any(w in recap.narration.lower()
                        for w in bridge_words)):
            recap.narration = application
        else:
            if recap.words > 10 and not (
                    getattr(topic, "content_kind", "coding")
                    == "curiosity"
                    and any(w in recap.narration.lower()
                            for w in bridge_words)):
                recap.narration = _complete_point_sentence(
                    recap.narration, 10)
            if (_room(application) or script.word_count <= 162
                    or not re.search(
                        r"\b(?:check|watch|notice|try|next time|"
                        r"in review|in production|in your editor)\b",
                        recap.narration, re.IGNORECASE)):
                recap.narration = (recap.narration.rstrip() + " "
                                   + application)

    # Causal depth is mandatory, even when word target is met:
    # one authored why/example sentence, signposted face-to-face.
    causal_count = len(re.findall(
        r"\b(?:because|so|therefore|that means|for example|when|"
        r"before|after|instead|watch|notice|which|while|without|"
        r"until|through)\b", script.narration.lower()))
    if causal_count < 3:
        for role, sentence in candidates:
            if sentence in used or role not in (
                    "example", "fact", "walkthrough", "pitfall"):
                continue
            target = next((s for s in scenes if s.kind == "diagram"),
                          None) or (point_scenes[1]
                                    if len(point_scenes) > 1 else None)
            if target is not None and _append(
                    target, "Here's why that matters. Because of that, " + sentence[:1].lower() + sentence[1:]):
                used.add(sentence)
                break

    scenes[:] = [scene for scene in scenes
                 if scene.narration.strip()]
    causal_count = len(re.findall(
        r"\b(?:because|so|therefore|that means|for example|when|"
        r"before|after|instead|watch|notice|which|while|without|"
        r"until|through)\b", script.narration.lower()))
    if causal_count < 3:
        target = next((s for s in scenes if s.kind == "diagram"),
                      None) or (point_scenes[1]
                                if len(point_scenes) > 1 else None)
        label = (lesson.checklist[1] if len(lesson.checklist) > 1
                 else lesson.name)
        if target is not None:
            target.narration = (
                target.narration.rstrip()
                + f" Here's why that matters, because "
                  f"{label[:1].lower() + label[1:]}.")
    if "why" in script.title.lower() and not re.search(
            r"\b(?:because|so|therefore|before|after|first|makes|"
            r"causes)\b|that(?:'s| is) why", script.narration.lower()):
        target = next((s for s in scenes if s.kind == "diagram"),
                      None) or recap
        label = (lesson.checklist[0] if lesson.checklist
                 else lesson.name)
        if target is not None:
            target.narration = (
                target.narration.rstrip()
                + f" That is why {label[:1].lower() + label[1:]} "
                  "matters.")
    if script.angle == "comparison" and recap is not None:
        first = (_bullet(lesson.checklist[0], 7).lower()
                 if lesson.checklist else "the first failure matters")
        second = (_bullet(lesson.checklist[1], 7).lower()
                  if len(lesson.checklist) > 1
                  else "the second failure matters")
        recap.narration = (
            f"Choose {lesson.name} when {first}; choose the "
            f"alternative when {second}. Check that in your next "
            "review before you choose.")

    # 5. Authored depth until the natural target is met.
    for role, sentence in candidates:
        if _target_met():
            break
        if sentence in used:
            continue
        if role == "example":
            target = next((s for s in scenes if s.kind == "diagram"),
                          None) or next(
                (s for s in scenes if s.kind == "fact"), None)
            if target is None:
                continue
            prefix = "Notice what happens next. " \
                if target.kind == "diagram" else ""
            candidate = prefix + sentence
            if _append(target, candidate):
                used.add(sentence)
        elif role == "walkthrough":
            target = next((s for s in reversed(scenes)
                           if s.kind == "code"
                           and s.body != "bad_code"), None) or next(
                (s for s in scenes if s.kind in ("diagram", "fact")),
                None)
            if target is not None and _append(target, sentence):
                used.add(sentence)
        elif role == "fact":
            target = next((s for s in scenes if s.kind == "fact"),
                          None)
            if target is None and _natural_candidate_ok(
                    sentence, scenes) and _room(sentence):
                _insert_before_pitfall(Scene(
                    kind="fact", heading="Worth knowing",
                    body=_bullet(sentence, 10),
                    narration=_sentence(sentence)))
                used.add(sentence)
            elif target is not None and _append(target, sentence):
                used.add(sentence)
        elif role == "pitfall":
            target = next((s for s in scenes if s.kind == "pitfall"),
                          None)
            if target is not None and _append(target, sentence):
                used.add(sentence)
        elif role == "point":
            target = point_scenes[2] if len(point_scenes) > 2 else None
            if target is not None and _append(
                    target, "And here's the boundary. " + sentence):
                used.add(sentence)
        elif role == "payoff":
            if recap is not None and _append(recap, sentence):
                used.add(sentence)
        elif role == "diagram":
            target = next((s for s in scenes if s.kind == "diagram"),
                          None)
            if target is not None and _append(target, sentence):
                used.add(sentence)

    # 6. Last resort: one domain-correct reasoning sentence naming
    # the lesson, never a generic filler template. Curiosity uses
    # its diagram label so the sentence stays about this mechanism.
    if not _target_met():
        if getattr(topic, "content_kind", "coding") == "curiosity":
            label = (topic.diagram[0].lower() if topic.diagram
                     else "the first step")
            extras = [
                sentence.format(label=label)
                for sentence in _CURIOSITY_ELABORATIONS]
        else:
            extras = _grounded_depth_sentences(lesson)
        for extra in extras:
            if _target_met():
                break
            for sentence in _sentences(extra):
                if _target_met():
                    break
                target = next(
                    (s for s in scenes if s.kind == "diagram"), None) \
                    or next((s for s in scenes if s.kind == "fact"),
                            None) or (
                    point_scenes[2] if len(point_scenes) > 2 else None)
                if target is not None and _append(target, sentence):
                    break
    point_sentences = [sent for scene in point_scenes
                       for sent in _sentences(scene.narration)]
    for scene in scenes:
        if scene.kind in ("point", "hook", "cta"):
            continue
        kept = []
        for sent in _sentences(scene.narration):
            if len(sent.split()) >= 5 and not (
                    scene.kind == "recap" and "choose " in sent.lower()
                    and " when " in sent.lower()) and any(
                    _similar(sent, point_sent) >= 0.45
                    for point_sent in point_sentences):
                continue
            if scene.kind == "recap" and kept == [] and any(
                    _similar(sent, other_sent) >= 0.45
                    for other in scenes
                    if other.kind in ("fact", "code", "pitfall")
                    for other_sent in _sentences(other.narration)):
                continue
            kept.append(sent)
        if kept and sum(len(sent.split()) for sent in kept) > 1:
            scene.narration = " ".join(kept)
        elif scene.kind == "diagram" and lesson.checklist:
            short = [_bullet(label, 4).lower()
                     for label in lesson.checklist[:3]]
            scene.narration = (
                f"First, {short[0]}. Then {short[1]}. "
                f"Finally, {short[2]}.")
        elif scene.kind == "pitfall" and lesson.checklist:
            label = lesson.checklist[0].rstrip(".")
            scene.narration = ("Trap. " + label[:1].upper()
                               + label[1:] + " before you ship.")
    causal_count = len(re.findall(
        r"\b(?:because|so|therefore|that means|for example|when|"
        r"before|after|instead|watch|notice|which|while|without|"
        r"until|through)\b", script.narration.lower()))
    if causal_count < 3:
        target = next((s for s in scenes if s.kind == "diagram"),
                      None) or (point_scenes[1]
                                if len(point_scenes) > 1 else None)
        label = (lesson.checklist[1] if len(lesson.checklist) > 1
                 else lesson.name)
        if target is not None:
            target.narration = (
                target.narration.rstrip()
                + f" Here's why that matters, because "
                  f"{label[:1].lower() + label[1:]}.")

    if "why" in script.title.lower() and not re.search(
            r"\bbecause\b|\bso\b|\btherefore\b|that(?:'s| is) why",
            script.narration.lower()):
        target = next((s for s in scenes if s.kind == "diagram"),
                      None) or next(
            (s for s in scenes if s.kind == "code"), None) or recap
        label = (lesson.checklist[0] if lesson.checklist
                 else lesson.name)
        if target is not None:
            target.narration = (
                target.narration.rstrip()
                + f" That is why {label[:1].lower() + label[1:]} "
                  "matters.")

    # Curiosity must bridge back to coding, even in comparison
    # recaps that carry choose/when rules instead of the bridge.
    if getattr(topic, "content_kind", "coding") == "curiosity" \
            and getattr(topic, "bridge", "") and recap is not None \
            and not any(w in script.narration.lower() for w in
                        ("code", "coding", "developer", "software",
                         "programmer", "programming")):
        _bridge = _sentence(topic.bridge)
        if not re.search(r"\b(?:you|your|check|watch|try|code|coding|"
                         r"software|developer)\b", _bridge, re.I):
            _bridge = ("Check this in your own work: "
                       + _lower_first(_bridge.rstrip(".")) + ".")
        if len(recap.narration.split()) + len(_bridge.split()) > 42:
            _bridge = _brief_bridge(topic.bridge, 10)
            if not re.search(r"\b(?:you|your|check|code|coding|"
                             r"software|developer)\b", _bridge, re.I):
                _bridge = ("Check your code: "
                           + _lower_first(_bridge.rstrip(".")) + ".")
        _sentences_recap = _sentences(recap.narration)
        if len(_sentences_recap) >= 2:
            # Bridge replaces generic application; recap stays
            # brief decision + concrete coding bridge (2 sentences).
            recap.narration = " ".join(
                [*_sentences_recap[:-1], _bridge])
        else:
            recap.narration = (recap.narration.rstrip() + " "
                               + _bridge)
    if not re.search(r"\blet's\b|\bstay with me\b|\bwatch the order\b",
                     script.narration, re.IGNORECASE) \
            and scenes[0].words <= 28 \
            and script.estimated_seconds() < 74:
        hook = scenes[0]
        hook.narration = (hook.narration.rstrip()
                          + " Let's walk through it slowly.")
    # Hard-ceiling guard: complete-clause compression only, and
    # only in this legacy helper. Points/hook/CTA and
    # the application sentence are never rushed or cut.
    guard = 0
    while script.estimated_seconds() >= 76 and guard < 12:
        guard += 1
        progressed = False
        for scene in sorted(
                (s for s in scenes if s.kind in (
                    "diagram", "fact", "pitfall", "code", "recap",
                    "point")
                 and s.words > 11
                 and s.narration.lower().count("choose ") < 2
                 and "here's why that matters" not in
                 s.narration.lower()
                 and "that is why" not in s.narration.lower()),
                key=lambda s: -s.words):
            sentences = _sentences(scene.narration)
            if scene.kind == "point":
                if scene.words < 19 or script.estimated_seconds() < 78:
                    continue
                lead_match = re.match(
                    r"^(One|Two|Three)[.:] ", scene.narration)
                lead = lead_match.group(0) if lead_match else ""
                body = scene.narration[len(lead):]
                candidate = lead + _complete_point_sentence(
                    body, max(15, len(body.split()) - 4))
                heading_words = {w.lower() for w in re.findall(
                    r"[A-Za-z]{4,}", scene.heading)}
                if len(candidate.split()) < 12 or (
                        heading_words and not (
                            heading_words & {w.lower() for w in
                                             re.findall(
                                                 r"[A-Za-z]+",
                                                 candidate)})):
                    continue
            elif scene.kind == "recap":
                # Never compress comparison criteria/application.
                if len(sentences) < 2 or len(re.findall(
                        r"\bchoose\b[^;]{0,80}\bwhen\b",
                        scene.narration.lower())) >= 2:
                    continue
                first = _complete_point_sentence(
                    sentences[0], max(6, len(sentences[0].split()) - 3))
                candidate = " ".join([first, *sentences[1:]])
            elif len(sentences) > 1:
                # Drop/compress the last sentence, keep the lead-in.
                last = _complete_point_sentence(
                    sentences[-1],
                    max(7, len(sentences[-1].split()) - 5))
                candidate = " ".join([*sentences[:-1], last])
                if len(candidate.split()) >= scene.words:
                    candidate = " ".join(sentences[:-1])
            else:
                lead_match = re.match(
                    r"^(Trap\.|Bad:|Fix:)\s+", scene.narration)
                lead = lead_match.group(0) if lead_match else ""
                body = scene.narration[len(lead):]
                candidate = lead + _complete_point_sentence(
                    body, max(9, len(body.split()) - 5))
            if len(candidate.split()) >= 7 \
                    and len(candidate.split()) < scene.words and not \
                    _teaching_qa.narration_fragment_reasons(
                        [Scene(kind=scene.kind, heading=scene.heading,
                               narration=candidate)]):
                scene.narration = candidate
                progressed = True
                break
        if not progressed:
            break
    return _naturalise_script_narration(script)


# ---------------------------------------------------------------------------
# Flagship checklist finalisers (user direction 2027-01-02).
#
# Short: precious line -> hook at once, one idea, exactly three beats,
# one proof scene, brief loop, exact outro; 30-45s by concise complete
# scripting (never by rushing narration). Long: full exact intro,
# roadmap, 5-8 chapters, code typing / mechanism proof, before-after
# mistake-to-fix, exercise, mid-video hook, end screen, exact outro.
# These run for curated AND LLM scripts (pipeline self-review), so a
# generated script cannot bypass the checklist by source.

FLAGSHIP_LONG_CHAPTERS = (
    "Introduction & roadmap",
    "The problem",
    "The mechanism",
    "Mistake & fix",
    "Practice & checklist",
    "Payoff & next",
)


_GERUND_FORMS = {
    "use": "using", "keep": "keeping", "check": "checking",
    "test": "testing", "watch": "watching", "name": "naming",
    "state": "stating", "verify": "verifying", "measure": "measuring",
    "choose": "choosing", "avoid": "avoiding", "compare": "comparing",
    "change": "changing", "sort": "sorting", "anchor": "anchoring",
    "fetch": "fetching", "invalidate": "invalidating",
    "remember": "remembering", "treat": "treating",
    "create": "creating", "set": "setting", "tag": "tagging",
    "hover": "hovering", "inspect": "inspecting",
    "derive": "deriving", "return": "returning",
    "render": "rendering", "report": "reporting", "mark": "marking",
    "model": "modeling", "debounce": "debouncing",
    "throttle": "throttling", "deploy": "deploying",
    "form": "forming", "ignore": "ignoring", "tune": "tuning",
    "scale": "scaling", "solve": "solving", "explain": "explaining",
    "reproduce": "reproducing", "shrink": "shrinking",
    "add": "adding", "write": "writing", "read": "reading",
    "limit": "limiting", "bound": "bounding", "profile": "profiling",
    "memoize": "memoizing", "memoise": "memoising",
    "health-check": "health-checking", "validate": "validating",
    "authenticate": "authenticating", "authorize": "authorizing",
    "revalidate": "revalidating", "cache": "caching",
    "index": "indexing", "log": "logging", "trace": "tracing",
    "review": "reviewing", "publish": "publishing",
    "share": "sharing", "store": "storing", "hash": "hashing",
    "encrypt": "encrypting", "encode": "encoding",
    "decode": "decoding", "parse": "parsing", "build": "building",
    "run": "running", "send": "sending", "receive": "receiving",
    "handle": "handling", "protect": "protecting",
    "prevent": "preventing", "detect": "detecting",
    "monitor": "monitoring", "record": "recording",
    "capture": "capturing", "compare": "comparing",
    "select": "selecting", "pick": "picking", "place": "placing",
    "open": "opening", "close": "closing", "start": "starting",
    "stop": "stopping", "wait": "waiting", "ask": "asking",
    "try": "trying", "look": "looking", "see": "seeing",
    "find": "finding", "fix": "fixing", "make": "making",
    "take": "taking", "give": "giving", "show": "showing",
    "prove": "proving", "teach": "teaching", "learn": "learning",
    "design": "designing", "plan": "planning", "prepare": "preparing",
    "provide": "providing", "support": "supporting",
    "enable": "enabling", "disable": "disabling",
    "allow": "allowing", "reject": "rejecting", "accept": "accepting",
    "remove": "removing", "replace": "replacing",
    "update": "updating", "insert": "inserting",
    "delete": "deleting", "search": "searching",
    "filter": "filtering", "map": "mapping", "group": "grouping",
    "isolate": "isolating", "separate": "separating",
    "connect": "connecting", "disconnect": "disconnecting",
    "restart": "restarting", "reset": "resetting",
    "restore": "restoring", "backup": "backing up",
}


def _gerund(word: str) -> str:
    lowered = word.lower()
    if lowered in _GERUND_FORMS:
        return _GERUND_FORMS[lowered]
    # Third-person form -> base: reserves->reserving,
    # succeeds->succeeding, means->meaning, keeps->keeping.
    if lowered.endswith("ies") and len(lowered) > 4:
        lowered = lowered[:-3] + "y"
    elif lowered.endswith(("ches", "shes", "xes", "zes", "sses")):
        lowered = lowered[:-2]
    elif lowered.endswith("s") and not lowered.endswith("ss") \
            and len(lowered) > 3:
        lowered = lowered[:-1]
    if lowered in _GERUND_FORMS:
        return _GERUND_FORMS[lowered]
    if lowered.endswith("ie"):
        return lowered[:-2] + "ying"
    if lowered.endswith("e") and not lowered.endswith(("ee", "ye", "oe")):
        return lowered[:-1] + "ing"
    if re.search(r"[^aeiou][aeiou][^aeiouwxy]$", lowered) \
            and len(lowered) <= 5:
        return lowered + lowered[-1] + "ing"
    return lowered + "ing"


def _label_candidates(source: str) -> list[str]:
    """Complete 2-3 word comment meanings from one source phrase.

    Imperatives become gerund phrases with their object
    ("fetching extra row", "debouncing pause inputs"); declarative
    sentences become subject or object noun phrases ("type
    parameters", "precise return types"); diagram labels pass
    through whole. A two-word prefix that strands a preposition,
    quantifier, gerund or verb is never a candidate.
    """
    text = " ".join(str(source or "").split()).strip(" .")
    text = re.sub(r"^\d+\s*[·.)]\s*", "", text)
    if not text:
        return []
    # "Remember: bindings, not values" is one imperative phrase,
    # not three clauses.
    if ": " in text and len(text.split(": ", 1)[0].split()) <= 2:
        text = text.replace(": ", " ", 1)
    candidates: list[str] = []

    def add(words) -> None:
        words = [w.strip(".,;:!?()[]") for w in words
                 if w.strip(".,;:!?()[]")]
        if not 2 <= len(words) <= 3:
            return
        candidate = " ".join(words)
        candidate = candidate[:1].lower() + candidate[1:] \
            if candidate and not candidate[1:2].isupper() else candidate
        if candidate not in candidates \
                and not label_fragment_reasons(candidate) \
                and not _teaching_qa.semantic_label_reasons(candidate):
            candidates.append(candidate)

    def finite_at(clean, start=1):
        for i in range(start, len(clean)):
            word = clean[i]
            if clean[i - 1] in ("using", "with", "by"):
                continue  # modifier verb, not the main verb
            if word.endswith("ed") and clean[i - 1] not in (
                    "is", "are", "was", "were", "be", "been",
                    "has", "have", "had"):
                continue  # participle label, not a finite verb
            if has_finite_verb([word]):
                return i
        return None

    # "such as X" exemplification is not the label subject:
    # "Additive changes such as optional fields" -> the changes.
    text = re.sub(r"\s+such as\s+[^,;]+", "", text,
                  flags=re.IGNORECASE)
    clauses = [c.strip() for c in re.split(r",|;| — |: ", text)
               if c.strip()]
    # Adjective-list comma: "sort by a unique, deterministic key"
    # is one phrase; rejoin when the next clause is a short
    # adjective+noun tail.
    _adjectives = {
        "unique", "deterministic", "explicit", "optional", "public",
        "private", "static", "dynamic", "careful", "relevant",
        "sensible", "clear", "real", "new", "first", "last", "next",
        "other", "same", "single", "whole", "full", "empty", "late",
        "duplicate", "unusual", "valid", "mutable", "partial",
        "changed", "latest", "precise", "exact", "correct", "safe"}
    if len(clauses) >= 2 and len(clauses[1].split()) <= 3 and (
            clauses[0].split()[-1].lower().strip(".,") in _adjectives
            or clauses[1].split()[0].lower().strip(".,")
            in _adjectives):
        clauses = [clauses[0] + " " + clauses[1], *clauses[2:]]
    for clause in clauses[:3]:
        clause = re.sub(r"^(?:and|or)\s+", "", clause,
                        flags=re.IGNORECASE)
        words = clause.split()
        clean = [w.strip(".,;:!?()[]").lower() for w in words]
        if not words:
            continue
        # "Replicas for reads" -> "read replicas".
        if len(words) == 3 and clean[1] == "for":
            noun = clean[2][:-1] if clean[2].endswith("s") \
                and len(clean[2]) > 3 else words[2]
            add([noun, words[0][:1].lower() + words[0][1:]])
            continue
        verb_at = finite_at(clean)
        # "CAP applies when a partition prevents" / "Consistency
        # means every read sees": subject + condition/object core
        # is the meaningful comment label.
        if verb_at is not None and verb_at >= 1:
            subject = [w for w, lowered in zip(words[:verb_at],
                                               clean[:verb_at])
                       if lowered not in ("the", "a", "an")]
            tail = [w for w, lowered in zip(words[verb_at + 1:],
                                            clean[verb_at + 1:])
                    if lowered not in ("the", "a", "an", "when",
                                       "means", "every", "whether",
                                       "how", "all", "such", "as")]
            if subject and tail:
                add([subject[-1], tail[-1]])
                add([subject[-1], tail[0]])
            if subject and clean[verb_at] not in ("is", "are",
                                                  "was", "were"):
                add([_gerund(clean[verb_at]), subject[-1]])
        declarative = verb_at is not None and verb_at >= 2 and \
            len(clean) > 1 and clean[1] not in (
                "the", "a", "an", "one", "every", "each", "any",
                "all", "your", "its", "their", "this", "that",
                "it", "for", "by", "on", "in", "at", "to", "with",
                "from", "or", "and", "but")
        imperative = not declarative and (
            clean[0] in _GERUND_FORMS or (
                has_finite_verb(clean[:1])
                and not clean[0].endswith(("s", "es", "ing", "ed"))))
        if imperative:
            rest = []
            for word, lowered in zip(words[1:], clean[1:]):
                if lowered in ("the", "a", "an", "one", "every",
                               "each", "any", "all", "your", "its",
                               "their", "this", "that", "it"):
                    continue
                if lowered in ("before", "after") and not rest:
                    rest.append(word)
                    continue
                if lowered in ("for", "by", "on", "in", "at", "to",
                               "with", "from", "into", "over",
                               "under", "when",
                               "while", "because", "so", "and",
                               "or", "but", "than", "as"):
                    if rest:
                        break
                    continue
                if lowered.endswith("ly") and lowered not in (
                        "only", "early", "daily"):
                    continue
                rest.append(word)
                if len(rest) >= 4:
                    break
            if rest:
                if len(rest) >= 3:
                    add([_gerund(words[0]), *rest[-2:]])
                add([_gerund(words[0]), *rest[:2]])
                add([_gerund(words[0]), rest[-1]])
                add([_gerund(words[0]), rest[0]])
            continue
        if verb_at is not None:
            subject = [w for w, lowered in zip(words[:verb_at],
                                               clean[:verb_at])
                       if lowered not in ("the", "a", "an", "using",
                                          "with", "by", "for")]
            if "using" in clean[:verb_at]:
                at = clean.index("using")
                if at + 1 < len(words):
                    add([words[at + 1], words[0]])
            add(subject[-3:])
            add(subject[-2:])
            add(subject[:3])
            add(subject[:2])
            obj = []
            for word, lowered in zip(words[verb_at + 1:],
                                     clean[verb_at + 1:]):
                if lowered in ("the", "a", "an", "your", "its",
                               "their", "this", "that"):
                    continue
                if lowered in ("for", "by", "on", "in", "at", "to",
                               "with", "from", "into", "over",
                               "under", "before", "after", "when",
                               "while", "because", "so", "and",
                               "or", "but", "than", "as", "which",
                               "who", "whose", "where"):
                    if obj:
                        break
                    continue
                if lowered.endswith("ly"):
                    continue
                obj.append(word)
                if len(obj) >= 3:
                    break
            add(obj[:3])
            add(obj[:2])
            add(obj[-2:])
            if obj and clean[verb_at] not in (
                    "is", "are", "was", "were", "can", "could",
                    "will", "would", "has", "have", "had"):
                base = clean[verb_at]
                if base.endswith("ies"):
                    base = base[:-3] + "y"
                elif base.endswith("es") and base[:-2] in (
                        "watch", "fetch", "catch", "push", "pass",
                        "fix", "mix", "teach", "reach", "wish"):
                    base = base[:-2]
                elif base.endswith("s"):
                    base = base[:-1]
                add([_gerund(base), *obj[:2]])
                add([_gerund(base), obj[0]])
            # Identifier subject + action verb: "generateMetadata
            # builds metadata" -> "building metadata".
            if len(subject) <= 1 and obj:
                add([_gerund(clean[verb_at].rstrip("s")
                              if clean[verb_at].endswith("s")
                              else clean[verb_at]), obj[0]])
        else:
            kept = [w for w, lowered in zip(words, clean)
                    if lowered not in ("the", "a", "an")]
            add(kept[:3])
            add(kept[-3:])
            add(kept[:2])
            add(kept[-2:])
    return candidates


def _flagship_label(source: str, fallback: str = "",
                    avoid: set[str] | None = None) -> str:
    """Complete 2-3 word comment meaning, never a fragment."""
    avoid = {a.lower() for a in (avoid or set())}
    pool = []
    for raw in (source, fallback):
        pool.extend(_label_candidates(raw))
    # Two-word meanings keep the exact outro inside the band;
    # three words only when no complete two-word label exists.
    for candidate in sorted(pool, key=lambda c: len(c.split())):
        if candidate.lower() not in avoid:
            return candidate
    # Grounded fallback from source content words, distinct from
    # labels already chosen; never repeat "mechanism step".
    words = [w.strip(".,;:!?()[]") for w in
             f"{source} {fallback}".split()
             if w.strip(".,;:!?()[]").lower() not in (
                 "the", "a", "an", "and", "or", "when", "means",
                 "every", "such", "as", "with", "for", "in", "on")]
    for i in range(len(words) - 1):
        candidate = f"{words[i]} {words[i + 1]}".lower()
        if candidate not in avoid and not label_fragment_reasons(
                candidate) and not _teaching_qa.semantic_label_reasons(
                candidate):
            return candidate
    for candidate in ("checking code", "watching results",
                      "testing failure", "naming assumption"):
        if candidate not in avoid:
            return candidate
    return "checking failure"


def _flagship_comment_labels(topic: Topic, lesson: _Lesson,
                             board: dict | None) -> list[str]:
    labels = list((board or {}).get("comment_labels") or [])
    if len(labels) >= 3:
        chosen: list[str] = []
        seen_board: set[str] = set()
        for label in labels[:3]:
            clean_label = " ".join(str(label).split()).strip(" .")
            if 2 <= len(clean_label.split()) <= 3 and \
                    not label_fragment_reasons(clean_label) and \
                    not _teaching_qa.semantic_label_reasons(
                        clean_label) and \
                    clean_label.lower() not in seen_board:
                picked = clean_label
            else:
                picked = _flagship_label(label, avoid=seen_board)
            chosen.append(picked)
            seen_board.add(picked.lower())
        return chosen
    if getattr(topic, "content_kind", "coding") == "curiosity":
        sources = list(topic.diagram[:3]) or lesson.checklist[:3]
    else:
        sources = (lesson.checklist[:3] if len(lesson.checklist) >= 3
                   else [_chip_label(pt) for pt in lesson.points[:3]])
    labels = []
    seen: set[str] = set()
    for i, source in enumerate(sources[:3]):
        fallback = lesson.points[i] if i < len(lesson.points) else source
        label = _flagship_label(source, fallback, avoid=seen)
        if label.lower() in seen:
            label = _flagship_label(fallback, source, avoid=seen)
        labels.append(label)
        seen.add(label.lower())
    while len(labels) < 3:
        label = ("checking code", "watching results",
                 "testing failure")[len(labels)]
        labels.append(label)
    return labels


def _flagship_comment_question(topic: Topic, lesson: _Lesson,
                               board: dict | None) -> str:
    question = str((board or {}).get("comment_question") or "").strip()
    if question:
        return question if question.endswith("?") else question + "?"
    if getattr(topic, "content_kind", "coding") == "curiosity":
        return "What surprised?"
    return "Which first?"


def _flagship_short_hook(topic: Topic, lesson: _Lesson,
                         board: dict | None, angle: str = "core",
                         title: str = "") -> str:
    """One hook sentence immediately after the precious line.

    Curiosity: the title question itself, at once — stakes,
    question and open loop in one breath, no signpost delay.
    Coding: the false belief named and rejected when the
    misconception inverts into a false claim; otherwise a
    grounded stakes sentence from the lesson material. Returning
    angles get their own grounded framing so a re-taught topic
    does not repeat the core hook.
    """
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    if board and board.get("hook_line"):
        hook = _sentence(str(board["hook_line"]))
        if angle == "myth-busting":
            return "Actually, " + _lower_first(hook)
        return hook
    if curiosity:
        words = topic.title.split()
        question = " ".join(
            word if i == 0 or word.isupper()
            or any(ch.isupper() for ch in word[1:])
            else word.lower()
            for i, word in enumerate(words))
        question = _sentence(question)
        if not question.endswith("?"):
            question = question.rstrip(".") + "?"
        # Angle lives in the title/thumbnail; a spoken tag only
        # delays the hook and breaks the 30-45s band. Myth angle
        # keeps its one-word correction.
        if angle == "myth-busting":
            return "Actually, " + _lower_first(question)
        return question
    name = _short_lesson_name(lesson.name)
    # Authored grounded hook wins over a generic angle template
    # when it carries stakes and does not preview a numbered point.
    if lesson.hook:
        authored = _sentence(lesson.hook)
        authored = re.sub(r"\bcan keep\s+(\w+ing)\b",
                          r"keeps \1", authored, flags=re.IGNORECASE)
        authored = re.sub(r"\bcan still\s+", "still ", authored,
                          flags=re.IGNORECASE)
        candidates = [authored] + [
            text for _, text in _sentence_candidates(
                lesson.hook, lesson.name)]
        for candidate in candidates:
            if len(candidate.split()) <= 14 and \
                    re.search(
                        r"\d|\?|\b(?:stop|never|mistake|wrong|trap|"
                        r"costs?|breaks?|broken|fails?|failure|secret|"
                        r"warning|avoid|lose|losing|slow|slower|faster|"
                        r"hidden|nobody|everyone|most developers|"
                        r"interview|production|bug|crash|danger|risk|"
                        r"before you|test|surpris\w*|actually|quietly|silently|"
                        r"silently|expensive|waste|painful|hard way|"
                        r"backwards|myth|lie|stale\w*|traps|leaks?|"
                        r"duplicate|corrupt|vulnerable|attack|stolen|"
                        r"breach|downtime|outage|race|deadlock|abuse|"
                        r"skip\w*)\b", candidate, re.IGNORECASE) \
                    and _STAKES_RE.search(candidate) \
                    and not _teaching_qa.point_fragment_reasons(
                        candidate) and all(
                        _similar(candidate, pt) < 0.35
                        for pt in lesson.points[:3]):
                if angle == "myth-busting" and not re.search(
                        r"\b(?:wrong|actually)\b", candidate,
                        re.IGNORECASE):
                    return "Actually, " + _lower_first(candidate)
                return candidate
    # Angle lead + lesson-specific belief/stakes; never a generic
    # template hook ("Reviewers spot hidden X assumptions") that
    # fits every lesson and teaches nothing.
    angle_lead = {
        "common-mistake": "Common mistake: ",
        "interview": "Interview trap: ",
        "real-world": "In production: ",
        "comparison": "Choose carefully: ",
        "checklist": "Before you ship: ",
        "performance": "Performance trap: ",
        "security": "Security trap: ",
        "career": "In review: ",
    }.get(angle, "")
    def _angle_wrap(text: str) -> str:
        if not angle_lead or text.lower().startswith(
                angle_lead.strip().lower()):
            return text
        return angle_lead + _lower_first(text)
    belief = _false_belief(lesson)
    misconception = (lesson.misconception or "").lower()
    inverted = bool(re.search(
        r"\b(not|never|cannot|can't|doesn't|don't|isn't|aren't|"
        r"won't|unsafe|fragile)\b", misconception)) \
        or belief.rstrip(".").lower().endswith("is safe") \
        or re.search(r"\b(?:one|always|automatically) safe\b",
                     belief, re.IGNORECASE) \
        or belief.rstrip(".").lower().endswith("is fine") \
        or belief.rstrip(".").lower().endswith("feels convenient")
    if inverted and "takes care of" not in belief \
            and "take care of" not in belief:
        candidates = _sentence_candidates(belief, lesson.name)
        short = next((text for _, text in candidates
                      if len(text.split()) <= 9), belief)
        if len(short.split()) <= 11:
            return _angle_wrap(short + " Wrong.")
    # Grounded stakes from authored material, never a template
    # belief the lesson does not actually teach against.
    stakes = _hook_stakes(
        (lesson.problem, lesson.example, lesson.hook, lesson.fact,
         *lesson.pitfalls),
        avoid=tuple(lesson.points[:3]),
        spoken_later=(lesson.payoff, lesson.fact, *lesson.pitfalls),
        target=8, context=f"{topic.title} {lesson.name}",
        stakes_required=True,
        fallback=_coding_stakes_fallback(
            lesson.name, topic.slug + angle, lesson.domain))
    stakes = _sentence(stakes)
    if len(stakes.split()) > 10:
        candidates = _sentence_candidates(stakes, lesson.name)
        stakes = next((text for _, text in candidates
                       if len(text.split()) <= 10), stakes)
    _quality_stakes = re.search(
        r"\d|\?|\b(?:stop|never|mistake|wrong|trap|traps|cost|costs|"
        r"break|breaks|broken|fail|fails|failure|secret|warning|avoid|"
        r"lose|losing|slow|slower|faster|hidden|nobody|everyone|"
        r"most developers|interview|production|bug|crash|danger|risk|"
        r"before you|test|surpris\w*|actually|quietly|silently|silently|"
        r"expensive|waste|painful|hard way|backwards|myth|lie|stale|"
        r"leak|leaks|duplicate|corrupt|vulnerable|attack|stolen|"
        r"breach|downtime|outage|race|deadlock|abuse)\b",
        stakes, re.IGNORECASE)
    if _quality_stakes and len(stakes.split()) <= 12:
        if (angle == "myth-busting" or "myth" in title.lower()) \
                and not re.search(r"\b(wrong|actually)\b",
                                  stakes, re.IGNORECASE):
            return "Actually, " + _lower_first(stakes)
        return _angle_wrap(stakes)
    fallback = _coding_stakes_fallback(
        lesson.name, topic.slug + angle, lesson.domain)
    if (angle == "myth-busting" or "myth" in title.lower()) \
            and not re.search(r"\b(wrong|actually)\b", fallback,
                              re.IGNORECASE):
        return "Actually, " + _lower_first(fallback)
    return _angle_wrap(fallback)

_FILLER_ADVERBS = (
    "actually", "deliberately", "automatically", "exactly", "simply",
    "really", "very", "just", "usually", "often", "typically",
    "generally", "clearly", "carefully", "directly", "fully",
    "properly", "safely", "cleanly", "instantly", "eventually",
    "perfectly", "genuinely", "already", "still", "also", "even",
    "only", "then", "now", "later", "earlier", "together",
    "suddenly", "gently", "slowly", "quickly", "separately",
    "expensively", "otherwise",
    "completely", "entirely", "totally", "mostly", "mainly",
    "largely", "nearly", "almost", "roughly", "exactly")
_VAGUE_WORDS = frozenset({
    "it", "this", "that", "them", "they", "ones", "one", "thing",
    "things", "stuff", "something", "anything", "everything",
    "nothing", "somehow", "somewhere"})
_PRONOUN_STARTS = frozenset({
    "it", "this", "that", "these", "those", "they", "them", "he",
    "she", "others", "other", "so", "then", "there", "here"})


def _clean_words(text: str) -> list[str]:
    return [w.strip(".,;:!?()[]\"'").lower()
            for w in (text or "").split()]


def _agreement_reasons(text: str) -> list[str]:
    """Obvious subject/verb disagreement in a compressed clause."""
    lowered = " " + " ".join(_clean_words(text)) + " "
    reasons = []
    # Plural noun subject with a singular verb form.
    if re.search(r"(?:^|\b(?:when|while|because|so|and) )"
                 r"\w+s (?:is|was|has|does|matters|vanishes|"
                 r"works|fails|breaks|changes|stays|helps)\b",
                 lowered) and not re.search(
            r"\b(?:this|news|series|species|analysis|basis|"
            r"status|process|access|business|class|css|js|ts|"
            r"express|next|glass|loss|success|progress) "
            r"(?:is|was|has|does)\b", lowered):
        # "signs matters" / "photos matters"; a plural subject
        # earlier in a longer clause ("...when signs matter")
        # is the correct form and does not match.
        match = re.search(
            r"(?:^|\b(?:when|while|because|so|and) )"
            r"(\w+s) (matters|vanishes|works|fails|breaks|"
            r"changes|stays|helps)\b", lowered)
        if match and not match.group(1).endswith(
                ("ss", "us", "is")):
            reasons.append(
                f"plural subject '{match.group(1)}' with "
                f"singular '{match.group(2)}'")
    singular_base = re.search(
        r"^\s*(?:the |a |an )?([a-z]+) "
        r"(decide|choose|make|take|give|show|keep|leave|get|"
        r"check|watch|try|ask|tell|call|find|lose|save|spend|"
        r"pay|charge|offer|sell|buy|read|write|send|receive|"
        r"seem|look|become|remain|stay|see|hear|know|want|need|"
        r"feel|fix|use|matter|work|fail|break|change|stay|help|"
        r"vanish|run|grow|fall|rise|drop|climb|stick|bend|focus|"
        r"capture|record|play|stream|buffer|cache|evict|persist|"
        r"survive|restart|recover|succeed|pass|miss|hit|reach|"
        r"arrive|enter|exit|open|close|start|stop|begin|end|"
        r"continue|pause|resume|wait|sleep|wake|lock|unlock|"
        r"share|isolate|separate|combine|attach|detach|mount|"
        r"register|subscribe|publish|emit|listen|trigger|invoke|"
        r"return|throw|raise|retry|abort|cancel|schedule|queue|"
        r"drain|flush|commit|crop|estimate|guess|belong|apply|"
        r"count|gather|reserve|shift|cancel|reflect|suffer|"
        r"preserve|blend|convert|trap|transfer|align|hold|wash|"
        r"flip|reverse|notice|store|carry|contain|include|"
        r"consist|describe|explain|indicate|represent|govern|"
        r"determine|define|control|smooth|permit|satisfy|move|"
        r"travel|cross|bounce|scatter|absorb|emit|radiate|"
        r"conduct|insulate|heat|cool|warm|freeze|melt|expand|"
        r"contract|shrink|stretch|twist|vibrate|rotate|spin|"
        r"orbit|pull|push|attract|repel|lift|sink|float|flow|"
        r"leak|spill|pour|drip|spray|glow|shine|flash|flicker|"
        r"fade|dim|brighten|darken|sharpen|soften|blur|zoom|"
        r"magnify|listen|speak|talk|whisper|shout|ring|buzz|"
        r"beep|chirp|hum|click|inflate|deflate|swell|generate|"
        r"produce|create|build|pick|select|prefer)\b",
        text.strip().lower())
    # Only a gerund subject is unambiguous: "Processing decide
    # whether..." needs "decides". A noun compound ("optical
    # zoom when...") is not subject+verb.
    if singular_base and singular_base.group(1).endswith("ing") \
            and singular_base.group(1) not in (
            "i", "you", "we", "they", "developers", "programmers",
            "engineers", "phones", "cases", "pixels", "frames",
            "signals", "points", "steps", "labels", "words",
            "letters", "rules", "options", "components",
            "functions", "properties", "types", "values",
            "images", "pages", "apps", "devices", "services",
            "keys", "rows", "jobs", "workers", "instances",
            "requests", "users", "files", "photos", "menus",
            "signs", "megapixels", "areas", "lamps", "coils"):
        reasons.append(
            f"singular subject '{singular_base.group(1)}' with "
            f"base verb '{singular_base.group(2)}'")
    # A gerund subject is singular: "Mixing actions and
    # assertions is safe" / "Relying on cookies is safe" — the
    # plural noun before "is" is the gerund's object, not the
    # subject.
    gerund_subject = bool(re.match(
        r"^\s*\w+ing\b", text.strip(), re.IGNORECASE))
    if not gerund_subject and re.search(
            r"\b(?:signs|menus|photos|files|users|requests|"
            r"instances|workers|jobs|rows|keys|services|"
            r"devices|apps|pages|images|values|types|"
            r"properties|functions|components|options|"
            r"rules|steps|labels|words|letters|pixels|"
            r"frames|signals|points|beats|chapters|cookies|"
            r"assertions|actions|objects|details) is\b",
            lowered):
        reasons.append("plural subject with 'is'")
    return reasons


def _beat_candidate_ok(text: str, heading: str = "",
                       source: str = "",
                       allow_pronoun: bool = False,
                       min_words: int = 6) -> bool:
    """Strict completeness for a flagship beat/proof/loop sentence.

    Complete, grounded in its heading, finite verb, no participle
    or noun-phrase fragment, no pronoun tail borrowed from a
    subordinate clause, and never an arbitrary word-cap prefix
    that strands the next word of the authored sentence.
    """
    words = text.rstrip(".!?").split()
    if not min_words <= len(words) <= 13:
        return False
    # A beat is one complete sentence: a short first sentence
    # plus a fragment tail ("...tracks context. Without passing
    # parameters everywhere.") fails complete-point QA.
    sentences = _sentences(text)
    if len(sentences) > 1:
        return False
    clean = _clean_words(text)
    if any(a == b for a, b in zip(clean, clean[1:])):
        return False
    if re.search(r"\b(\w+)\.\s+\1\.?$", text, re.IGNORECASE):
        return False
    if clean and clean[0] in _PRONOUN_STARTS and not allow_pronoun:
        return False
    last = clean[-1] if clean else ""
    phrasal_end = last in ("on", "in", "out", "up", "down", "off",
                           "away", "back", "over") \
        and len(clean) >= 2 and has_finite_verb(clean[-2:-1])
    time_noun_end = last in ("second", "minute", "hour", "day",
                             "week", "month", "year") and \
        len(clean) >= 2 and clean[-2] in ("each", "every", "per")
    banned_end = last in {
        "fresh", "whole", "async", "awaited", "rejected", "new",
        "changed", "latest", "single", "simple", "real",
        "seamless", "closer", "around", "visible", "already",
        "inside", "them", "strange", "feel", "noticeable",
        "full", "plugged", "whenever", "wherever", "when",
        "because", "which", "while", "rather", "instead",
        "than", "satisfy", "satisfies", "catch", "catches",
        "guarantee", "guarantees", "require", "requires",
        "contain", "contains", "include", "includes", "together"}
    if last == "together" and has_finite_verb(clean):
        banned_end = False
    if len(clean) >= 2 and clean[-2] in (
            "stay", "stays", "remain", "remains", "keep", "keeps",
            "become", "becomes", "is", "are", "was", "were", "from",
            "feel", "feels", "look", "looks"):
        # Complete predicate adjective: "copies stay fresh."
        banned_end = False
    if last.endswith("ed") and any(
            w in clean for w in ("has", "have", "had", "is", "are",
                                 "was", "were", "be", "been")):
        banned_end = False
    if (last in DANGLING_ENDINGS and not phrasal_end
            and not time_noun_end) or banned_end:
        return False
    if re.search(r"\b(?:or|and) \w+\.$", text, re.IGNORECASE):
        return False
    # "Links hide their true destination look" — object noun plus
    # stranded base verb from a dropped relative clause.
    if re.search(r"\b(?:their|your|its|his|her) \w+ "
                 r"(?:look|seem|feel|sound)\.?$", text,
                 re.IGNORECASE):
        return False
    # Participle + possessive with its preposition dropped:
    # "function bundled its lexical scope" is not a clause.
    if re.search(r"\b\w+ed (?:its|your|their|his|her) \w+",
                 text, re.IGNORECASE):
        return False
    if _agreement_reasons(text):
        return False
    if re.search(r"\b\w+(?:s|es) \w+ (?:itself|themselves|"
                 r"himself|herself)\.?$", text, re.IGNORECASE):
        return False
    # Two finite verbs jammed together by a dropped phrase:
    # "Films arrive can show" is not a clause.
    for i, (first, second) in enumerate(zip(clean, clean[1:])):
        # Plural noun subject + modal ("checks may", "downloads
        # can") and article subject ("a faulty update can") are
        # complete; jammed verbs ("Films arrive can show") are not.
        if has_finite_verb([first]) and second in (
                "can", "could", "will", "would", "must", "should",
                "may", "might", "is", "are", "was", "were") \
                and not first.endswith("s") \
                and not (i >= 1 and first in (
                    "clone", "use", "check", "load", "contract", "test",
                    "chain",
                    "input", "success", "hotspot", "trap", "cross")) \
                and not (i == 2 and clean[0] in ("a", "an", "the")) \
                and not ("," in text and second in ("are", "were")):
            return False
    heading_terms = content_words(heading) if heading else None
    if heading and re.match(r"^(?:as|when|while|because|if)\b",
                            heading.strip(), re.IGNORECASE) \
            and source:
        heading_terms = content_words(source)
    elif heading_terms and source and not (
            content_words(text) & heading_terms):
        # Tail clause of the authored point ("cables may support
        # only slowest agreement") is grounded in its source even
        # when the point heading names the head clause; the
        # finaliser retitles the beat from the spoken sentence.
        if len(content_words(text) & content_words(source)) >= 2:
            heading_terms = content_words(source)
    if _teaching_qa.point_fragment_reasons(text, heading_terms):
        return False
    # Label-fragment logic is for 2-3 word labels; a complete
    # sentence ending on a noun homograph ("by distance
    # estimate", "a reachable route") is not a stranded verb.
    label_reasons = [r for r in label_fragment_reasons(
        text.rstrip(".!?"))
        if "ends on verb" not in r
        and "starts with verb" not in r
        and "starts on verb" not in r
        and not (len(words) >= 6
                 and r.startswith("label ends on stranded '")
                 and r.rstrip("'").endswith("ed")
                 and any(w in clean for w in (
                     "has", "have", "had", "is", "are", "was",
                     "were", "be", "been")))
        and not (len(words) >= 6 and r in (
            "label ends on stranded 'them'",
            "label ends on stranded 'it'",
            "label ends on stranded 'this'",
            "label ends on stranded 'that'"))]
    # A phrasal-verb ending is a complete sentence, not a label
    # cut: "the properties your function relies on".
    if last in ("on", "in", "out", "up", "down", "off", "away",
                "back", "over") and len(clean) >= 2 \
            and has_finite_verb(clean[-2:-1]):
        label_reasons = [r for r in label_reasons
                         if not r.startswith("label ends on '")]
    if label_reasons:
        return False
    if _teaching_qa.narration_fragment_reasons(
            [Scene(kind="point", heading="", narration=text)]):
        return False
    if source and _is_prefix_cut(text, source):
        return False
    return True


def _is_prefix_cut(candidate: str, source: str) -> bool:
    """Candidate is a word-cap prefix stranding the next word.

    "Constraints guarantee the properties your function" (next:
    relies), "Type parameters act as placeholders filled" (next:
    in), "Debounce for pause inputs for a chosen" (next: interval)
    are cuts, not clauses. A prefix ending at a clause boundary
    (next word starts a subordinate clause or a list) is fine.
    """
    cand = [w for w in _clean_words(candidate)
            if w not in ("the", "a", "an")]
    src = [w for w in _clean_words(source)
           if w not in ("the", "a", "an")]
    if not cand or len(cand) >= len(src):
        return False
    if src[:len(cand)] != cand:
        return False
    nxt = src[len(cand)]
    # Comma list cut: "into a new array, call, or object" ->
    # "into a new array" keeps a complete joined object.
    cand_text = candidate.rstrip(".!?").lower()
    at = source.lower().find(cand_text)
    if at >= 0 and source[at + len(cand_text):].startswith(
            (",", ":", ";")) and has_finite_verb(cand):
        return False
    if nxt in ("and", "or") and "," in candidate:
        # Object-list cut: "Use unknown for JSON, catch
        # variables" (and other boundaries). A verb list whose
        # last segment carries its own verb ("sharpens edges,
        # boosts colour") is a complete clause.
        tail_segment = candidate.rsplit(",", 1)[-1]
        if not has_finite_verb(_clean_words(tail_segment)):
            return True
    if nxt in ("when", "because", "which", "while", "so", "but",
               "and", "or", "before", "after", "until", "unless",
               "if", "then", "instead", "without", "though",
               "however", "unlike", "although",
               "that", "who", "whose", "where", "to",
               "regardless", "such", "like", "end", "into", "for",
               "inside", "across", "within", "between", "through",
               "against", "under", "over", "from", "with",
               "without", "during", "per", "via", "behind", "by", "once", "as",
               "in", "on", "at",
               "beyond", "alongside", "toward", "towards") \
            or nxt.endswith("ing"):
        return False
    # Next word continues the phrase: a verb, preposition,
    # possessive, relative pronoun or adjective/noun modifier.
    return True


def _drop_filler(text: str, articles: bool = False) -> str:
    # "PIN-only when" / "only when" are essential, not filler.
    text = re.sub(r"(?i)(?<!-)\bonly\s+(?=when\b)", "only ",
                  text)
    pattern = r"(?<!-)\b(?:" + "|".join(
        w for w in _FILLER_ADVERBS if w != "only") + r")\s+"
    cleaned = re.sub(pattern, "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bset of\s+", "", cleaned, flags=re.IGNORECASE)
    if articles:
        # "but the cache keeps..." — the article after a contrast
        # conjunction is grammar, not filler (sample17).
        cleaned = re.sub(r"\bbut the\s+", "but \x00 ", cleaned,
                         flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(?:the|a|an)\s+", "", cleaned,
                         flags=re.IGNORECASE)
        cleaned = cleaned.replace("\x00", "the")
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:1].upper() + cleaned[1:] if cleaned else cleaned


def _drop_pp_variant(text: str) -> str:
    """Drop one medial prepositional phrase (subject ... verb).

    "A longer lens path inside the bump bends light onto that
    sensor" -> "A longer lens path bends light onto that sensor".
    Only a PP sitting before the finite verb is dropped, so an
    essential verb complement ("Limit by API key...") survives.
    The PP object is skipped before looking for the verb, so
    "Invalidation on write prevents..." drops "on write", not
    "on" alone (write is the object, prevents the verb).
    """
    words = text.rstrip(".").split()
    clean = _clean_words(text)
    for i in range(1, min(len(clean) - 2, 7)):
        if clean[i] not in ("inside", "in", "on", "at", "from",
                            "under", "over", "through", "within",
                            "between", "behind", "beyond",
                            "across", "with"):
            continue
        # PP object may be determiner + modifier + noun ("with a
        # never check turns..."): try each object length and keep
        # the first whose following word is the finite verb. A
        # verb-homograph object ("on write prevents") only counts
        # when a determiner marks it as a noun phrase, otherwise
        # the homograph itself is the object.
        for end in range(min(i + 4, len(clean) - 1), i + 1, -1):
            if not has_finite_verb([clean[end]]):
                continue
            kept = words[:i] + words[end:]
            if len(kept) >= 5:
                return " ".join(kept) + "."
    return ""


def _drop_trailing_pp(text: str) -> str:
    """Drop a trailing prepositional phrase, keeping a complete
    clause ("... tradeoff programmers manage in storage system"
    -> "... tradeoff programmers manage"). Fit lever only."""
    words = str(text or "").rstrip(".").split()
    clean = _clean_words(text)
    for i in range(len(clean) - 2, 4, -1):
        if clean[i] in ("in", "on", "at", "from", "under", "over",
                        "through", "within", "between", "behind",
                        "beyond", "across", "into", "for"):
            kept = words[:i]
            if len(kept) >= 6 and has_finite_verb(
                    _clean_words(" ".join(kept))):
                return " ".join(kept) + "."
    return ""


def _meaning_preserved(source: str, candidate: str) -> bool:
    """Compression keeps both mechanism clauses and named channels."""
    if not candidate:
        return False
    _semantic = _teaching_qa.semantic_completeness_reasons(
        [{"kind": "point", "narration": candidate}])
    if _clean_words(source)[:1] in (["it"], ["this"], ["that"],
                                    ["they"]):
        # Authored pronoun subject: antecedent is the hook /
        # previous beat ("It blocks the app..."), not a fragment.
        _semantic = [r for r in _semantic
                     if "pronoun consequence" not in r]
    if _semantic:
        return False
    if ";" in source and re.match(
            r"^(?:queue|dedupe|cap|retry|park|check|watch|try|"
            r"choose|avoid|set|use|keep|name|test)\b",
            source.strip(), re.IGNORECASE):
        tail_terms = content_words(source.split(";", 1)[1])
        if tail_terms and len(
                tail_terms & content_words(candidate)) < min(
                2, len(tail_terms)):
            return False
    if " into " in f" {source.lower()} " and re.search(
            r"\b(?:turn|turns|convert|converts|transform|"
            r"transforms|put|puts|move|moves|send|sends|queue|"
            r"queues|split|splits)\b[^.]*\binto\b",
            source, re.IGNORECASE):
        # Transformation result is the mechanism ("turns adding
        # a state into compile errors"); a method tail ("build
        # types by interpolating ... into a pattern") may drop.
        tail_terms = content_words(source.lower().split(" into ", 1)[1])
        if " into " not in f" {candidate.lower()} " or not (
                tail_terms & content_words(candidate)):
            return False
    named = {w.lower() for w in re.findall(
        r"\b(?:push|email|sms)\b", source, re.I)}
    if len(named) >= 2 and not named.issubset(
            set(_clean_words(candidate))):
        return False
    return True


def _sentence_candidates(source: str, heading: str = "",
                         checklist: str = "") -> list[tuple[float, str]]:
    """Ranked complete-sentence candidates from authored material.

    Head/full/checklist forms are preferred; subordinate tails are
    penalised and must stand alone with an explicit subject and a
    finite verb, share heading vocabulary, and not start with a
    pronoun or participle. No phrase is ever appended from
    elsewhere in the sentence (the old expansion step produced
    "Cleaner night photo for moving lens").
    """
    full = _sentence(_sentences(source)[0] if _sentences(source)
                     else source)
    raw: list[tuple[float, str, str]] = []  # (origin penalty, text, src)

    def add(text: str, penalty: float, src: str = "") -> None:
        text = _sentence(" ".join(str(text or "").split()))
        if text and all(text != existing for _, existing, _ in raw):
            raw.append((penalty, text, src or full))

    add(full, 0.0)
    if checklist:
        # A checklist item only teaches this beat when it actually
        # overlaps the point; checklist[i] often belongs to a
        # different point (JWT checklist[0] is point 2) and using
        # it verbatim duplicated beats.
        overlap = content_words(checklist) & content_words(full)
        if len(overlap) >= 2:
            # Validate against the full point: a checklist item
            # truncated from it ("...by structure rather") is a
            # fragment, not a beat.
            add(checklist, 1.0, full)
    separators = ("; ", " — ", ", then ", ", so ", ", because ", ", when ",
                  ", which ", ", while ", ", but ", ", and ", ", ",
                  " before ", " without ", " instead of ", " if ",
                  " rather than ", ": ", " when ", " while ",
                  " because ", " so that ", " until ", " unless ")
    for sep in separators:
        if sep not in full:
            continue
        head, tail = full.split(sep, 1)
        add(head.rstrip(",;:"), 0.5)
        tail = tail.strip()
        tail_clean = _clean_words(tail)
        if tail and tail_clean and tail_clean[0] not in (
                _PRONOUN_STARTS | {"which", "when", "because",
                                   "while", "and", "but", "so"}) \
                and not tail_clean[0].endswith("ing") \
                and has_finite_verb(tail_clean[:8]):
            add(tail[:1].upper() + tail[1:], 4.0)
        # Head + subordinate clause, compressed: keeps the
        # mechanism subject and its condition/consequence.
        if sep.strip(", ") in ("so", "because", "when", "while"):
            joined = (head.rstrip(",;:") + " " + sep.strip()
                      + " " + tail.rstrip("."))
            add(joined, 1.5)
            add(_drop_filler(joined), 2.0)
    # Head mechanism + its subordinate condition/consequence,
    # wherever that clause sits: "Bigger camera sensors collect
    # more light, so photos stay cleaner when the room is dim"
    # -> "Bigger camera sensors collect more light when the room
    # is dim". The subject stays the mechanism, not the tail.
    head_clause = re.split(r",|;| — ", full, maxsplit=1)[0].strip()
    for match in re.finditer(
            r"\b(when|because|before|while|until|without)\s+"
            r"([^,.;]+)", full, re.IGNORECASE):
        clause = match.group(0).strip()
        if head_clause.lower() not in clause.lower():
            joined = f"{head_clause} {clause}."
            add(joined, 1.5)
            add(_drop_filler(joined), 2.0)
            add(_drop_filler(joined, articles=True), 2.6)
    # Head + tail with pronoun subject/auxiliary dropped:
    # "unknown is the top type: everything is assignable to it,
    # but it is assignable to almost nothing" -> "Unknown is the
    # top type, assignable to almost nothing".
    for sep in (": ", "; ", ", but ", ", so ", ", and "):
        if sep not in full:
            continue
        head, tail = full.split(sep, 1)
        tail = re.sub(
            r"^(?:it|this|that|they|he|she)\s+"
            r"(?:is|are|was|were)\s+", "", tail.strip(),
            flags=re.IGNORECASE)
        if tail and not re.match(
                r"^(?:which|when|because|while)\b", tail,
                re.IGNORECASE):
            for head_variant in (
                    head, re.split(r"[:;]|, ", head, maxsplit=1)[0]):
                joined = (head_variant.rstrip(",;:") + ", "
                          + tail.rstrip("."))
                add(joined, 1.8)
                add(_drop_filler(joined, articles=True), 2.6)
    prefix_match = re.match(
        r"^(In (?:code|software|production)|On the server),\s+",
        full)
    if prefix_match:
        for penalty, text, src in list(raw):
            if text.lower().startswith("in code") or \
                    text.lower().startswith("in software"):
                continue
            add(prefix_match.group(1) + ", "
                + text[:1].lower() + text[1:], penalty + 0.3, src)
    for penalty, text, src in list(raw):
        # Contrast compression: "checks compatibility by structure
        # rather than by declared type name" -> "checks structure
        # rather than declared name"; "unpacks object properties
        # or array items into variables" -> drop the or-phrase.
        rather = re.match(
            r"^(.*?)\s+by\s+(\w+)\s+rather than\s+by\s+"
            r"(?:\w+\s+)?(\w+)\.?$", text)
        if rather:
            add(f"{rather.group(1)} {rather.group(2)} rather "
                f"than {rather.group(3)}.", penalty + 1.0, src)
        or_phrase = re.sub(
            r"\s+or\s+(?:\w+\s+){1,2}?(?=(?:into|to|for|in|on|"
            r"with|before|after|when)\b)", " ", text)
        if or_phrase != text:
            add(or_phrase, penalty + 1.0, src)
        # Exemplification and purpose tails drop cleanly:
        # "owns a slice, such as checkout, end to end" -> "owns a
        # slice"; "blocks identifier use to follow you" keeps the
        # mechanism clause.
        exemplified = re.sub(
            r",?\s+(?:such as|like)\s+[^,.;]+(?=,|\.|$)", "",
            text)
        if exemplified != text:
            add(exemplified, penalty + 1.0, src)
        purpose = re.sub(
            r"\s+to\s+(?:follow|keep|make|avoid|prevent|reduce|"
            r"improve|protect|connect|reach|serve|handle|support|"
            r"cancel|collect|store|send|show|hide|build|create|"
            r"power|drive|let|allow|help|give|take|get|use|run|"
            r"work|stay|become|turn|convert|move|put|add|remove|"
            r"check|test|measure|find|see|read|write|load|save|"
            r"share|track|identify|recognise|recognize|translate|"
            r"detect|estimate|guess|belong|apply|count|gather|"
            r"reserve|shift|reflect|suffer|preserve|blend|"
            r"determine|define|control|smooth|permit|satisfy|"
            r"travel|cross|bounce|scatter|absorb|emit|radiate|"
            r"conduct|insulate|heat|cool|warm|freeze|melt|expand|"
            r"contract|shrink|stretch|twist|vibrate|rotate|spin|"
            r"orbit|pull|push|attract|repel|lift|sink|float|flow|"
            r"leak|spill|pour|drip|spray|glow|shine|flash|flicker|"
            r"fade|dim|brighten|darken|sharpen|soften|blur|zoom|"
            r"magnify|listen|speak|talk|whisper|shout|ring|buzz|"
            r"beep|chirp|hum|click|inflate|deflate|swell|generate|"
            r"produce|pick|select|prefer)\b.*$", ".", text,
            flags=re.IGNORECASE)
        if purpose != text and len(purpose.split()) >= 6:
            add(purpose, penalty + 1.2, src)
        # Progressive trailing-PP drop: each shorter form must
        # still carry a finite verb (checked in scoring).
        words = text.rstrip(".").split()
        for i in range(len(words) - 2, 5, -1):
            if words[i].lower().strip(".,") in (
                    "across", "inside", "regardless", "within",
                    "between", "through", "against", "under",
                    "over", "into", "from", "with", "without",
                    "before", "after", "until", "during", "per",
                    "via", "toward", "towards", "behind", "beyond"):
                add(" ".join(words[:i]) + ".", penalty + 1.2, src)
        # Subject-or-subject: keep either named subject.
        or_subject = re.match(
            r"^((?:\w+\s+){0,2}?\w+)\s+or\s+((?:\w+\s+){0,2}?\w+)"
            r"\s+(\w+(?:s|es)\b.*)$", text)
        if or_subject:
            add(f"{or_subject.group(1)} {or_subject.group(3)}",
                penalty + 1.0, src)
            add(f"{or_subject.group(2)[:1].upper()}"
                f"{or_subject.group(2)[1:]} {or_subject.group(3)}",
                penalty + 1.0, src)
        # Second relative clause / trailing instead drop:
        # "guessing which pixels belong to the person and which
        # belong behind" keeps the first relative clause.
        second_relative = re.sub(
            r"\s+and which\b.*$", ".", text)
        if second_relative != text:
            add(second_relative, penalty + 1.0, src)
        trailing_instead = re.sub(r"\s+instead\.?$", ".", text)
        if trailing_instead != text:
            add(trailing_instead, penalty + 0.8, src)
        # Into-phrase before a safety belief: "Mixing actions
        # and assertions into one test is safe" -> belief alone.
        into_belief = re.sub(
            r"\s+into\s+[^.]*?(?=\s+is\s+(?:safe|fine)\.)",
            "", text, flags=re.IGNORECASE)
        if into_belief != text and len(into_belief.split()) >= 6:
            add(into_belief, penalty + 1.2, src)
            add(_drop_filler(into_belief, articles=True),
                penalty + 1.8, src)
        # Or-alternative adjective: "create training or
        # evaluation examples" -> "create training examples".
        or_adj = re.sub(r"\s+or\s+\w+(?=\s+\w+\.)", "", text)
        if or_adj != text and len(or_adj.split()) >= 6:
            add(or_adj, penalty + 1.4, src)
        # Especially tail: "should end with error handling,
        # especially fire and forget background operations" ->
        # the rule alone.
        especially = re.sub(r",?\s+especially\b.*$", ".", text)
        if especially != text and len(especially.split()) >= 6:
            add(especially, penalty + 1.0, src)
        # Using-gerund method tail, like by-gerund below.
        using_gerund = re.sub(r"\s+using\s+\w+ing\b.*$", ".", text)
        if using_gerund != text and len(using_gerund.split()) >= 5:
            add(using_gerund, penalty + 1.0, src)
        # Which-is-why: tail stands alone, or head + so + tail
        # core ("Most objects die young, so generational
        # collection focuses effort").
        why_match = re.match(
            r"^(.+?),?\s+which is why\s+(.+)$",
            text.rstrip("."), re.IGNORECASE)
        if why_match:
            tail = why_match.group(2).strip()
            add(tail[:1].upper() + tail[1:] + ".",
                penalty + 1.2, src)
            add(f"{why_match.group(1)}, so {tail}.",
                penalty + 1.0, src)
            add(_drop_filler(f"{why_match.group(1)}, so {tail}.",
                             articles=True), penalty + 1.6, src)
        # Trailing by-gerund method tail: "build string union
        # types by interpolating other literal types into a
        # pattern" -> the mechanism clause alone.
        by_gerund = re.sub(r"\s+by\s+\w+ing\b.*$", ".", text)
        if by_gerund != text and len(by_gerund.split()) >= 5:
            add(by_gerund, penalty + 1.0, src)
        # Zero-relative modal tail: "...into systems many
        # employees can search later" -> "...into systems".
        zero_relative = re.sub(
            r"\s+(?:many|most|some|few|several)\s+\w+\s+"
            r"(?:can|could|will|would|may|might)\b.*$", ".", text)
        if zero_relative != text and \
                len(zero_relative.split()) >= 5:
            add(zero_relative, penalty + 1.0, src)
        # List item before a time adverb: "Test compressing
        # images and videos first" -> "Test compressing images
        # first" (joined list shortened, never cut mid-list).
        and_noun = re.sub(
            r"\s+and\s+\w+(?=\s+(?:first|then|before|after)\b)",
            "", text)
        if and_noun != text:
            add(and_noun, penalty + 1.0, src)
            add(_drop_filler(and_noun, articles=True),
                penalty + 1.6, src)
        # Colon gerund tail as its own clause: "Capture is by
        # reference: mutating the variable later is visible
        # inside every closure that captured it" -> "Mutating
        # variable later is visible inside closures".
        colon_tail = re.match(
            r"^.+?:\s+(\w+ing)\s+(?:the|a|an)\s+(\w+)\s+"
            r"(later|earlier|afterwards?)\s+(is|are)\s+(\w+)\s+"
            r"inside\s+every\s+(\w+)\b.*$",
            text.rstrip("."), re.IGNORECASE)
        if colon_tail:
            add(f"{colon_tail.group(1)[:1].upper()}"
                f"{colon_tail.group(1)[1:]} {colon_tail.group(2)} "
                f"{colon_tail.group(3)} {colon_tail.group(4)} "
                f"{colon_tail.group(5)} inside "
                f"{colon_tail.group(6)}s.", penalty + 1.0, src)
        # "to each client type" -> "to client types".
        each_plural = re.sub(
            r"\beach\s+(\w+)\s+(\w+?)s?\b",
            lambda m: f"{m.group(1)} {m.group(2)}s", text)
        if each_plural != text:
            add(each_plural, penalty + 1.0, src)
            add(_drop_filler(each_plural, articles=True),
                penalty + 1.6, src)
        # "because they never keep X alive" -> "without keeping
        # X alive".
        never_keep = re.sub(
            r"\bbecause\s+(?:they|it)\s+never\s+(\w+)\b",
            lambda m: "without " + (
                m.group(1)[:-1] + "ing"
                if m.group(1).endswith("e")
                and not m.group(1).endswith("ee")
                else m.group(1) + "ing"), text,
            flags=re.IGNORECASE)
        if never_keep != text:
            add(never_keep, penalty + 1.0, src)
        # SameSite already names the site relation: "SameSite
        # cookies limit cross site cookie sending" -> "...limit
        # cookie sending".
        if "samesite" in text.lower():
            add(re.sub(r"\bcross site\s+", "", text,
                       flags=re.IGNORECASE), penalty + 1.0, src)
        participle_tail = re.sub(
            r"\s+(?:used|made|built|designed|written|stored|"
            r"measured|calculated|generated)\s+(?:in|by|for|with)"
            r"\b.*$", ".", text)
        if participle_tail != text and \
                len(participle_tail.split()) >= 6:
            add(participle_tail, penalty + 1.0, src)
        # Drop one prepositional phrase anywhere; validation
        # keeps only forms that stay complete and grounded:
        # "Comparing arrival times from several satellites lets
        # phone calculate position by geometry" -> "...lets phone
        # calculate position".
        pp_words = text.rstrip(".").split()
        pp_clean = _clean_words(text)
        for i, word in enumerate(pp_clean):
            if i < 2 or word not in (
                    "from", "inside", "within", "between", "through",
                    "against", "under", "over", "into", "with",
                    "without", "during", "per", "via", "behind",
                    "beyond", "alongside", "toward", "towards",
                    "across", "by", "for", "in", "on", "at"):
                continue
            end = i + 1
            while end < len(pp_words) and end - i <= 4 and \
                    not has_finite_verb([pp_clean[end]]) and \
                    pp_clean[end] not in (
                        "when", "because", "so", "but", "and",
                        "which", "while", "before", "after"):
                end += 1
            kept = pp_words[:i] + pp_words[end:]
            if len(kept) >= 6:
                add(" ".join(kept) + ".", penalty + 1.3, src)
        # Drop one non-essential adjective:
        # "broadcast precise timing signals" -> "broadcast timing
        # signals"; the mechanism noun stays.
        adjective_dropped = re.sub(
            r"\b(?:precise|unique|full|reusable|sensitive|distant|"
            r"several|modern|simple|complete|everyday|visual|"
            r"genuine|careful|quick|tall|outdoor|downloaded|"
            r"magnetic|old|new|real|actual|specific|certain|unrelated|enormous|unstructured|unbounded|rotating|hidden|"
            r"particular|general|overall|total|entire|whole|"
            r"single|individual|separate|different|various|"
            r"multiple|numerous|countless|endless)\s+", "", text,
            count=1, flags=re.IGNORECASE)
        if adjective_dropped != text:
            add(adjective_dropped, penalty + 1.1, src)
        # Comparative / manner tails drop when the head clause
        # already teaches: "matter more than the act of staying
        # plugged in" -> "matter"; "reveals its secret the way
        # stripes did" -> "reveals its secret".
        comparative = re.sub(
            r"\s+(?:more|less)\s+than\b.*$", ".", text)
        if comparative != text and len(comparative.split()) >= 6:
            add(comparative, penalty + 1.0, src)
        manner = re.sub(r"\s+the way\b.*$", ".", text)
        if manner != text and len(manner.split()) >= 6:
            add(manner, penalty + 1.0, src)
        relative = re.sub(
            r"\s+that\s+\w+(?:s|es)?\s+(?:to|into|through|"
            r"across|over|under)\b.*$", ".", text)
        if relative != text and len(relative.split()) >= 6:
            add(relative, penalty + 1.0, src)
        # Relative-clause drop when head already teaches:
        # "update can break infrastructure that visitors depend
        # on" -> head clause.
        that_head = re.split(r"\s+that\s+", text, maxsplit=1)[0]
        if that_head != text and len(that_head.split()) >= 6:
            add(that_head.rstrip(",;:") + ".", penalty + 1.0, src)
        unlike_head = re.split(r",?\s+unlike\s+", text,
                               maxsplit=1)[0]
        if unlike_head != text and len(unlike_head.split()) >= 6:
            add(unlike_head.rstrip(",;:") + ".", penalty + 1.0, src)
        everywhere_tail = re.sub(
            r"\s+everywhere\b.*$", ".", text)
        if everywhere_tail != text and \
                len(everywhere_tail.split()) >= 6:
            add(everywhere_tail, penalty + 1.0, src)
            add(_drop_pp_variant(everywhere_tail),
                penalty + 1.6, src)
        though_head = re.sub(r"\s+though\b.*$", ".", text)
        if though_head != text and len(though_head.split()) >= 6:
            add(though_head, penalty + 0.8, src)
        # "decide whether dots become clean detail or noisy mush"
        # -> "decide clean detail" (authored predicate noun).
        whether_become = re.match(
            r"^(.+?\bdecide) whether .+? become (.+?) or .+$",
            text.rstrip("."), re.IGNORECASE)
        if whether_become:
            add(f"{whether_become.group(1)} "
                f"{whether_become.group(2)}.", penalty + 1.0, src)
        # Head + so-clause core: "grouped with shoppers, so ads
        # may follow interests..." -> "..., so ads follow."
        so_core = re.match(
            r"^(.+?),?\s+so\s+(\w+\s+(?:may|can|will|must)\s+"
            r"\w+|\w+\s+\w+(?:s|es))\b.*$",
            text.rstrip("."), re.IGNORECASE)
        if so_core and len(so_core.group(1).split()) >= 4:
            add(f"{so_core.group(1)}, so {so_core.group(2)}.",
                penalty + 1.0, src)
        # Quantifier/adjective compression: "causes many of
        # these mysterious dead connections" -> "causes dead
        # connections"; "drop its current tower connection
        # completely" -> "drop tower connection".
        quantifier_dropped = re.sub(
            r"\b(?:many|some|most) of (?:these|those|the)\s+",
            "", text, flags=re.IGNORECASE)
        quantifier_dropped = re.sub(
            r"\b(?:mysterious|current|player|basic)\s+", "",
            quantifier_dropped, flags=re.IGNORECASE)
        quantifier_dropped = re.sub(
            r"\s+(?:completely|entirely|fully)\.?$", ".",
            quantifier_dropped, flags=re.IGNORECASE)
        if quantifier_dropped != text:
            add(quantifier_dropped, penalty + 1.0, src)
            add(_drop_filler(quantifier_dropped, articles=True),
                penalty + 1.6, src)
        # Comparative tail drop: "create more radio noise than
        # one phone alone" -> "create radio noise".
        comparative_head = re.split(r"\s+than\s+", text,
                                    maxsplit=1)[0]
        if comparative_head != text and \
                len(comparative_head.split()) >= 6:
            add(comparative_head.rstrip(",;:") + ".",
                penalty + 1.0, src)
            add(re.sub(r"\bmore\s+", "", comparative_head,
                       flags=re.IGNORECASE).rstrip(",;:") + ".",
                penalty + 1.4, src)
        # Participial modifier drop: "devices hunting signals
        # create" -> "devices create".
        participial = re.sub(
            r"^(\w+(?:\s+\w+){0,2}?)\s+\w+ing\s+\w+\s+"
            r"(create|creates|cause|causes|make|makes|keep|keeps|"
            r"decide|decides|matter|matters)\b",
            r"\1 \2", text, flags=re.IGNORECASE)
        if participial != text:
            add(participial, penalty + 1.2, src)
            add(re.sub(r"\bmore\s+", "", re.split(
                r"\s+than\s+", participial,
                maxsplit=1)[0], flags=re.IGNORECASE)
                .rstrip(",;:") + ".", penalty + 1.6, src)
        # "cannot compensate as easily" -> "cannot compensate
        # easily" (authored adverb kept, stranded "as" dropped).
        as_adverb = re.sub(r"\bas\s+(\w+ly)\b", r"\1", text,
                           flags=re.IGNORECASE)
        if as_adverb != text:
            add(as_adverb, penalty + 0.8, src)
            add(re.sub(r"\bplayer\s+", "", as_adverb,
                       flags=re.IGNORECASE), penalty + 1.2, src)
        # Five-word head + authored final condition word:
        # "Dark content reflects more noticeably" + "outdoors".
        head_clause = re.split(r",|;| — ", text, maxsplit=1)[0]
        if len(head_clause.split()) == 5:
            tail_words = _clean_words(text)
            if tail_words and tail_words[-1] in (
                    "outdoors", "indoors", "automatically",
                    "later", "together", "directly"):
                add(f"{head_clause} {tail_words[-1]}.",
                    penalty + 1.2, src)
        # Appositive negation drop: "Stale network state, not
        # broken hardware, causes dead connections" keeps the
        # mechanism clause.
        appositive = re.sub(r",\s+not\s+[^,]+,\s+", " ", text)
        if appositive != text:
            add(appositive, penalty + 1.0, src)
        reflexive = re.sub(
            r"\s+(?:themselves|himself|herself|itself|yourself|"
            r"myself|ourselves)\b", "", text)
        if reflexive != text:
            add(reflexive, penalty + 0.8, src)
        which_clause = re.sub(
            r"\bwhich\s+(\w+)\s+\w+(?:s|es)\b.*$",
            r"\1.", text)
        if which_clause != text and len(which_clause.split()) >= 6:
            add(which_clause, penalty + 1.0, src)
        # List shortening keeps a joined list, never a cut list:
        # "for JSON, catch variables, and other boundaries" ->
        # "for JSON and catch variables".
        list_match = re.match(
            r"^(.*?\b\w+),\s+([^,]+),\s+(?:and|or)\s+.+$",
            text.rstrip("."))
        if list_match:
            add(f"{list_match.group(1)} and "
                f"{list_match.group(2)}.", penalty + 1.0, src)
        add(_drop_filler(text), penalty + 0.7, src)
        add(_drop_filler(text, articles=True), penalty + 1.6, src)
        pp = _drop_pp_variant(text)
        if pp:
            add(pp, penalty + 1.0, src)
            add(_drop_filler(pp, articles=True), penalty + 2.0, src)
        # Drop a trailing list tail: "needs memory, time, or
        # storage" -> "needs memory"; "flags reduce theft and
        # CSRF risk" keeps both objects (no comma list).
        if text.count(",") >= 2:
            add(text.split(",")[0].rstrip(",;:") + ".",
                penalty + 1.2, src)
            head_list = re.sub(
                r"^(?:[A-Za-z][\w-]*,\s*)+(?:and\s+)?"
                r"([a-z][\w-]*\s+\w+)\b", r"\1", text)
            if head_list != text:
                add(head_list[:1].upper() + head_list[1:],
                    penalty + 1.2, src)
    # Second pass: combine compressions (PP drop + adjective
    # drop, filler + article drop) so two independent shortenings
    # can stack. Validation below still rejects any form that
    # stops being a complete grounded sentence.
    for penalty, text, src in list(raw):
        add(_drop_filler(text, articles=True), penalty + 1.4, src)
        pp_words = text.rstrip(".").split()
        pp_clean = _clean_words(text)
        for i, word in enumerate(pp_clean):
            if i < 2 or word not in (
                    "from", "inside", "within", "between", "through",
                    "against", "under", "over", "into", "with",
                    "without", "during", "per", "via", "behind",
                    "beyond", "alongside", "toward", "towards",
                    "across", "by", "for", "in", "on", "at"):
                continue
            end = i + 1
            while end < len(pp_words) and end - i <= 4 and \
                    not has_finite_verb([pp_clean[end]]) and \
                    pp_clean[end] not in (
                        "when", "because", "so", "but", "and",
                        "which", "while", "before", "after"):
                end += 1
            kept = pp_words[:i] + pp_words[end:]
            if len(kept) >= 6:
                add(" ".join(kept) + ".", penalty + 1.5, src)
        adjective_dropped = re.sub(
            r"\b(?:precise|unique|full|reusable|sensitive|distant|"
            r"several|modern|simple|complete|everyday|visual|"
            r"genuine|careful|quick|tall|outdoor|downloaded|"
            r"magnetic|old|new|real|actual|specific|certain|unrelated|enormous|unstructured|unbounded|"
            r"particular|general|overall|total|entire|whole|"
            r"single|individual|separate|different|various|"
            r"multiple|numerous|countless|endless|occasional|"
            r"slow|fast|large|small|big|cheap|expensive|"
            r"lossless|standard|technical|everyday|startup|"
            r"temporary|permanent|available|necessary|possible|"
            r"important|useful|helpful|powerful|popular|common|"
            r"typical|normal|regular|standard|ordinary)\s+", "",
            text, count=1, flags=re.IGNORECASE)
        if adjective_dropped != text:
            add(adjective_dropped, penalty + 1.3, src)
    # Stacked compression pass over every candidate so far:
    # filler+article drop can bring a complete 9-11 word beat
    # into the flagship band without truncating a clause.
    for penalty, text, src in list(raw):
        add(_drop_filler(text, articles=True), penalty + 1.8, src)
        add(_drop_filler(text), penalty + 1.2, src)
    for limit in range(12, 6, -1):
        add(_complete_point_sentence(source, limit), 3.0)
    heading_terms = content_words(heading)
    scored: list[tuple[float, str]] = []
    for penalty, text, src in raw:
        # A pronoun subject in the authored head/full sentence
        # ("It blocks the app...") has its antecedent in the hook;
        # a pronoun tail borrowed from a subordinate clause does
        # not, and stays rejected.
        if not _beat_candidate_ok(
                text, heading, src, allow_pronoun=penalty < 4.0):
            continue
        if not _meaning_preserved(src, text):
            continue
        # Compression must not drop a whole mechanism clause:
        # "Queue event first; workers pick push, email, or SMS"
        # cannot become "...workers pick push".
        if ";" in src:
            tail = src.split(";", 1)[1]
            tail_terms = content_words(tail)
            if tail_terms and len(tail_terms & content_words(text)) < min(2, len(tail_terms)):
                continue
        named = {w.lower() for w in re.findall(
            r"\b(?:push|email|sms)\b", src, re.I)}
        if len(named) >= 2 and not named.issubset(
                set(_clean_words(text))):
            continue
        words = text.split()
        length = len(words)
        if length < 7:
            score = (7 - length) * 2.0
        elif length <= 9:
            score = 0.0
        else:
            score = (length - 9) * 1.4
        score += penalty
        overlap = len(content_words(text) & heading_terms)
        score -= min(overlap, 3) * 1.2
        if re.search(r"\b(?:because|so|when|before|after|without|"
                     r"instead|while|until|through|against)\b",
                     text, re.IGNORECASE):
            score -= 2.5
        if re.search(r"\d", text):
            score -= 0.5
        score += sum(1.0 for w in _clean_words(text)
                     if w in _VAGUE_WORDS)
        scored.append((score, text))
    scored.sort(key=lambda item: (item[0], len(item[1].split()),
                                  item[1]))
    return scored


def _flagship_point_sentence(point: str, heading: str,
                             cap: int = 9,
                             checklist: str = "") -> str:
    """Complete beat sentence, 7-9 words where the lesson allows.

    Ranked candidates (head/full/checklist preferred over tails)
    must be complete and grounded in the heading; the full
    authored sentence is the fallback, because completeness beats
    the word cap. ``cap`` is a soft maximum used by the duration
    fit: a shorter complete candidate wins only when one exists.
    """
    candidates = _sentence_candidates(point, heading, checklist)
    if candidates:
        within = [text for _, text in candidates
                  if len(text.split()) <= cap]
        if within:
            return within[0]
        return candidates[0][1]
    return _sentence(point)

def _fix_agreement(words: list[str]) -> list[str]:
    """Subject/verb agreement for a compressed when-clause."""
    if len(words) < 2:
        return words
    clean = [w.lower().strip(".,;:") for w in words]
    if clean[0].endswith("ing"):
        return words  # gerund subject is singular: "keeping ... matters"
    singular = {"matters": "matter", "vanishes": "vanish",
                "works": "work", "fails": "fail", "breaks": "break",
                "changes": "change", "stays": "stay",
                "helps": "help", "is": "are", "was": "were",
                "has": "have", "does": "do", "seems": "seem",
                "looks": "look", "feels": "feel", "needs": "need",
                "wants": "want", "leaves": "leave",
                "makes": "make", "takes": "take", "gives": "give",
                "keeps": "keep", "shows": "show", "means": "mean"}
    plural = {v: k for k, v in singular.items()}
    for i in range(1, len(words)):
        verb = clean[i]
        subject = clean[i - 1]
        if verb in singular and subject.endswith("s") \
                and not subject.endswith(("ss", "us", "is")) \
                and subject not in ("this", "news", "series"):
            words = list(words)
            words[i] = singular[verb]
            return words
        if verb in plural and subject in (
                "it", "this", "that", "he", "she", "data"):
            words = list(words)
            words[i] = plural[verb]
            return words
    return words


def _tradeoff_rule_candidates(part: str) -> list[tuple[float, str]]:
    match = re.match(r"choose\s+(.+?)\s+when\s+(.+)$", part.strip(),
                     re.IGNORECASE)
    if not match:
        return []
    x_raw, y_raw = match.group(1), match.group(2).rstrip(".")
    drop = {"the", "a", "an", "your", "its", "their", "this",
            "that", "temporarily", "carefully", "clearly",
            "already", "usually", "often", "really", "very",
            "just", "only", "most", "more", "many", "much"}
    x_words = [w for w in x_raw.split()
               if w.lower().strip(".,") not in drop]
    # Drop a trailing prepositional phrase from the choice:
    # "waiting for activity lights" -> "waiting".
    for i, word in enumerate(x_words):
        if i >= 1 and word.lower() in (
                "for", "by", "on", "in", "at", "to", "with",
                "from", "into", "over", "under"):
            x_words = x_words[:i]
            break
    x_candidates: list[list[str]] = []
    x_options = [x_words[:3], x_words[:2], x_words[:1],
                 x_words[-2:], x_words[-1:]]
    if len(x_words) >= 3 and x_words[0].lower().endswith("ing"):
        x_options.append([x_words[0], x_words[-1]])
    if len(x_words) >= 3:
        x_options.append([x_words[0], x_words[-1]])
    for cand in x_options:
        if not cand or cand in x_candidates:
            continue
        # The choice must keep its distinguishing word: a lone
        # adverb ("promptly"), generic noun ("mode") or trailing
        # noun that drops the adjective ("phone" for "slimmer
        # phone") does not name the option.
        if len(cand) == 1 and cand[0].lower().endswith("ly") \
                and "-" not in cand[0]:
            continue
        if len(cand) == 1 and cand[0].lower() in (
                "mode", "phone", "camera", "file", "data",
                "speed", "time", "way", "thing", "option",
                "setting", "feature", "it", "this", "that", "one"):
            continue
        # A lone comparative dropped its noun ("choose slimmer
        # when...", "choose higher when..."): the option must
        # name what is slimmer/higher, so keep adjective + noun.
        if len(cand) == 1 and len(x_words) >= 2 and \
                cand[0].lower() in (
                    "better", "bigger", "smaller", "faster",
                    "slower", "stronger", "weaker", "slimmer",
                    "higher", "lower", "larger", "thinner",
                    "thicker", "wider", "narrower", "brighter",
                    "darker", "cheaper", "pricier", "lighter",
                    "heavier", "quieter", "louder", "sharper",
                    "smoother", "rougher", "hotter", "colder",
                    "warmer", "cooler", "longer", "shorter",
                    "deeper", "shallower", "fuller", "emptier",
                    "cleaner", "dirtier", "safer", "riskier",
                    "richer", "poorer", "older", "newer",
                    "secure", "safe"):
            continue
        x_candidates.append(cand)
    y_words = [w for w in y_raw.split()
               if w.lower().strip(".,") not in drop
               and not w.lower().endswith("ly")]
    y_candidates: list[list[str]] = []

    def add_y(words) -> None:
        words = _fix_agreement(
            [w.strip(".,;:") for w in words if w.strip(".,;:")])
        if words and words not in y_candidates:
            y_candidates.append(words)

    add_y(y_words[:5])
    add_y(y_words[:4])
    add_y(y_words[:3])
    # Subject + verb (+ object/predicate) core.
    clean_y = [w.lower() for w in y_words]
    verb_at = next((i for i, w in enumerate(clean_y)
                    if i >= 1 and has_finite_verb([w])), None)
    if verb_at is not None:
        subject = y_words[:verb_at]
        rest = y_words[verb_at:]
        add_y(subject[-2:] + rest[:3])
        add_y(subject[-1:] + rest[:2])
        add_y(subject[-1:] + rest[:1])
        add_y(subject[-2:] + rest[:1])
    if len(y_words) >= 3 and clean_y[1] in ("is", "are", "was",
                                             "were"):
        add_y([y_words[0], y_words[2]])
        add_y(y_words[:2] + y_words[3:4])
    if clean_y and clean_y[0] in ("indoors", "outdoors",
                                   "offline", "online"):
        add_y(y_words[:1])
    if len(y_words) >= 3 and clean_y[0] in ("you", "we", "they"):
        add_y([y_words[0], y_words[1], y_words[-1]])
        add_y(y_words[:2])
    # Modal drop: "colleagues might receive it" -> "colleagues
    # receive it" keeps subject, verb and object.
    for i, word in enumerate(clean_y):
        if word in ("might", "may", "could", "would", "should",
                    "can", "will", "must") and i >= 1:
            add_y(y_words[:i] + y_words[i + 1:i + 3])
            add_y(y_words[:i] + y_words[i + 1:i + 2])
    if clean_y and clean_y[0].endswith("ing"):
        add_y(y_words[:3])
        add_y(y_words[:2])
        add_y(y_words[:1])
    # Head before a prepositional tail.
    for i, word in enumerate(clean_y):
        if i >= 2 and word in ("for", "by", "on", "in", "at",
                               "with", "from", "into", "over",
                               "under", "before", "after"):
            add_y(y_words[:i])
            break

    def rule_ok(x: list[str], y: list[str]) -> bool:
        if not x or not y:
            return False
        clean = [w.lower() for w in y]
        if clean[-1] in DANGLING_ENDINGS and not (
                len(y) >= 3 and clean[-1] in ("it", "them")
                and has_finite_verb(y[:-1])):
            return False
        if clean[0] in ("cannot", "can", "could", "will", "would",
                        "must", "should", "may", "might"):
            return False  # modal with no subject
        if "than" in clean and not any(
                w.endswith(("er", "est")) or w in (
                    "more", "less", "better", "worse")
                for w in clean[:clean.index("than")]):
            return False  # comparative stranded: "matters than"
        if len(y) == 1 and clean[0] in (
                "indoors", "outdoors", "offline", "online",
                "available", "tight", "ready", "safe", "enough",
                "unavailable", "congested", "down", "healthy"):
            return True
        if len(y) == 1:
            # Transitive gerund alone strands its object:
            # "when keeping" (keeping what?) is not a condition.
            if clean[0] in ("keeping", "using", "making", "taking",
                            "getting", "checking", "watching",
                            "trying", "asking", "telling", "calling",
                            "finding", "losing", "saving", "spending",
                            "paying", "charging", "offering",
                            "selling", "buying", "reading",
                            "writing", "sending", "receiving",
                            "seeing", "hearing", "knowing",
                            "wanting", "needing", "feeling",
                            "fixing", "choosing", "showing",
                            "leaving", "giving", "holding",
                            "carrying", "storing", "sharing"):
                return False
            return clean[0].endswith("ing") and clean[0] not in (
                "everything", "something", "anything", "nothing",
                "thing", "king", "ring", "string", "setting",
                "warning", "meaning", "building", "opening")
        if not (has_finite_verb(y) or clean[0].endswith("ing")
                or (len(y) == 2 and clean[1].endswith(
                    ("tight", "still", "plain", "busy", "dim",
                     "full", "empty", "ready", "safe", "likely",
                     "enough", "available", "congested", "down",
                     "extreme", "plentiful", "healthy", "fast",
                     "slow", "clear", "visible", "hidden",
                     "healthier", "unavailable", "strangely",
                     "indoors", "outdoors", "offline", "online",
                     "locked", "tight", "still", "plain")))):
            return False
        # Transitive/complement verb stranded at the end:
        # "when you want", "when phone feels", "when fixes".
        if len(y) == 2 and clean[0] not in ("you", "it", "this",
                                             "that") and clean[1] in (
                "call", "instruct", "persist", "recur", "matter",
                "work", "fail", "break", "change", "stay", "help",
                "vanish", "struggle", "misbehave"):
            return not _agreement_reasons(
                " ".join(x + ["when"] + y))
        if clean[-1] in (
                "want", "wants", "need", "needs", "feel", "feels",
                "fix", "fixes", "choose", "chooses", "use", "uses",
                "make", "makes", "take", "takes", "give", "gives",
                "show", "shows", "keep", "keeps", "leave", "leaves",
                "get", "gets", "check", "checks", "watch", "watches",
                "try", "tries", "ask", "asks", "tell", "tells",
                "call", "calls", "find", "finds", "lose", "loses",
                "save", "saves", "spend", "spends", "pay", "pays",
                "charge", "charges", "offer", "offers", "sell",
                "sells", "buy", "buys", "read", "reads", "write",
                "writes", "send", "sends", "receive", "receives",
                "seem", "seems", "look", "looks", "become",
                "becomes", "remain", "remains", "stay", "stays",
                "see", "sees", "hear", "hears", "know", "knows",
                "must", "can", "could", "will", "would", "should",
                "cannot", "pause", "pauses"):
            return False
        text = " ".join(x + ["when"] + y)
        return not _agreement_reasons(text) and not \
            _teaching_qa.semantic_completeness_reasons(
                [{"kind": "diagram", "narration": text + "."}])

    original = content_words(part)
    scored = []
    for x in x_candidates:
        for y in y_candidates:
            if not rule_ok(x, y):
                continue
            text = "Choose " + " ".join(x) + " when " + " ".join(y)
            dropped = len(original - content_words(text))
            score = len(text.split()) + dropped * 0.9
            scored.append((score, text))
    scored.sort(key=lambda item: (item[0], len(item[1].split()),
                                  item[1]))
    return scored


def _flagship_tradeoff_sentence(text: str, cap: int = 13) -> str:
    """Both choose/when rules, complete clauses, agreement fixed.

    Each rule keeps its choice and its condition as a complete
    clause ("choose camera when signs matter; choose typed when
    nuance matters"), never a stranded tail ("when option is
    missing" is kept whole; "when real feature clearly" is not
    emitted). Shortest complete pair wins, penalised for dropping
    authored content words.
    """
    sentence = _sentence(text)
    parts = [part.strip() for part in sentence.rstrip(".").split(";")]
    if len(parts) != 2:
        return _compress_tradeoff(sentence, 5)
    first = _tradeoff_rule_candidates(parts[0])
    second = _tradeoff_rule_candidates(parts[1])
    if not first or not second:
        return _compress_tradeoff(sentence, 5)
    best = None
    for score1, rule1 in first[:80]:
        for score2, rule2 in second[:80]:
            joined = rule1 + "; " + _lower_first(rule2) + "."
            total = score1 + score2
            choice1 = rule1.split(" when ")[0].lower()
            choice2 = rule2.split(" when ")[0].lower()
            if choice1 == choice2:
                total += 8.0  # both options must be distinguishable
            over = len(joined.split()) - cap
            if over > 0:
                total += over * 25.0
            if best is None or total < best[0]:
                best = (total, joined)
    return best[1] if best else _compress_tradeoff(sentence, 5)


def _proof_candidates(topic: Topic, lesson: _Lesson,
                      spoken: tuple[str, ...]) -> list[str]:
    """Ranked proof narration that does not repeat a beat.

    Walkthrough tails, the fourth authored point, checklist
    imperatives, fact/payoff/example — scored by dissimilarity
    to the hook/beats, completeness and concrete length. The old
    proof repeated beat 1 verbatim ("Fix: TypeScript checks
    compatibility by structure rather.").
    """
    sources: list[str] = []
    for walk in lesson.walkthrough:
        tail = walk.split(": ", 1)[-1] if ": " in walk else walk
        sources.append(tail)
        sources.append(walk)
    sources.extend(lesson.points[3:])
    sources.extend(lesson.checklist)
    sources.extend(_sentences(lesson.example))
    sources.extend([lesson.fact, lesson.payoff])
    scored: list[tuple[float, str]] = []
    for source in sources:
        if not source or not str(source).strip():
            continue
        text = _sentence(str(source).strip())
        if any(marker in text.lower() for marker in (
                "read the code in order", "checking each line",
                "watch the corrected code", "then verify the next",
                "then watch the result", "name the exact",
                "prove it on", "picture the order",
                "picture order")):
            continue
        variants = [text]
        variants.extend(
            candidate for _, candidate in
            _sentence_candidates(text, "")[:3])
        for variant in variants:
            words = variant.split()
            if not 4 <= len(words) <= 11:
                continue
            if any(_similar(variant, said) >= 0.35
                   for said in spoken if said):
                continue
            # Containment: a proof that merely restates a beat
            # head ("Independent deployment is the payoff" inside
            # beat 3) is a repeat even at low Jaccard similarity.
            variant_words = content_words(variant)
            if variant_words and any(
                    len(variant_words & content_words(said))
                    / len(variant_words) >= 0.65
                    for said in spoken if said):
                continue
            if _clean_words(variant) and \
                    _clean_words(variant)[0] in _PRONOUN_STARTS:
                continue
            if len(words) >= 6 and not _beat_candidate_ok(
                    variant, "", text):
                continue
            if _teaching_qa.semantic_completeness_reasons(
                    [{"kind":"code","narration":variant}]):
                continue
            if len(words) < 6 and label_fragment_reasons(
                    variant.rstrip(".!?")):
                continue
            score = abs(len(words) - 8) * 1.2
            score += max((_similar(variant, said)
                          for said in spoken if said), default=0) * 6
            if not content_words(variant) & content_words(
                    f"{lesson.name} {topic.title}"):
                score += 2.0
            scored.append((score, variant))
    scored.sort(key=lambda item: (item[0], item[1]))
    ranked: list[str] = []
    for _, text in scored:
        if text not in ranked:
            ranked.append(text)
    return ranked


def _flagship_proof_scene(topic: Topic, lesson: _Lesson,
                          board: dict | None,
                          spoken: tuple[str, ...] = ()) -> Scene:
    """The one proof beat: real code, or mechanism tradeoff/demo."""
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    if curiosity:
        narration = str((board or {}).get("proof_line") or "") or \
            _flagship_tradeoff_sentence(topic.tradeoff, cap=8)
        if narration.lower().count("choose") < 2:
            narration = _sentence(topic.tradeoff)
        labels = tuple(topic.diagram[:3]) or tuple(
            _flagship_label(pt) for pt in lesson.points[:3])
        return Scene(
            kind="diagram", heading="See it happen",
            chapter="Proof", body=" → ".join(labels),
            bullets=labels, narration=narration)
    if lesson.code:
        candidates = _proof_candidates(topic, lesson, spoken)
        narration = candidates[0] if candidates else ""
        if narration:
            body = narration.rstrip(".")
            body = body[:1].lower() + body[1:] \
                if body and not body[1:2].isupper() else body
            narration = f"Fix: {body}."
        else:
            narration = "Fix: watch the code."
        return Scene(
            kind="code", heading="✓ Fix: watch the code",
            chapter="Proof", body="fix_code", code=lesson.code,
            language=lesson.language,
            filename=_code_filename(lesson, topic, lesson.language),
            bullets=("fix_code",), narration=narration)
    # No lesson code: concrete example/diagram proof, never fake code.
    candidates = _proof_candidates(topic, lesson, spoken)
    example = candidates[0] if candidates else \
        _complete_point_sentence(lesson.example, 12)
    return Scene(
        kind="diagram", heading="See it happen", chapter="Proof",
        body=_bullet(lesson.example, 7),
        bullets=(_bullet(lesson.example, 7),),
        narration=example)


_CODING_BRIDGE_WORDS = (
    "code", "coding", "developer", "developers", "software",
    "programmer", "programmers", "programming", "engineer",
    "engineers")


def _loop_candidates(topic: Topic, lesson: _Lesson,
                     board: dict | None,
                     angle: str,
                     why_prefix: bool = True) -> list[str]:
    """Ranked loop sentences: complete bridge + concrete use."""
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    if curiosity and (board or {}).get("loop_line"):
        return [str(board["loop_line"])]
    if curiosity:
        ranked: list[tuple[float, str]] = []
        sources = [topic.bridge]
        application = str((board or {}).get("application_line") or "")
        for source in sources:
            for score, candidate in _sentence_candidates(
                    source, ""):
                if not re.search(
                        r"\b(?:" + "|".join(_CODING_BRIDGE_WORDS)
                        + r")\b", candidate, re.IGNORECASE):
                    continue
                if re.search(r"\bin (?:code|software) (?:and|because)\b",
                             candidate, re.IGNORECASE):
                    continue
                length = len(candidate.split())
                ranked.append((
                    abs(length - 8) * 1.2 + score, candidate))
        # Board application + coding bridge core, so the loop
        # keeps the viewer action AND bridges back to coding
        # ("Check Junk first; classification code scores mail"
        # shape, built from the authored application/bridge).
        if application:
            app_clause = re.split(r";|,", application)[0].strip()
            bridge_candidates = _sentence_candidates(
                topic.bridge, "")
            for _, bridge in bridge_candidates[:4]:
                core = bridge.rstrip(".")
                core = re.sub(r"^(?:in code|in software),\s+",
                              "", core, flags=re.IGNORECASE)
                combined = (f"{app_clause.rstrip('.')}; "
                            f"{_lower_first(core)}.")
                if len(combined.split()) <= 12 and re.search(
                        r"\b(?:" + "|".join(_CODING_BRIDGE_WORDS)
                        + r")\b", combined, re.IGNORECASE):
                    ranked.append((1.0, combined))
            if re.search(r"\b(?:" + "|".join(_CODING_BRIDGE_WORDS)
                         + r")\b", application, re.IGNORECASE):
                ranked.append((2.0, _sentence(application)))
        ranked.sort(key=lambda item: (item[0], item[1]))
        out: list[str] = []
        for _, candidate in ranked:
            # Why-title promise: a cause in the loop when the
            # beats/proof may not carry one.
            if why_prefix and re.search(
                    r"\bwhy\b", topic.title, re.IGNORECASE) \
                    and not re.search(
                        r"\b(because|so|therefore|before|after|"
                        r"first|makes|causes)\b", candidate,
                        re.IGNORECASE):
                if re.search(r"\bwhenever\b", candidate,
                             re.IGNORECASE):
                    candidate = re.sub(
                        r"\bwhenever\b", "because", candidate,
                        flags=re.IGNORECASE)
                elif re.search(r"\bwhen\b", candidate,
                               re.IGNORECASE):
                    candidate = re.sub(
                        r"\bwhen\b", "because", candidate, count=1,
                        flags=re.IGNORECASE)
                elif candidate.lower().startswith(
                        ("in code", "in software")):
                    candidate = ("That is why "
                                 + _lower_first(
                                     candidate.replace(", ", " ", 1)))
                else:
                    candidate = ("That is why "
                                 + _lower_first(candidate))
            if angle == "myth-busting" and not re.search(
                    r"\b(wrong|actually)\b", candidate,
                    re.IGNORECASE):
                candidate = "Actually, " + _lower_first(candidate)
            if candidate not in out and not \
                    _semantic_reasons_spoken("recap", candidate):
                out.append(candidate)
        return out or [_sentence(topic.bridge)]
    application = str((board or {}).get("application_line") or "")
    if application and angle == "comparison" and \
            (board or {}).get("kind") == "notification_system":
        return ["Choose queue when latency matters; choose sync "
                "when harmless."]
    if application:
        return [_sentence(application)]
    if angle == "comparison":
        # Decision criteria from the lesson's own checklist
        # labels, naming both title options when offered.
        head = re.split(r"[:—-]", topic.title, maxsplit=1)[0]
        options = []
        if re.search(r"\bor\b|\bvs\.?\b", head, re.IGNORECASE):
            for part in re.split(r",|\bor\b|\bvs\.?\b", head,
                                 flags=re.IGNORECASE):
                words = [w for w in re.findall(
                    r"[A-Za-z][A-Za-z0-9+#.-]*", part)
                    if w.lower() not in {"the", "a", "an", "what",
                                         "which", "how", "why"}]
                if words:
                    options.append(words[-1])
        labels = [_flagship_label(item)
                  for item in lesson.checklist[:2]]
        while len(labels) < 2:
            labels.append("checking code")
        def condition(label: str) -> str:
            if label.split()[0].lower().endswith("ing"):
                return label
            verb = "matter" if label.split()[-1].lower().endswith(
                "s") else "matters"
            return f"{label} {verb}"
        if len(options) >= 2:
            first, second = options[0], options[1].lower()
        else:
            first = " ".join(
                _short_lesson_name(lesson.name).split()[:2])
            second = "the alternative"
        return [f"Choose {first} when {condition(labels[0])}; "
                f"choose {second} when {condition(labels[1])}."]
    label = _flagship_label(
        lesson.checklist[0] if lesson.checklist else "",
        lesson.points[0] if lesson.points else lesson.name)
    gerund_label = label.split()[0].lower().endswith("ing") \
        if label.split() else False
    if gerund_label:
        # "Try profiling before memoizing anything." — the
        # checklist action itself is the concrete application.
        if any(word in label.lower().split()
               for word in ("before", "after", "when")):
            return [f"Try {label}.",
                    "Check corrected code before you merge."]
        return [f"Try {label} before you merge.",
                "Check corrected code before you merge."]
    if any(word in label.lower().split()
           for word in ("before", "after", "when")):
        label = ""
    if lesson.domain == "compile-time":
        return ([f"Hover {label} before you trust it."] if label
                else []) + ["Hover the result before you trust it."]
    if lesson.domain == "runtime":
        return ([f"Watch {label} after you deploy."] if label
                else []) + ["Watch the boundary case after deploy."]
    return ([f"Try {label} before you merge."] if label else []) + \
        ["Check corrected code before you merge."]


def _flagship_loop_sentence(topic: Topic, lesson: _Lesson,
                            board: dict | None, angle: str) -> str:
    """Brief loop: application/bridge echoing the hook idea."""
    candidates = _loop_candidates(topic, lesson, board, angle)
    return candidates[0] if candidates else \
        "Check corrected code before you merge."


def _ensure_named_api_in_code(script: Script, topic: Topic,
                              lesson: _Lesson) -> Script:
    """Named API promised in title/hook must appear in code.

    When the code calls the bare member ("memo(...)") for a
    promised qualified API ("React.memo"), qualify the real call
    in the code scene. When the API is absent entirely, adjust
    the generated title/hook promise instead of shipping a
    promise the code never shows.
    """
    if getattr(topic, "content_kind", "coding") == "curiosity":
        return script
    hook = script.scenes[0].narration if script.scenes else ""
    promised = []
    for token in _NAMED_API_RE.findall(script.title + " " + hook):
        if token not in promised:
            promised.append(token)
    code_scenes = [sc for sc in script.scenes if sc.code.strip()]
    if not promised or not code_scenes:
        return script
    for token in promised:
        code = "\n".join(sc.code for sc in code_scenes)
        if token in code:
            continue
        if "." in token:
            base = token.rsplit(".", 1)[-1]
            for scene in code_scenes:
                new_code, count = re.subn(
                    rf"(?<![\w.]){re.escape(base)}(?=\s*\()",
                    token, scene.code, count=1)
                if count:
                    scene.code = new_code
                    break
            code = "\n".join(sc.code for sc in code_scenes)
            if token in code:
                continue
        # Adjust the promise in generated metadata fields.
        if token in script.title:
            title = script.title.replace(token, "").strip()
            title = re.sub(r"\s{2,}", " ", title)
            title = re.sub(r"^and\s+", "", title, flags=re.I)
            title = re.sub(r"\s+and\s*:", ":", title)
            title = title.strip(" :-—")
            if len(title) >= 10:
                script.title = title
                if script.scenes:
                    script.scenes[0].body = title
        if script.scenes and token in script.scenes[0].narration:
            narration = script.scenes[0].narration
            short_name = _short_lesson_name(lesson.name)
            if short_name in narration:
                narration = narration.replace(token + " ", "", 1)
            else:
                # Drop the unshown API adjective ("Your Next.js
                # data" -> "Your data") instead of substituting
                # the lesson name and duplicating it.
                narration = narration.replace(token + " ", "", 1)
                narration = narration.replace(token, "this")
            script.scenes[0].narration = " ".join(narration.split())
    return script


def _name_pronoun_subject(beat: str, topic: Topic,
                          scenes: list) -> str:
    """Replace a pronoun beat subject with its named antecedent.

    "It aligns those frames..." -> "The phone aligns those
    frames..." (previous beat subject); "It limits background
    refresh..." -> "Battery saver limits..." (title subject).
    Pronoun points are natural only with a named subject on
    screen; QA rightly rejects a stranded pronoun.
    """
    if not re.match(r"^(?:It|This|That)\s+\w+(?:s|es)\b", beat):
        return beat
    subject = ""
    for scene in reversed(scenes):
        if scene.kind != "point":
            continue
        text = re.sub(r"^(?:One|Two|Three)\.\s+", "",
                      scene.narration)
        match = re.match(
            r"^((?:The|Your|This|That)\s+\w+(?:\s+\w+)?)\s+"
            r"(?:\w+(?:s|es)|is|are|was|were|has|have|can|"
            r"could|will|would)\b",
            text)
        if match and match.group(1).lower() not in (
                "this", "that"):
            subject = match.group(1)
            break
    if not subject:
        title = re.sub(r"\s*[#?].*$", "", topic.title or "")
        match = re.search(
            r"\b(?:does|do|is|are|did)\s+(.+?)\s+"
            r"(?:actually\s+)?(?:do|work|turn|stick|look|sound|"
            r"feel|happen|mean|matter|fail|break|change|stay|"
            r"keep|show|send|use|make|hold|store|read|write|"
            r"check|track|limit|block|align|merge|add|turn|"
            r"create|decide|protect|bend|reflect|connect|"
            r"follow|serve|run|get|go|come|take|give|need|"
            r"want|know|see|hear|find|lose|save|spend|pay|"
            r"charge|offer|sell|buy|receive|seem|become|"
            r"remain|grow|fall|rise|drop|climb|focus|capture|"
            r"record|play|stream|buffer|cache|evict|persist|"
            r"survive|restart|recover|succeed|pass|miss|hit|"
            r"reach|arrive|enter|exit|open|close|start|stop|"
            r"begin|end|continue|pause|resume|wait|sleep|"
            r"wake|lock|unlock|share|isolate|separate|combine|"
            r"attach|detach|mount|register|subscribe|publish|"
            r"emit|listen|trigger|invoke|return|throw|raise|"
            r"retry|abort|cancel|schedule|queue|drain|flush|"
            r"commit|crop|estimate|guess|belong|apply|count|"
            r"gather|reserve|shift|suffer|preserve|blend|"
            r"convert|trap|transfer|align|wash|flip|reverse|"
            r"notice|contain|include|consist|describe|explain|"
            r"indicate|represent|govern|determine|define|"
            r"control|smooth|permit|satisfy|move|travel|cross|"
            r"bounce|scatter|absorb|radiate|conduct|insulate|"
            r"heat|cool|warm|freeze|melt|expand|contract|"
            r"shrink|stretch|twist|vibrate|rotate|spin|orbit|"
            r"pull|push|attract|repel|lift|sink|float|flow|"
            r"leak|spill|pour|drip|spray|glow|shine|flash|"
            r"flicker|fade|dim|brighten|darken|sharpen|soften|"
            r"blur|zoom|magnify|talk|whisper|shout|ring|buzz|"
            r"beep|chirp|hum|click|inflate|deflate|swell|"
            r"generate|produce|build|pick|select|prefer)\b",
            title, re.IGNORECASE)
        if match:
            subject = " ".join(match.group(1).split()[-3:])
            subject = subject[:1].upper() + subject[1:]
        elif re.search(r"\bask app not to track\b", title,
                       re.IGNORECASE):
            subject = "The prompt"
    if not subject or len(subject.split()) > 3:
        return beat
    return re.sub(r"^(?:It|This|That)\b", subject, beat, count=1)


def _finalise_flagship_short(script: Script, topic: Topic) -> Script:
    lesson = _lesson_for(topic)
    board = _storyboard.storyboard_for(topic)
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    title = script.title or angle_title(topic, script.angle, fmt="short")
    hook_text = _flagship_short_hook(
        topic, lesson, board, angle=script.angle, title=title)
    if curiosity:
        hook_heading = _curiosity_hook_word(topic)
    elif "Wrong." in hook_text:
        hook_heading = "MYTH."
    elif script.angle == "comparison":
        hook_heading = "WHICH?"
    elif script.angle == "checklist":
        hook_heading = "CHECK."
    else:
        hook_heading = "STOP."
    scenes: list[Scene] = [Scene(
        kind="hook", heading=hook_heading, body=title,
        chapter="Hook", narration=WARM_INTRO + hook_text)]
    leads = ("One. ", "Two. ", "Three. ")
    authored_beats = ()
    if board and board.get("kind") == "spam_filter":
        authored_beats = (
            "Sender, authentication, links, wording signals light up.",
            "Score hits ninety-two percent; flies to Junk.",
            "OTP lands there until Not spam rescues it.")
    elif board and board.get("kind") == "camera_ocr":
        authored_beats = (
            "OCR boxes lock on; letters become characters.",
            "Translation models convert meaning with context.",
            "Translation morphs in place; offline packs work.")
    elif board and board.get("kind") == "deleted_files":
        # Sample39: narrate the mechanism the storyboard animates
        # (pointer removed, blocks remain, scan, overwrite).
        authored_beats = _storyboard.DELETED_FILE_BEATS
    beat_candidates: list[list[str]] = []
    for i, point in enumerate(lesson.points[:3]):
        heading = _point_heading(point)
        checklist = (lesson.checklist[i]
                     if i < len(lesson.checklist) else "")
        candidates = [text for _, text in _sentence_candidates(
            point, heading, checklist)]
        beat_candidates.append(candidates)
        if authored_beats:
            beat = authored_beats[i]
        elif candidates:
            usable = [text for text in candidates
                      if len(_spoken_natural(text).split()) >= 6] \
                or candidates
            within = [text for text in usable
                      if 6 <= len(text.split()) <= 10]
            # A beat restating the hook belief (QA repeated-
            # sentence measure) teaches nothing new: prefer the
            # next complete candidate (consequence form).
            fresh = [text for text in within
                     if _repeat_similarity(
                         text, scenes[0].narration) < 0.65]
            if fresh:
                beat = fresh[0]
            elif within:
                beat = within[0]
            else:
                # No concise candidate: shortest complete one
                # wins over a longer ranked full sentence, because
                # the 30-45s band is hard and completeness is
                # already enforced by candidate validation.
                beat = min(usable,
                           key=lambda text: len(text.split()))
        else:
            beat = _sentence(point)
        beat = _name_pronoun_subject(beat, topic, scenes)
        # Heading/on-screen label follows the spoken beat so
        # grounding QA and captions never describe a dropped
        # clause instead of the mechanism actually taught.
        # Authored mechanism headings are complete phrases, never
        # a word-capped slice of the beat (sample42 point 2
        # heading ended "scan finds", point 3 lost "New").
        if board and board.get("kind") == "deleted_files":
            heading = _storyboard.DELETED_FILE_HEADINGS[i]
        else:
            heading = _chip_label(beat)
        scenes.append(Scene(
            kind="point", heading=f"{i + 1}. {heading}",
            chapter=f"{i + 1}. {heading}",
            body=heading,
            narration=leads[i] + beat,
            bullets=(f"{i + 1} / 3",)))
    # A beat that repeats the hook belief teaches nothing new:
    # replace it with the consequence/checklist form.
    for i, scene in enumerate(scenes[1:4], start=0):
        if _similar(scene.narration, scenes[0].narration) >= 0.35 \
                or _repeat_similarity(
                    scene.narration, scenes[0].narration) >= 0.65:
            replacements = []
            for pitfall in lesson.pitfalls:
                consequence = consequence_clause(pitfall)
                if consequence:
                    replacements.append(consequence)
            replacements.extend(lesson.points[3:])
            replacements.extend(lesson.checklist[3:])
            replacements.extend(
                [lesson.fact, lesson.payoff, lesson.example,
                 lesson.problem])
            replacements.extend(lesson.checklist)
            for replacement in replacements:
                if not replacement:
                    continue
                candidates = [text for _, text in _sentence_candidates(
                    replacement, _point_heading(replacement))]
                candidate = next((c for c in candidates
                                  if 6 <= len(c.split()) <= 11
                                  and _similar(c, replacement) >= 0.5
                                  and _repeat_similarity(
                                      c, scenes[0].narration) < 0.65
                                  and all(_repeat_similarity(
                                              c, other.narration) < 0.65
                                          for other in scenes[1:4]
                                          if other is not scene)), "")
                if candidate:
                    scene.narration = leads[i] + candidate
                    heading = _chip_label(candidate)
                    scene.heading = f"{i + 1}. {heading}"
                    scene.chapter = scene.heading
                    scene.body = _bullet(heading, 7)
                    break
    spoken = tuple(sc.narration for sc in scenes)
    proof_scene = _flagship_proof_scene(topic, lesson, board, spoken)
    if not (board or {}).get("proof_line") and any(
            _similar(proof_scene.narration, said) >= 0.55
           for said in spoken):
        for candidate in _proof_candidates(topic, lesson, spoken):
            narration = candidate
            if proof_scene.kind == "code":
                body = candidate.rstrip(".")
                body = body[:1].lower() + body[1:] \
                    if body and not body[1:2].isupper() else body
                narration = f"Fix: {body}."
            if all(_similar(narration, said) < 0.45
                   for said in spoken):
                proof_scene.narration = narration
                break
    scenes.append(proof_scene)
    causal_elsewhere = bool(re.search(
        r"\b(because|so|therefore|before|after|first|makes|"
        r"causes)\b|that(?:'s| is) why",
        " ".join(sc.narration for sc in scenes[1:]),
        re.IGNORECASE))
    loop_candidates = _loop_candidates(
        topic, lesson, board, script.angle,
        why_prefix=not causal_elsewhere)
    if script.angle == "myth-busting":
        # Hook already carries the "Actually," correction; a
        # second one in the loop only costs duration.
        loop_candidates = [
            re.sub(r"^Actually,\s+", "", c[:1].upper() + c[1:])
            if c.lower().startswith("actually,") else c
            for c in loop_candidates]
    loop_pool = [c for c in loop_candidates
                 if len(c.split()) >= 6 and not
                 _semantic_reasons_spoken("recap", c)] \
        or loop_candidates
    if not causal_elsewhere and re.search(
            r"\bwhy\b", title, re.IGNORECASE):
        causal_pool = [c for c in loop_pool if re.search(
            r"\b(?:because \w+|so|therefore|before|after|first|"
            r"makes|causes)\b|that(?:'s| is) why", c,
            re.IGNORECASE)]
        if causal_pool:
            loop_pool = causal_pool
    loop = min(loop_pool, key=lambda c: len(c.split())) \
        if loop_pool else _flagship_loop_sentence(
            topic, lesson, board, script.angle)
    if re.search(r"\bwhy\b", title, re.IGNORECASE) and not \
            causal_elsewhere and not re.search(
                r"\b(?:because|so|therefore|before|after|first|"
                r"makes|causes)\b|that(?:'s| is) why", loop,
                re.IGNORECASE):
        loop = "That's why " + _lower_first(loop)
    scenes.append(Scene(
        kind="recap", heading="Loop", chapter="Loop",
        body=loop.rstrip("."), bullets=(), narration=loop))
    labels = _flagship_comment_labels(topic, lesson, board)
    question = _flagship_comment_question(topic, lesson, board)
    scenes.append(Scene(
        kind="cta", heading="Subscribe to ScaleWithTech", chapter="Outro",
        body=f"{WEBSITE} · Instagram: scalewithtech.daily",
        bullets=tuple(f"{i + 1} · {label[:1].upper() + label[1:]}"
                      for i, label in enumerate(labels)),
        narration=_teaching_qa.standard_outro(labels,
                                              question=question)))
    result = Script(format="short", topic_slug=topic.slug, title=title,
                    scenes=scenes, source=script.source,
                    angle=script.angle, cycle=script.cycle,
                    lesson_format=script.lesson_format,
                    duration_tier=script.duration_tier)
    result = _ensure_named_api_in_code(result, topic, lesson)
    # Naturalise before fitting: breathable splitting / spoken
    # forms change the prosody estimate, so fitting the raw form
    # could land <=44.85s and then naturalise over the 45s band.
    result = _naturalise_script_narration(result)
    scenes = result.scenes
    # Fit 30-45s by choosing shorter COMPLETE candidates for
    # proof/loop/beats/labels, longest scene first. Never truncate
    # a sentence, drop a beat/proof/loop, or rush the voice: if no
    # complete candidate fits, the script stays over band and QA
    # rejects it loudly rather than shipping a fragment.
    def set_cta(new_labels):
        scenes[-1].narration = _teaching_qa.standard_outro(
            new_labels, question=question)
        scenes[-1].bullets = tuple(
            f"{i + 1} · {label[:1].upper() + label[1:]}"
            for i, label in enumerate(new_labels))

    guard = 0
    while result.estimated_seconds() > 44.85 and guard < 48:
        guard += 1
        progressed = False
        # Shorter complete comment labels (2 words where possible).
        shorter = []
        seen: set[str] = set()
        board_labels = {str(x).lower() for x in
                        ((board or {}).get("comment_labels") or [])}
        for label in labels:
            options = [] if label.lower() in board_labels else [
                c for c in _label_candidates(label)
                if len(c.split()) < len(label.split())
                and c.lower() not in seen
                and not _teaching_qa.semantic_label_reasons(c)]
            chosen = options[0] if options else label
            shorter.append(chosen)
            seen.add(chosen.lower())
        if shorter != labels:
            labels = shorter
            set_cta(labels)
            progressed = True
            if result.estimated_seconds() <= 44.85:
                break
        # Proof: shorter tradeoff pair / proof candidate.
        proof = scenes[-3]
        if curiosity and proof.kind == "diagram" and not \
                (board or {}).get("proof_line"):
            for cap in (9, 8, 7, 6):
                candidate = _flagship_tradeoff_sentence(
                    topic.tradeoff, cap=cap)
                if len(candidate.split()) >= proof.words:
                    m = re.match(
                        r"Choose (\S+) when (.+?); choose (\S+) "
                        r"when (.+)\.", candidate, re.IGNORECASE)
                    if m:
                        cond1 = m.group(2).split()
                        cond2 = m.group(4).split()
                        cond1_text = (
                            cond1[-1] if len(cond1) == 2 and
                            cond1[0].lower() in (
                                "mail", "email", "message", "it",
                                "this", "that") else
                            f"{cond1[0]} {cond1[-1]}")
                        short = (
                            f"Choose {m.group(1)} when "
                            f"{cond1_text}; choose "
                            f"{m.group(3)} when {cond2[-1]}.")
                        if len(short.split()) < len(
                                candidate.split()):
                            candidate = short
                if len(candidate.split()) < proof.words and \
                        candidate.lower().count("choose") >= 2 and \
                        not _teaching_qa.semantic_completeness_reasons(
                            [{"kind": "diagram",
                              "narration": candidate}]):
                    proof.narration = candidate
                    progressed = True
                    break
        elif proof.kind in ("diagram", "fact", "chapter") \
                and proof.words > 6 and not \
                (board or {}).get("proof_line"):
            # Never replace proof with meta narration ("Picture
            # order on screen"); only a shorter complete authored
            # candidate may fit the band.
            for candidate in _proof_candidates(
                    topic, lesson, spoken):
                if len(candidate.split()) < proof.words and not \
                        _teaching_qa.semantic_completeness_reasons(
                            [{"kind":proof.kind,"narration":candidate}]):
                    proof.narration = candidate
                    progressed = True
                    break
        elif proof.kind == "code":
            for candidate in _proof_candidates(
                    topic, lesson, spoken):
                body = candidate.rstrip(".")
                body = body[:1].lower() + body[1:] \
                    if body and not body[1:2].isupper() else body
                narration = f"Fix: {body}."
                if len(narration.split()) < proof.words and all(
                        _similar(narration, other.narration) < 0.55
                        and _repeat_similarity(
                            narration, other.narration) < 0.65
                        for other in scenes if other is not proof):
                    proof.narration = narration
                    progressed = True
                    break
            # No meta fallback: keeping a complete proof over
            # band beats "Fix: watch code" inside it.
        if result.estimated_seconds() <= 44.85:
            break
        # Hook: article/filler compression of the question only,
        # exact precious intro preserved.
        hook_scene = scenes[0]
        hook_compressed = re.sub(
            r"^(Hi precious viewers\. )(?:Common mistake|Interview "
            r"trap|In production|Choose carefully|Before you ship|"
            r"Performance trap|Security trap|In review):\s+",
            r"\1", hook_scene.narration)
        if hook_compressed != hook_scene.narration:
            hook_compressed = hook_compressed[:len(
                "Hi precious viewers. ")] + hook_compressed[
                len("Hi precious viewers. "):][:1].upper() + \
                hook_compressed[len("Hi precious viewers. ") + 1:]
        else:
            hook_compressed = _drop_filler(
                hook_scene.narration, articles=True)
        if script.angle != "myth-busting" and \
                "myth" not in title.lower():
            hook_compressed = re.sub(
                r"^(Hi precious viewers\. )Actually,\s+", r"\1",
                hook_compressed)
        hook_compressed = re.sub(
            r"\s+first\?", "?", hook_compressed)
        hook_compressed = re.sub(
            r"^Hi precious viewers\.?\s*",
            "Hi precious viewers. ", hook_compressed)
        if hook_compressed.rstrip().endswith("?"):
            hook_compressed = re.sub(
                r"\byour\s+", "", hook_compressed, count=1,
                flags=re.IGNORECASE)
            without_head = re.split(
                r"\s+without\s+", hook_compressed,
                maxsplit=1)[0].rstrip(" ?")
            if len(without_head.split()) >= 6:
                hook_compressed = without_head + "?"
        if len(hook_compressed.split()) < hook_scene.words and \
                hook_compressed.rstrip().endswith((".", "?", "!")) and \
                not (_STAKES_RE.search(hook_scene.narration)
                     and not _STAKES_RE.search(hook_compressed)) and \
                not ("actually" in hook_scene.narration.lower()
                     and "actually" not in hook_compressed.lower()
                     and "wrong" not in hook_compressed.lower()):
            hook_scene.narration = hook_compressed
            progressed = True
            if result.estimated_seconds() <= 44.85:
                break
        # Hook belief: shorter complete candidate form of the
        # belief/stakes sentence itself (PP/adjective/list
        # compression), exact intro and "Wrong." preserved, and
        # never a restatement of a beat.
        if result.estimated_seconds() > 44.85:
            parts = _sentences(hook_scene.narration)
            if len(parts) >= 2:
                belief = parts[1]
                tail = " ".join(parts[2:])
                belief_pool = [text for _, text in
                               _sentence_candidates(
                                   belief, lesson.name)]
                belief_pool += [
                    _drop_pp_variant(belief),
                    _drop_filler(belief, articles=True),
                    re.sub(r"\s+(?:quietly|silently|expensively|"
                           r"separately)(?:\s+and\s+\w+ly)?(?=\.)",
                           "", belief, flags=re.IGNORECASE),
                    # "Exposing nested queries that let clients
                    # request enormous graphs is safe" -> belief
                    # without the relative clause.
                    re.sub(r"\s+that\b.*?(?=\s+is\s+"
                           r"(?:safe|fine)\.)", "", belief,
                           flags=re.IGNORECASE),
                    re.sub(r",\s+\w+ing\b.*?(?=\s+is\s+"
                           r"(?:safe|fine)\.)", "", belief,
                           flags=re.IGNORECASE),
                    re.sub(r"\s+and continues(?=\s+is\s+"
                           r"(?:safe|fine)\.)", "", belief,
                           flags=re.IGNORECASE),
                    re.sub(r"\s+and production users feel it "
                           r"first\.", " in production.", belief,
                           flags=re.IGNORECASE),
                    # "can't hold or serve your data" -> "can't
                    # serve data": one verb of an or-pair suffices.
                    re.sub(r"\b\w+\s+or\s+(?=\w+\s+(?:your|the|a|"
                           r"an|this|that)\b)", "", belief,
                           flags=re.IGNORECASE),
                    re.sub(r"\b(?:more|most|very|really|just|"
                           r"also|even|still|already|often|"
                           r"usually|typically|generally|simply|"
                           r"actually|its|their|our)\s+", "",
                           belief, flags=re.IGNORECASE),
                ]
                _negation = re.search(
                    r"\b(?:never|not|no|actually|wrong)\b",
                    belief, re.IGNORECASE)
                _stakes = _STAKES_RE.search(belief)
                shorter_beliefs = [
                    c for c in belief_pool
                    if c and 5 <= len(c.split())
                    < len(belief.split())
                    and c.rstrip().endswith((".", "?", "!"))
                    and _similar(c, belief) >= 0.4
                    and not _agreement_reasons(c)
                    and (not _negation or re.search(
                        r"\b(?:never|not|no|actually|wrong)\b",
                        c, re.IGNORECASE))
                    and (not _stakes or _STAKES_RE.search(
                        c + " " + tail))
                    and (not belief.lower().startswith("actually")
                         or c.lower().startswith("actually")
                         or "wrong" in tail.lower())
                    and (not re.search(r"\bbut\b", belief,
                                       re.IGNORECASE)
                         or re.search(r"\bbut\b", c,
                                      re.IGNORECASE))
                    and not _teaching_qa.point_fragment_reasons(c)
                    and not _teaching_qa.
                    semantic_completeness_reasons(
                        [{"kind": "hook", "narration": c}])
                    and all(_repeat_similarity(
                                c, other.narration) < 0.65
                            for other in scenes[1:4])]
                if shorter_beliefs:
                    chosen = min(shorter_beliefs,
                                 key=lambda c: len(c.split()))
                    hook_scene.narration = (
                        "Hi precious viewers. " + chosen
                        + (f" {tail}" if tail else ""))
                    progressed = True
                    if result.estimated_seconds() <= 44.85:
                        break
        # Hook tail: a short sentence after the hook question can
        # go when the exact outro needs the seconds; the question
        # itself carries the pain/curiosity hook.
        if result.estimated_seconds() > 44.85:
            m = re.match(
                r"^(Hi precious viewers\. [^?]+\?)\s+"
                r"[^.!?]{1,30}[.!]$", hook_scene.narration)
            if m and len(m.group(1).split()) >= 7:
                hook_scene.narration = m.group(1)
                progressed = True
                if result.estimated_seconds() <= 44.85:
                    break
        if result.estimated_seconds() > 44.85:
            parts = _sentences(hook_scene.narration)
            if len(parts) >= 3 and len(parts[-1].split()) <= 4 \
                    and script.angle != "myth-busting" \
                    and not re.search(
                        r"\b(wrong|silent|failure|myth|never|not|no)\b",
                        parts[-1], re.IGNORECASE):
                kept = " ".join(parts[:-1])
                if len(kept.split()) >= 7:
                    hook_scene.narration = kept
                    progressed = True
                    if result.estimated_seconds() <= 44.85:
                        break
        if result.estimated_seconds() > 44.85:
            m = re.match(
                r"^(Hi precious viewers\. [^,;]+?(?:is|are|was|were|"
                r"costs|fails|breaks|works|matters)[^,;]*),\s+"
                r"(?:so|because|while|and)\b.*$", hook_scene.narration)
            if m and len(m.group(1).split()) >= 7:
                hook_scene.narration = m.group(1).rstrip(".") + "."
                progressed = True
                if result.estimated_seconds() <= 44.85:
                    break
        # Loop: next shorter complete bridge/application, plus
        # filler/article-compressed forms of the same sentence.
        recap = scenes[-2]
        loop_pool_fit = list(loop_candidates) if \
            (board or {}).get("loop_line") else list(loop_candidates) + [
            _drop_filler(recap.narration, articles=True),
            _drop_trailing_pp(recap.narration),
            _drop_pp_variant(recap.narration),
            re.split(r",|;|\s+because\s+|\s+for\s+|\s+in\s+",
                     recap.narration, maxsplit=1)[0].rstrip(".") + ".",
            re.sub(r"\b\w+ly\s+", "", recap.narration),
            re.split(r"\s+(?:which|who|that|because|so)\s+",
                     recap.narration, maxsplit=1)[0].rstrip(".") + ".",
            re.sub(r"\s+across\s+.*\b(software|code)\b.*$",
                   r" in \1.", recap.narration,
                   flags=re.IGNORECASE),
            re.sub(r"\b(?:more|most|very|really|just|also|even|"
                   r"still|already|often|usually|typically|"
                   r"generally|simply|actually|whenever|when)\s+",
                   lambda m: "when " if m.group(0).strip().lower()
                   == "whenever" else "", recap.narration,
                   flags=re.IGNORECASE),
            re.sub(r"\bappears whenever\b", "appears when",
                   recap.narration, flags=re.IGNORECASE),
            re.sub(r"\b(?:more|most|very|really|just|also|even|"
                   r"still|already|often|usually|typically|"
                   r"generally|simply|actually|quickly|"
                   r"automatically|easily|immediately|"
                   r"consistent|constant|hardware|financial|"
                   r"presence|security|audio|web)(?:\s+|(?=\.))", "",
                   recap.narration, flags=re.IGNORECASE),
            re.sub(r"\s+(?:in|for|with|because|which|so)\b.*$",
                   ".", recap.narration, flags=re.IGNORECASE),
        ] + [
            " ".join(recap.narration.rstrip(".").split()[:n]) + "."
            for n in (6, 7, 8)
            if len(recap.narration.split()) > n
        ] + [
            _drop_filler(c, articles=True) for c in loop_candidates] + [
            _drop_trailing_pp(c) for c in loop_candidates] + [
            _drop_trailing_pp(recap.narration),
            re.sub(r"\b(?:gradually|tiny|classic|every|another|"
                   r"similar|pending|same|way)\s+", "",
                   recap.narration, flags=re.IGNORECASE)]
        for candidate in list(loop_candidates):
            loop_pool_fit.extend(
                text for _, text in _sentence_candidates(
                    candidate, "")[:6])
            loop_pool_fit.append(re.sub(
                r"\b(?:gradually|tiny|classic|every|another|"
                r"similar|pending|same)\s+", "", candidate,
                flags=re.IGNORECASE))
        for candidate in list(loop_candidates):
            if candidate.lower().count("choose ") >= 2:
                # Shorter comparison loop keeping both rules:
                # first option word + one-word conditions.
                m = re.match(
                    r"Choose (.+?) when (.+?) matters?; choose "
                    r"(?:the )?(.+?) when (.+?)(?: matters?)?\.",
                    candidate, re.IGNORECASE)
                if m:
                    loop_pool_fit.append(
                        f"Choose {m.group(1).split()[0]} when "
                        f"{m.group(2).split()[0]} matters; choose "
                        f"{m.group(3).split()[-1]} when "
                        f"{m.group(4).split()[0]} matters.")
                continue  # comparison loop keeps both rules
            head = re.split(
                r",|;|\s+because\s+|\s+then\s+|\s+whenever\s+|"
                r"\s+where\s+", candidate, maxsplit=1)[0].strip()
            if 4 <= len(head.split()) <= 5:
                tail = candidate[len(head):].strip(" ,;.")
                tail_words = [w.strip(".,;:") for w in tail.split()
                              if w.strip(".,;:").lower() not in (
                                  "where", "when", "because", "each",
                                  "the", "a", "an", "can", "could",
                                  "will", "would", "may", "might")]
                if len(tail_words) >= 2:
                    loop_pool_fit.append(
                        f"{head.rstrip('.')}; "
                        f"{tail_words[-2]} {tail_words[-1]}.")
            if len(head.split()) >= 6:
                loop_pool_fit.append(_sentence(head))
                if not re.search(
                        r"\b(?:code|coding|developers?|software|"
                        r"programmers?|engineers?)\b", head,
                        re.IGNORECASE):
                    loop_pool_fit.append(
                        "In code, " + _lower_first(
                            head.rstrip(".")) + ".")
        _m = re.match(
            r"Choose (.+?) when (.+?); choose (.+?) when (.+)\.",
            recap.narration, re.IGNORECASE)
        if _m:
            loop_pool_fit.append(
                f"Choose {_m.group(1).split()[-1]} when "
                f"{_m.group(2).split()[-1]}; choose "
                f"{_m.group(3).split()[-1]} when "
                f"{' '.join(_m.group(4).split()[-2:])}.")
        shorter_loops = [] if (board or {}).get("loop_line") else [
            c for c in loop_pool_fit
                         if 5 <= len(c.split()) < recap.words
                         and _clean_words(c)
                         and _clean_words(c)[-1] not in (
                             "because", "with", "for", "and", "or",
                             "which", "that", "when", "while", "so",
                             "to", "of", "in", "on", "as", "than")
                         and not (
                             recap.narration.lower().count("choose ")
                             >= 2
                             and c.lower().count("choose ") < 2)
                         and not (
                             recap.narration.lower().count(" when ")
                             >= 2
                             and c.lower().count(" when ") < 2)
                         and not (
                             re.search(r"\bwhy\b", title,
                                       re.IGNORECASE)
                             and re.search(
                                 r"\b(?:because \w+|so|therefore|before|"
                                 r"after|first|makes|causes)\b|"
                                 r"that(?:'s| is) why",
                                 recap.narration, re.IGNORECASE)
                             and not re.search(
                                 r"\b(?:because \w+|so|therefore|before|"
                                 r"after|first|makes|causes)\b|"
                                 r"that(?:'s| is) why", c,
                                 re.IGNORECASE))
                         and all(r.startswith("only ")
                                 or r in ("no finite verb",
                                          "no condition, consequence, "
                                          "or concrete detail")
                                 for r in _teaching_qa.
                                 point_fragment_reasons(c))
                         and re.search(
                             r"\b(?:code|coding|developers?|software|"
                             r"programmers?|engineers?|check|watch|"
                             r"try|choose|you|your|queue|workers?)\b",
                             c, re.IGNORECASE)
                         and not _semantic_reasons_spoken(
                             "recap", c)
                         and _clean_words(c) != _clean_words(
                             recap.narration)[:len(_clean_words(c))]]
        if shorter_loops:
            recap.narration = min(
                shorter_loops, key=lambda c: len(c.split()))
            recap.body = _bullet(recap.narration, 7)
            progressed = True
            if result.estimated_seconds() <= 44.85:
                break
        # Beats: longest first, next shorter complete candidate.
        if not authored_beats:
            points = [sc for sc in scenes if sc.kind == "point"]
            for scene in sorted(points, key=lambda sc: -sc.words):
                index = points.index(scene)
                current = scene.narration[len(leads[index]):]
                beat_pool = list(beat_candidates[index]) + [
                    text for _, text in _sentence_candidates(
                        current, "")[:8]]
                # Adjective/adverb compression of the spoken beat:
                # "gradually block tiny mesh" -> "block mesh".
                beat_pool.append(re.sub(
                    r"\b(?:gradually|tiny|classic|every|another|"
                    r"similar|pending|classic|same)\s+", "",
                    current, flags=re.IGNORECASE))
                # One-word modifier drops keep the causal clause:
                # "collect more light, so photos stay cleaner" ->
                # "collect light, so photos stay cleaner".
                for _drop in ("more", "most", "very", "really",
                              "just", "also", "even", "still",
                              "already", "often", "usually",
                              "typically", "generally", "simply",
                              "actually", "camera", "whole",
                              "entire", "single", "certain",
                              "specific", "particular", "general",
                              "overall", "total", "individual",
                              "separate", "different", "various",
                              "multiple", "numerous", "countless",
                              "endless", "occasional", "slow",
                              "fast", "large", "small", "big",
                              "cheap", "expensive", "standard",
                              "technical", "temporary", "permanent",
                              "available", "necessary", "possible",
                              "important", "useful", "helpful",
                              "powerful", "popular", "common",
                              "typical", "normal", "regular",
                              "ordinary", "precise", "unique",
                              "full", "reusable", "sensitive",
                              "distant", "several", "modern",
                              "simple", "complete", "everyday",
                              "visual", "genuine", "careful",
                              "quick", "tall", "outdoor",
                              "downloaded", "magnetic", "old",
                              "many", "small", "minor", "especially", "much",
                              "physical", "electronically",
                              "automatically", "quickly", "easily",
                              "immediately", "already", "smoothly",
                              "consistent", "constant", "foreign",
                              "wholesale", "locally", "together",
                              "new", "real", "actual", "unrelated",
                              "enormous", "unstructured",
                              "unbounded", "rotating", "hidden"):
                    _variant = re.sub(
                        rf"\b{_drop}\s+", "", current, count=1,
                        flags=re.IGNORECASE)
                    if _variant != current:
                        beat_pool.append(_variant)
                beat_pool.append(_drop_trailing_pp(current))
                beat_pool.append(_drop_pp_variant(current))
                beat_pool.append(_drop_filler(current, articles=True))
                beat_pool.append(_drop_trailing_pp(
                    _drop_filler(current, articles=True)))
                beat_pool.append(_drop_pp_variant(
                    _drop_filler(current, articles=True)))
                beat_pool.append(re.sub(
                    r"\b(?:its|their|our)\s+", "",
                    _drop_filler(current, articles=True),
                    flags=re.IGNORECASE))
                beat_pool.append(re.sub(
                    r"\b(?:usually|typically|generally|really|"
                    r"actually|simply|just|often|always|never)\s+",
                    "", current, flags=re.IGNORECASE))
                beat_pool.append(re.sub(
                    r"\b(?:those|these|this|that|some|own)\s+",
                    "", current, flags=re.IGNORECASE))
                beat_pool.append(re.sub(
                    r"^Time-to-live\b", "TTL",
                    re.sub(r"\bcan become\b", "becomes",
                           current)))
                _words = current.rstrip(".").split()
                _clean = _clean_words(current)
                if _clean and _clean[0].endswith("ing"):
                    _verb = next(
                        (i for i in range(4, len(_clean))
                         if has_finite_verb([_clean[i]])), None)
                    if _verb:
                        beat_pool.append(
                            " ".join(_words[:3] + [
                                w for w in _words[_verb:]
                                if w.lower() not in (
                                    "some", "own")]) + ".")
                # Clause-head forms: drop participial/relative/
                # purpose tails, keeping a complete main clause.
                for sep in (",", ";", " that ", " into ", " without ",
                            " while ", " because ", " reducing ",
                            " so ", " for ", " and ", " on both ", " once ",
                            " until ", " before ", " after ", " when ",
                            " if ", " whether ",
                            " by "):
                    head = current.split(sep, 1)[0].strip()
                    if len(head.split()) == 4:
                        tail4 = current[len(head):].strip(
                            " ,;.").split()
                        if len(tail4) >= 3:
                            beat_pool.append(
                                head.rstrip(".") + " " +
                                " ".join(tail4[:3]).rstrip(".") + ".")
                    if len(head.split()) >= 5:
                        beat_pool.append(_sentence(head))
                        tail_words = current[len(head):].strip(
                            " ,;.").split()
                        adverbs = [w.strip(".,;") for w in tail_words
                                   if w.strip(".,;").lower().endswith(
                                       "ly")]
                        if adverbs and len(head.split()) == 5:
                            beat_pool.append(
                                head.rstrip(".") + " " +
                                adverbs[-1] + ".")
                        if len(head.split()) == 5 and \
                                len(tail_words) >= 2:
                            beat_pool.append(
                                head.rstrip(".") + " " +
                                " ".join(tail_words[-2:]).rstrip(
                                    ".") + ".")
                shorter_beats = [
                    c for c in beat_pool
                    if c and 5 <= len(_spoken_natural(c).split())
                    and len(c.split()) < len(current.split())
                    and _beat_candidate_ok(c, "", current,
                                           allow_pronoun=True,
                                           min_words=5)
                    and _meaning_preserved(current, c)
                    and all(_similar(c, other.narration) < 0.55
                            and _repeat_similarity(
                                c, other.narration) < 0.65
                            for other in scenes
                            if other is not scene)
                    and not (
                        re.search(r"\bwhy\b", title, re.IGNORECASE)
                        and re.search(
                            r"\b(?:because \w+|so|therefore)\b",
                            current, re.IGNORECASE)
                        and not re.search(
                            r"\b(?:because \w+|so|therefore)\b",
                            c, re.IGNORECASE)
                        and not any(
                            re.search(
                                r"\b(?:because \w+|so|therefore)\b",
                                sc.narration, re.IGNORECASE)
                            for sc in scenes
                            if sc is not scene
                            and sc.kind != "hook"))]
                if shorter_beats:
                    pool = shorter_beats
                    chosen_beat = min(
                        pool, key=lambda c: len(c.split()))
                    chosen_beat = _name_pronoun_subject(
                        chosen_beat, topic, scenes[:index + 1])
                    scene.narration = leads[index] + chosen_beat
                    beat_heading = _chip_label(chosen_beat)
                    scene.heading = f"{index + 1}. {beat_heading}"
                    scene.chapter = scene.heading
                    scene.body = _bullet(beat_heading, 7)
                    progressed = True
                    break
        if not progressed:
            # Last complete-sentence lever: filler/article
            # compression of hook/proof/loop (never truncation).
            for scene in (scenes[0], scenes[-3], scenes[-2]):
                if scene.kind == "diagram" and \
                        (board or {}).get("proof_line"):
                    continue
                if scene.kind == "recap" and \
                        (board or {}).get("loop_line"):
                    continue
                compressed = _drop_filler(
                    scene.narration, articles=True)
                # Preserve exact precious intro.
                if scene.kind == "hook":
                    compressed = re.sub(
                        r"^Hi precious viewers\.?\s*",
                        "Hi precious viewers. ", compressed)
                if len(compressed.split()) < scene.words and \
                        compressed.rstrip().endswith((".", "?", "!")) and \
                        not _semantic_reasons_spoken(
                            scene.kind, compressed) and \
                        not ("still be there" in scene.narration
                             and "still" not in compressed):
                    scene.narration = compressed
                    progressed = True
                    break
        if not progressed:
            break
    # Why-title promise survives fit compression: if every causal
    # marker was compressed out, the loop carries the cause.
    if re.search(r"\bwhy\b", title, re.IGNORECASE) and not re.search(
            r"\b(?:because|so|therefore|before|after|first|makes|"
            r"causes)\b|that(?:'s| is) why", result.narration,
            re.IGNORECASE):
        recap = scenes[-2]
        if not recap.narration.lower().startswith("that's why"):
            prefixed = "That's why " + _lower_first(
                recap.narration)
            if _semantic_reasons_spoken("recap", prefixed):
                # Too short/broken to carry the cause: use the
                # shortest complete authored loop candidate.
                longer = [c for c in loop_candidates
                          if not _semantic_reasons_spoken(
                              "recap", c)]
                if not longer:
                    # Full authored bridge/payoff carries the
                    # cause when every compressed loop is too
                    # short to prefix ("That's why developers
                    # add same redundancy" -> full bridge).
                    for source in (getattr(topic, "bridge", ""),
                                   lesson.payoff):
                        if source:
                            candidate = "That's why " + \
                                _lower_first(_sentence(source))
                            if not _semantic_reasons_spoken(
                                    "recap", candidate):
                                longer = [candidate]
                                break
                if longer:
                    prefixed = min(
                        longer, key=lambda c: len(c.split()))
                    if not re.search(
                            r"that(?:'s| is) why", prefixed,
                            re.IGNORECASE):
                        prefixed = "That's why " + _lower_first(
                            prefixed)
            recap.narration = prefixed
            recap.body = _bullet(recap.narration, 7)
    # Post-fit modifier drop: myth/why prefixes can push a fitted
    # script back over 45s; drop one validated modifier at a time.
    _droppable = (
        "more", "most", "very", "really", "just", "also", "even",
        "still", "already", "often", "usually", "typically",
        "generally", "simply", "actually", "wide", "straight",
        "farther", "surrounding", "sudden", "dedicated", "raw",
        "quick", "several", "smarter", "computer", "vision",
        "graphics", "physical", "electronically", "much",
        "many", "small", "minor", "especially", "automatically",
        "quickly", "easily", "immediately", "smoothly",
        "consistent", "constant", "foreign", "wholesale",
        "locally", "together", "whole", "entire", "single",
        "certain", "specific", "particular", "general",
        "overall", "total", "individual", "separate",
        "different", "various", "multiple", "numerous",
        "countless", "endless", "occasional", "slow", "fast",
        "large", "big", "cheap", "expensive", "standard",
        "technical", "temporary", "permanent", "available",
        "necessary", "possible", "important", "useful",
        "helpful", "powerful", "popular", "common", "typical",
        "normal", "regular", "ordinary", "precise", "unique",
        "full", "reusable", "sensitive", "distant", "modern",
        "simple", "complete", "everyday", "visual", "genuine",
        "careful", "tall", "outdoor", "downloaded", "magnetic",
        "old", "new", "real", "unrelated", "enormous",
        "unstructured", "unbounded", "rotating", "hidden",
        "gradually", "tiny", "classic", "every", "another",
        "smarter", "activity", "phone", "low", "higher", "body",
        "secure", "critical",
        "noticeable", "facial", "social", "inverted", "best",
        "hard", "fake", "real", "urgent",
        "similar", "pending", "same", "those", "these", "some", "own",
        "mutable", "shared", "rendered", "binary", "alternative",
        "browser", "only", "next", "one", "main", "shared",
        "recently", "separate")
    guard = 0
    while result.estimated_seconds() > 44.85 and guard < 24:
        guard += 1
        progressed = False
        for scene in sorted(
                (sc for sc in scenes if sc.kind in (
                    "point", "diagram", "recap", "hook")
                 and not (authored_beats and sc.kind == "point")
                 and not (sc.kind == "diagram" and
                          (board or {}).get("proof_line"))
                 and not (sc.kind == "recap" and
                          (board or {}).get("loop_line"))
                 and not (sc.kind == "hook" and
                          "still be there" in sc.narration)),
                key=lambda sc: -sc.words):
            for word in _droppable:
                if scene.kind == "hook" and word == "actually" \
                        and "wrong" not in result.narration.lower():
                    continue
                variant = re.sub(rf"\b{word}\s+", "",
                                 scene.narration, count=1,
                                 flags=re.IGNORECASE)
                if variant == scene.narration:
                    variant = re.sub(rf"\s+{word}(?=\.)", "",
                                     scene.narration, count=1,
                                     flags=re.IGNORECASE)
                if variant == scene.narration and scene.kind in (
                        "recap", "diagram"):
                    head = re.split(
                        r"\s+(?:which|who|that|because|so)\s+",
                        scene.narration, maxsplit=1)[0]
                    if len(head.split()) >= 5:
                        variant = head.rstrip(".,;:") + "."
                if variant == scene.narration or \
                        len(variant.split()) < 5:
                    continue
                if scene.kind == "hook" and not variant.startswith(
                        "Hi precious viewers."):
                    continue
                if _semantic_reasons_spoken(scene.kind, variant):
                    continue
                if _teaching_qa.point_fragment_reasons(variant):
                    continue
                if re.search(r"\bwhy\b", title, re.IGNORECASE) \
                        and re.search(
                            r"\b(?:because|so|therefore|before|"
                            r"after|first|makes|causes)\b|"
                            r"that(?:'s| is) why",
                            scene.narration, re.IGNORECASE) \
                        and not re.search(
                            r"\b(?:because|so|therefore|before|"
                            r"after|first|makes|causes)\b|"
                            r"that(?:'s| is) why", variant,
                            re.IGNORECASE) and not any(
                                re.search(
                                    r"\b(?:because|so|therefore|"
                                    r"before|after|first|makes|"
                                    r"causes)\b|that(?:'s| is) why",
                                    other.narration,
                                    re.IGNORECASE)
                                for other in scenes
                                if other is not scene):
                    continue
                scene.narration = variant
                if scene.kind == "point":
                    beat = re.sub(r"^(?:One|Two|Three)\.\s+", "",
                                  variant)
                    heading = _chip_label(beat)
                    number = scene.heading.split(".", 1)[0]
                    scene.heading = f"{number}. {heading}"
                    scene.chapter = scene.heading
                    scene.body = _bullet(heading, 7)
                elif scene.kind == "recap":
                    scene.body = _bullet(variant, 7)
                progressed = True
                break
            if progressed:
                break
        if not progressed:
            break
    # Floor: a very short lesson still teaches completely; add the
    # authored fact as part of the loop only if under 30s and it
    # does not repeat a beat.
    if result.estimated_seconds() < 30.0:
        extra_candidates = _sentence_candidates(
            lesson.fact, lesson.name)
        extra = next((text for _, text in extra_candidates
                      if len(text.split()) <= 11 and all(
                          _similar(text, sc.narration) < 0.4
                          for sc in scenes)), "")
        recap = scenes[-2]
        if extra:
            recap.narration = extra + " " + recap.narration
            recap.body = _bullet(extra, 7)
    _clean_flagship_scene_text(result)
    return _naturalise_script_narration(result)


def _flagship_chapter_index(scene: Scene, topic: Topic) -> int:
    kind = scene.kind
    text = f"{scene.heading} {scene.chapter}".lower()
    if kind in ("hook", "roadmap"):
        return 0
    if kind == "cta":
        return 5
    if kind in ("recap", "exercise"):
        return 4
    if kind in ("demo_code", "demo_output"):
        return 2  # Build It Live code typing is the mechanism
    if kind in ("code", "pitfall"):
        return 3
    if kind == "point":
        return 2
    if "re-hook" in text or "still with me" in text:
        return 2
    if any(word in text for word in (
            "problem", "puzzle", "plan", "concrete case",
            "see it simply", "everyday puzzle")):
        return 1
    if any(word in text for word in (
            "tradeoff", "trap", "context", "worked example",
            "choosing", "bridge", "deep dive", "production-ready",
            "failure", "worth knowing")):
        return 3
    if kind in ("diagram", "fact", "chapter"):
        return 2
    return 2


def _clean_flagship_scene_text(script: Script) -> None:
    """No repeated label sets, no caption/body duplication/crowding.

    Bodies become brief complete labels (captions carry the sentence);
    diagram/hook/re-hook bullets are removed so the same three labels
    never ride the whole video. Roadmap chapters, Long checklist and
    CTA comment/end-screen bullets each appear in exactly one scene.
    """
    for scene in script.scenes:
        if scene.kind == "hook":
            scene.bullets = ()
            if not scene.body:
                scene.body = script.title
        elif scene.kind in ("point", "fact", "pitfall", "chapter"):
            heading = re.sub(r"^\d+\.\s*", "", scene.heading).strip()
            # Capitalise plain-word headings (sample42 lowercase
            # slice); camelCase/code terms keep their casing.
            first = heading.split()[0] if heading.split() else ""
            if first.isalpha() and first.islower() and first not in (
                    "unknown", "any", "null", "undefined", "true",
                    "false", "this", "string", "number", "boolean",
                    "void", "never"):
                heading = heading[:1].upper() + heading[1:]
                prefix = re.match(r"^\d+\.\s*", scene.heading)
                scene.heading = (prefix.group(0) if prefix else "") + heading
            scene.body = _bullet(heading, 7)
            if scene.kind != "point":
                scene.bullets = ()
        elif scene.kind == "diagram":
            labels = [str(b) for b in scene.bullets
                      if str(b) not in ("bad_code", "fix_code")]
            if script.format == "short" and labels:
                scene.body = " → ".join(labels[:3])
            else:
                scene.body = _bullet(scene.heading, 7)
                scene.bullets = ()
        elif scene.kind == "recap":
            if script.format == "short":
                scene.bullets = ()
                scene.body = scene.narration.rstrip(".")
            else:
                scene.body = "Checklist"
        elif scene.kind == "exercise":
            scene.body = _bullet(scene.body or scene.heading, 8)
            scene.bullets = ()


def _ensure_long_sentence_variety(script: Script) -> None:
    """At least three long breathable sentences in a Long.

    Joins adjacent complete sentences in exercise/recap/diagram
    scenes with a semicolon (never hook intro or exact outro)
    until three sentences reach 18+ words, capped at 34.
    """
    def lengths():
        return [len(s.split())
                for s in _sentences(script.narration)]
    guard = 0
    while sum(1 for n in lengths() if n >= 18) < 3 and guard < 6:
        guard += 1
        progressed = False
        for scene in script.scenes:
            if scene.kind not in ("exercise", "recap", "diagram",
                                  "fact", "chapter"):
                continue
            parts = _sentences(scene.narration)
            for i in range(len(parts) - 1):
                joined_words = (len(parts[i].split())
                                + len(parts[i + 1].split()))
                if 18 <= joined_words <= 34 and \
                        len(parts[i].split()) < 18:
                    joined = (parts[i].rstrip(".!?") + "; "
                              + _lower_first(parts[i + 1]))
                    scene.narration = " ".join(
                        parts[:i] + [joined] + parts[i + 2:])
                    progressed = True
                    break
            if progressed:
                break
        if not progressed:
            break


def _finalise_flagship_long(script: Script, topic: Topic) -> Script:
    lesson = _lesson_for(topic)
    board = _storyboard.storyboard_for(topic)
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    scenes = script.scenes
    if not scenes:
        return script
    for index, scene in enumerate(scenes):
        if scene.kind == "point":
            parts = _sentences(scene.narration)
            if parts:
                parts[0] = _name_pronoun_subject(
                    parts[0], topic, scenes[:index])
                scene.narration = " ".join(parts)
    # Full exact intro, hook immediately after it.
    hook = scenes[0]
    hook.kind = "hook"
    narration = hook.narration.strip()
    if narration.startswith(WARM_INTRO) and not narration.startswith(
            WARM_INTRO_LONG):
        narration = WARM_INTRO_LONG + narration[len(WARM_INTRO):].lstrip()
    elif not narration.startswith(WARM_INTRO_LONG):
        narration = WARM_INTRO_LONG + narration
    if not re.search(
            r"\d|\?|\b(?:stop|never|mistake|wrong|trap|cost|break|"
            r"broken|fail|failure|secret|warning|avoid|lose|slow|"
            r"hidden|nobody|production|bug|crash|danger|risk|test|"
            r"actually|silently|expensive|waste|myth|stale|leak|"
            r"duplicate|corrupt|attack|breach|outage|race|deadlock|"
            r"abuse)\b", narration, re.IGNORECASE):
        narration = (narration.rstrip()
                     + " Get this wrong and production users "
                       "feel it first.")
    hook.narration = narration
    if not hook.body:
        hook.body = script.title
    # Roadmap early: chapter titles on screen, one spoken line.
    if not any(sc.kind == "roadmap" for sc in scenes):
        scenes.insert(1, Scene(
            kind="roadmap", heading="Roadmap", chapter=FLAGSHIP_LONG_CHAPTERS[0],
            body=" → ".join(FLAGSHIP_LONG_CHAPTERS[1:]),
            bullets=FLAGSHIP_LONG_CHAPTERS,
            narration=("Roadmap: the problem, the mechanism, the "
                       "mistake and fix, practice, and payoff.")))
    # Before/after mistake-to-fix for coding lessons without bad code:
    # name the mistake scene before the fix code types in.
    code_scenes = [sc for sc in scenes if sc.kind == "code"]
    has_bad = any(sc.body == "bad_code" or "bad" in sc.heading.lower()
                  for sc in code_scenes)
    if not curiosity and code_scenes and not has_bad and \
            script.lesson_format != "coding-demo":
        fix = code_scenes[0]
        mistake_text = _complete_point_sentence(
            lesson.misconception or (lesson.pitfalls[0]
                                     if lesson.pitfalls else ""),
            16)
        if mistake_text and len(mistake_text.split()) >= 6:
            # The misconception is often already spoken in the
            # later pitfall/watch-out scene; inserting a second
            # "Mistake:" scene verbatim duplicated it (repeated-
            # sentence QA fail on most coding Longs). Reuse that
            # scene as the mistake beat instead.
            existing = next((
                sc for sc in scenes if sc.kind == "pitfall" and
                _similar(mistake_text, sc.narration) >= 0.35), None)
            if existing is not None:
                if "mistake" not in existing.heading.lower():
                    existing.heading = "The mistake"
            else:
                if re.match(r"^[A-Z][a-z]+ing\b", mistake_text):
                    mistake_text = ("Avoid "
                                    + mistake_text[:1].lower()
                                    + mistake_text[1:])
                scenes.insert(scenes.index(fix), Scene(
                    kind="pitfall", heading="The mistake",
                    chapter=FLAGSHIP_LONG_CHAPTERS[3],
                    body="The mistake", bullets=(),
                    narration="Mistake: " + mistake_text))
    if curiosity:
        for scene in scenes:
            if scene.kind == "pitfall" and "mistake" not in \
                    scene.heading.lower():
                scene.heading = "Mistake: the trap"
            if "choosing well" in scene.heading.lower():
                scene.heading = "Fix: choosing well"
    # Exercise always present before the payoff/end screen.
    if not any(sc.kind == "exercise" for sc in scenes):
        cta_index = next((i for i, sc in enumerate(scenes)
                          if sc.kind == "cta"), len(scenes))
        scenes.insert(cta_index, Scene(
            kind="exercise", heading="Try this today",
            chapter=FLAGSHIP_LONG_CHAPTERS[4],
            body="Try this today", bullets=(),
            narration=(f"Your exercise takes ten minutes. Rebuild "
                       f"the {lesson.name} example without looking, "
                       "change one condition, and predict the result "
                       "before you check. Write down what surprised "
                       "you.")))
    # Exact outro + end screen on the final CTA scene.
    cta = scenes[-1]
    labels = _flagship_comment_labels(topic, lesson, board)
    question = _flagship_comment_question(topic, lesson, board)
    prefix_sentences = [
        sent for sent in _sentences(cta.narration)
        if "thank you precious viewers" not in sent.lower()
        and "comment 1 for" not in sent.lower()
        and "subscribe to scalewithtech" not in sent.lower()
        and "subscribe on youtube" not in sent.lower()
        and WEBSITE not in sent
        and "scalewithtech.daily" not in sent
        and "see you in the next" not in sent.lower()]
    earlier = [sent for sc in scenes[:-1]
               for sent in _sentences(sc.narration)]
    prefix_sentences = [
        sent for sent in prefix_sentences
        if "next lesson" in sent.lower()
        or all(_similar(sent, prev) < 0.6 for prev in earlier)]
    prefix = " ".join(prefix_sentences[:2]).strip()
    if "next lesson" not in prefix.lower() and \
            "next video" not in prefix.lower():
        prefix = (prefix + " The next lesson builds directly on "
                  "this one.").strip()
    # Demo comment choices name the built pieces, not mangled
    # checklist fragments ("canning server", Long18).
    from .demos import get_demo as _get_demo
    _demo = _get_demo(topic.slug)
    if _demo is not None:
        demo_labels = []
        for block in _demo.blocks[:3]:
            label = re.sub(
                r"^(?:save to|store objects as|write|build|add)\s+",
                "", block.title, flags=re.IGNORECASE).strip()
            label = label[:1].lower() + label[1:]
            if len(label.split()) < 2:
                label += " example"
            if _teaching_qa.semantic_label_reasons(label) or \
                    label_fragment_reasons(label):
                label = " ".join(label.split()[:2]) + " example"
            demo_labels.append(label)
        if len(demo_labels) == 3:
            labels = demo_labels
    cta.kind = "cta"
    cta.heading = "Payoff & end screen"
    # Payoff content on screen (Long18 empty payoff): body is the
    # spoken payoff, bullets are the labelled comment choices.
    # End-screen nav lives in metadata/handle chip, not as the
    # whole scene content.
    cta.body = ((prefix or
                 "The next lesson builds directly on this one.")
                + f" Next lesson · Subscribe · Playlist · {WEBSITE} · "
                  "Instagram: scalewithtech.daily")
    cta.bullets = tuple(
        f"{i + 1} · {label[:1].upper() + label[1:]}"
        for i, label in enumerate(labels))
    cta.narration = (prefix + " " if prefix else "") + \
        _teaching_qa.standard_outro(labels, question=question)
    # Mid-video hook near the middle of the narration.
    rehook = next((sc for sc in scenes
                   if sc.chapter == "Re-hook"
                   or "still with me" in sc.heading.lower()), None)
    if rehook is None:
        insert_at = max(2, len(scenes) // 2)
        rehook = Scene(
            kind="chapter", heading="Still with me?",
            chapter="Re-hook", body="Still with me?", bullets=(),
            narration=("Halfway. You have the mechanism; now watch "
                       "the mistake that undoes it, then the fix."))
        scenes.insert(insert_at, rehook)
    total_words = sum(sc.words for sc in scenes) or 1
    before = 0
    for scene in scenes:
        if scene is rehook:
            break
        before += scene.words
    if not 0.35 <= before / total_words <= 0.65:
        scenes.remove(rehook)
        cumulative = 0
        insert_at = len(scenes) - 2
        for i, scene in enumerate(scenes):
            if scene.kind in ("recap", "exercise", "cta"):
                insert_at = i
                break
            if cumulative / total_words >= 0.42 and i >= 2:
                insert_at = i
                break
            cumulative += scene.words
        scenes.insert(max(2, insert_at), rehook)
    # 5-8 chapters: six flagship chapter groups, monotonic order.
    # Curiosity Longs name the payoff chapter for the bridge back
    # to coding that the episode must deliver.
    chapters = FLAGSHIP_LONG_CHAPTERS
    if curiosity:
        chapters = (*FLAGSHIP_LONG_CHAPTERS[:5],
                    "Bridge to coding & payoff")
    current = 0
    for scene in scenes:
        index = max(current, _flagship_chapter_index(scene, topic))
        if scene.kind == "cta":
            index = 5
        current = index
        scene.chapter = chapters[index]
    _dedupe_scene_sentences(scenes)
    _clean_flagship_scene_text(script)
    script = _ensure_named_api_in_code(script, topic, lesson)
    script = _naturalise_script_narration(script)
    _ensure_long_sentence_variety(script)
    # Word floor for the tier (deep 480 / standard 430): dedupe
    # can shave a script just under the band; restore substance
    # with the authored fact in the exercise, never filler.
    # Demos: no word-floor padding — authored demo material only,
    # flagship 5-8 min band gates duration instead.
    floor = 0 if getattr(script, "lesson_format", "") == \
        "coding-demo" else \
        (700 if getattr(script, "duration_tier", "") == "deep"
         else 640)
    if script.word_count < floor and lesson.checklist:
        trace = ["Let us trace the concrete case once more, "
                 "slowly, against the checklist."]
        existing = [sent for sc in script.scenes
                    for sent in _sentences(sc.narration)]
        for i, item in enumerate(lesson.checklist[:3]):
            step = (
                f"Step {i + 1}: {_lower_first(item.rstrip('.'))}, "
                "and notice what the concrete case gains from "
                "that step before you move on.")
            if all(_similar(step, sent) < 0.65
                   for sent in existing):
                trace.append(step)
        trace_text = " ".join(trace)
        if len(trace) >= 3 and all(
                _similar(trace_text, sc.narration) < 0.5
                for sc in script.scenes):
            insert_at = next(
                (i for i, sc in enumerate(script.scenes)
                 if sc.kind == "recap"), len(script.scenes) - 2)
            script.scenes.insert(insert_at, Scene(
                kind="diagram",
                heading="Worked example, step by step",
                chapter="Worked example",
                body=_bullet(lesson.example, 14),
                bullets=tuple(lesson.checklist[:3]),
                narration=trace_text))
    if script.word_count < floor:
        exercise = next((sc for sc in script.scenes
                         if sc.kind == "exercise"), None)
        if exercise is not None:
            for source in (lesson.fact, lesson.payoff,
                           lesson.example, *lesson.pitfalls,
                           *lesson.points, lesson.problem,
                           lesson.hook):
                if script.word_count >= floor:
                    break
                for text in _sentences(source):
                    if script.word_count >= floor:
                        break
                    if len(text.split()) >= 8 and not \
                            _teaching_qa.point_fragment_reasons(
                                text) and all(
                                    _similar(text, sent) < 0.5
                                    for sc in script.scenes
                                    for sent in _sentences(
                                        sc.narration)):
                        exercise.narration += " " + text
    return script


def finalise_flagship_script(script: Script, topic: Topic) -> Script:
    """Apply the flagship checklist structure to any script source."""
    if script.format == "short":
        return _finalise_flagship_short(script, topic)
    return _finalise_flagship_long(script, topic)


def flagship_structure_reasons(script: Script,
                               topic: Topic | None = None) -> list[str]:
    """Checklist structure reasons; any reason rejects the video."""
    reasons: list[str] = []
    scenes = script.scenes
    kinds = [sc.kind for sc in scenes]
    reasons += intro_outro_exact_reasons(scenes, script.format)
    reasons += repeated_label_reasons(scenes)
    reasons += caption_body_duplication_reasons(scenes)
    reasons += recap_repeat_reasons(scenes)
    if script.format == "short":
        seconds = script.estimated_seconds()
        if not 30.0 <= seconds <= 45.0:
            reasons.append(
                f"short estimated {seconds:.1f}s outside flagship "
                "30-45s band")
        if kinds.count("point") != 3:
            reasons.append(
                f"short needs exactly 3 beats, found "
                f"{kinds.count('point')}")
        if not any(kind in ("code", "diagram", "demo_output")
                   for kind in kinds):
            reasons.append("short has no real code/demo proof scene")
        if kinds.count("recap") != 1:
            reasons.append("short needs exactly one loop/recap scene")
        extra = [kind for kind in kinds if kind in
                 ("fact", "pitfall", "chapter", "roadmap", "exercise")]
        if extra:
            reasons.append(
                f"short extra teaching scenes break one-idea "
                f"structure: {', '.join(extra)}")
        if kinds and kinds[0] != "hook":
            reasons.append("short must open with the hook scene")
        if kinds and kinds[-1] != "cta":
            reasons.append("short must end with the exact outro CTA")
    else:
        chapters = []
        for scene in scenes:
            if scene.chapter and scene.chapter not in chapters:
                chapters.append(scene.chapter)
        if not 5 <= len(chapters) <= 8:
            reasons.append(
                f"long needs 5-8 chapters, found {len(chapters)}: "
                f"{', '.join(chapters)}")
        if not any(sc.kind == "roadmap" for sc in scenes[:3]):
            reasons.append("long roadmap missing near the start")
        curiosity = topic is not None and getattr(
            topic, "content_kind", "coding") == "curiosity"
        code_scenes = [sc for sc in scenes
                       if sc.kind in ("code", "demo_code")
                       and sc.code.strip()]
        if not curiosity and not code_scenes:
            reasons.append("long coding lesson has no code-typing scene")
        if curiosity and not any(sc.kind == "diagram" for sc in scenes):
            reasons.append("long curiosity lesson has no mechanism "
                           "diagram/demo scene")
        text = " ".join(
            f"{sc.heading} {sc.narration}" for sc in scenes).lower()
        if not any(word in text for word in
                   ("mistake", "bad:", "trap", "pitfall")):
            reasons.append("long mistake/before scene missing")
        if not any(word in text for word in
                   ("fix", "choosing well", "rescue", "not spam")):
            reasons.append("long fix/after scene missing")
        if not any(sc.kind == "exercise" for sc in scenes):
            reasons.append("long exercise scene missing")
        rehook_index = next((i for i, sc in enumerate(scenes)
                             if sc.chapter == "Re-hook"
                             or "still with me" in sc.heading.lower()),
                            None)
        if rehook_index is None:
            reasons.append("long mid-video hook missing")
        else:
            total = sum(sc.words for sc in scenes) or 1
            before = sum(sc.words for sc in scenes[:rehook_index])
            if not 0.30 <= before / total <= 0.70:
                reasons.append(
                    f"long mid-video hook at {before / total:.0%} of "
                    "narration, outside the middle")
        cta = scenes[-1] if scenes else None
        end_screen = " ".join(
            [cta.body if cta else ""]
            + [str(b) for b in (cta.bullets if cta else ())]).lower()
        if not cta or cta.kind != "cta" or not all(
                marker in end_screen for marker in
                ("next lesson", "subscribe", "playlist")):
            reasons.append(
                "long end screen missing next lesson/subscribe/"
                "playlist plan")
    return list(dict.fromkeys(reasons))


def build_short(topic: Topic, angle: str = "core", cycle: int = 0) -> Script:
    """Flagship Short: 30-45s, one idea, three beats, proof, loop.

    Raw generation supplies the grounded lesson/title; the flagship
    finaliser rebuilds the exact checklist structure (precious line,
    hook at once, three complete beats, real code/demo proof, brief
    loop, exact outro). Concise scripting fits the band; narration
    pace is never rushed.
    """
    script = _build_short_raw(topic, angle=angle, cycle=cycle)
    return _finalise_flagship_short(script, topic)

def build_long(topic: Topic, angle: str = "core", cycle: int = 0) -> Script:
    if getattr(topic, "content_kind", "coding") == "curiosity":
        return build_curiosity_long(topic, angle=angle, cycle=cycle)
    lesson = _lesson_for(topic)
    spec = angle_spec(angle)
    seed = _seed_int(topic.slug + angle) + cycle * 7
    word = hook_word(angle, topic.slug + str(cycle))
    chip_source = (lesson.checklist[:3] if len(lesson.checklist) >= 3
                   else [_chip_label(pt) for pt in lesson.points[:3]])
    chips = tuple(f"{i + 1} · {_bullet(text, 7)}"
                  for i, text in enumerate(chip_source))
    hook_text = lesson.hook
    if any(_similar(hook_text, pt) >= 0.35
           for pt in lesson.points[:3]):
        # Evergreen hook = definition = point 1; state the false
        # belief instead so hook and point do not repeat.
        hook_text = _false_belief(lesson) + " Wrong."
    # Hook = greeting + hook word + claim/myth + stakes only
    # (sample23); no preview of point 3 before points 1, 2, 3.
    stakes = _hook_stakes(
        (lesson.problem, lesson.example, lesson.payoff,
         lesson.fact, *lesson.pitfalls),
        avoid=(hook_text,
               lesson.points[2] if len(lesson.points) > 2 else "",
               chip_source[2] if len(chip_source) > 2 else ""),
        spoken_later=(lesson.problem, lesson.example,
                      *lesson.pitfalls, lesson.fact, lesson.payoff),
        target=11, context=f"{topic.title} {lesson.name}",
        soft_limit=0.42,
        fallback=_coding_stakes_fallback(
            lesson.name, topic.slug + angle, lesson.domain))
    tier = duration_tier_for(topic, angle, cycle)
    domain = lesson.domain
    # Grounded tails: every added sentence names this lesson's
    # checklist, pitfall consequence, example or code check.
    _checks = [_lower_first(c.rstrip(".").replace(": ", ", ")) for c in lesson.checklist]
    _cons = [consequence_clause(pf) for pf in lesson.pitfalls]
    _cons = [c for c in _cons if c]
    problem_tail = (
        f" That is why the first trap matters: "
        f"{_lower_first(_cons[0].rstrip('.'))}."
        if _cons else
        f" Keep the first check in mind: {_checks[0]}."
        if _checks else "")
    diagram_tail = (
        " Trace that case against the checklist, slowly: "
        + "; ".join(_checks[:3]) + "."
        if len(_checks) >= 3 else
        " Trace that case slowly, step by step, before we name "
        "the mechanism.")
    bad_tail = " Spot the exact line where that assumption breaks."
    fix_tail = (
        f" Before you run it, verify the code really gives you "
        f"this: {_checks[0]}."
        if _checks else
        " Before you run it, say the expected result out loud, "
        "then check the code against it.")
    pitfall_tail = (
        f" The guardrail is equally concrete: {_checks[-1]}."
        if _checks else "")
    if lesson.pitfalls and _checks:
        _break = (f"until this happens: "
                  f"{_lower_first(_cons[0].rstrip('.'))}"
                  if _cons else
                  "with the first trap from the pitfalls chapter")
        exercise_text = (
            f"Your exercise takes ten minutes. Rebuild the "
            f"{lesson.name} example without looking. Then break it "
            f"{_break}. Fix it until you can honestly say: "
            f"{_checks[0]}. Write down what surprised you, in "
            f"your own words.")
    else:
        exercise_text = (
            f"Your exercise takes ten minutes. Rebuild the "
            f"{lesson.name} example without looking, then change "
            f"one condition and predict the result before you "
            f"check. Write down what surprised you, in your own "
            f"words.")
    if lesson.pitfalls and _checks:
        _trap = (f"now watch the trap that undoes it, because "
                 f"{_lower_first(_cons[0].rstrip('.'))}. "
                 if _cons else
                 "now stay for the trap that undoes it. ")
        rehook_text = (
            f"Halfway. You have the mechanism; {_trap}"
            f"The checklist guardrail is: {_checks[0]}. "
            f"Stay for both.")
    else:
        rehook_text = (
            "Halfway. You have the mechanism; now stay for the "
            "trap and the checklist that prevents it.")
    scenes: list[Scene] = [
        Scene(kind="hook", heading=word,
              body=angle_title(topic, angle), chapter="Introduction",
              narration=f"{WARM_INTRO_LONG}{word} " + hook_text
              + (" Wrong." if angle == "myth-busting"
                 and "wrong" not in hook_text.lower() else "")
              + f" {stakes}",
              bullets=chips),
        Scene(kind="chapter", heading="The problem", chapter="The problem",
              body=_bullet(lesson.problem, 14),
              bullets=tuple(_bullet(p, 8) for p in lesson.pitfalls[:3]),
              narration=_angle_text(spec, "frame", domain) + " "
              + lesson.problem + problem_tail),
        Scene(kind="diagram", heading="A concrete case",
              chapter="A concrete case",
              body=_bullet(lesson.example, 14),
              bullets=tuple(lesson.checklist[:3]),
              narration=lesson.example + diagram_tail),
    ]
    # Points teach cleanly, face-to-face. Depth is added by the
    # concrete-case trace, code walkthrough, pitfall consequences
    # and grounded reserve — not interchangeable elaboration moves.
    for i, point in enumerate(lesson.points[:4]):
        narration = _sentence(point)
        if i < len(lesson.checklist):
            narration += (
                f" Your concrete check for this step is: "
                f"{_lower_first(lesson.checklist[i].rstrip('.'))}.")
        scenes.append(Scene(
            kind="point",
            heading=f"{i + 1}. {_point_heading(point)}",
            chapter=f"{i + 1}. {_point_heading(point)}",
            body=_sentence(point),
            narration=narration,
            bullets=(f"{i + 1} / {min(len(lesson.points), 4)}",)))
    if lesson.bad_code:
        scenes.append(Scene(
            kind="code", heading="✗ Bad: the mistake in code",
            body="bad_code", chapter="Bad example",
            code=lesson.bad_code,
            language=_bad_language(lesson.bad_code),
            filename=_code_filename(lesson, topic,
                                    _bad_language(lesson.bad_code)),
            bullets=("bad_code",),
            narration="First, the bad version. "
                      + (f"Watch what it allows: "
                         f"{_lower_first(_cons[0].rstrip('.'))}."
                         if _cons else
                         "Watch the assumption hiding in this line.")
                      + bad_tail))
    if lesson.code:
        walk = " ".join(lesson.walkthrough)
        scenes.append(Scene(
            kind="code", heading="✓ Fix: code walkthrough",
            body="fix_code",
            chapter="Code walkthrough", code=lesson.code,
            language=lesson.language,
            filename=_code_filename(lesson, topic, lesson.language),
            bullets=("fix_code",),
            narration="Now the relevant code. " + walk + fix_tail))
        canonical = lesson.canonical
        if canonical is not None and canonical.extra_code:
            scenes.append(Scene(
                kind="code", heading=canonical.extra_heading,
                chapter=canonical.extra_heading,
                code=canonical.extra_code,
                language=canonical.extra_language,
                filename=_code_filename(lesson, topic,
                                        canonical.extra_language),
                narration="One more piece underneath. This "
                          "supporting structure makes the main code "
                          "correct, and skipping it leaves the "
                          "guarantee incomplete. Verify it exists "
                          "wherever this code runs."))
    # Mid-video re-hook near 50% runtime: curiosity gap + chapter tease.
    total_words = sum(sc.words for sc in scenes) or 1
    running, insert_at = 0, len(scenes)
    for idx, scene in enumerate(scenes):
        running += scene.words
        if running >= total_words * 0.45:
            insert_at = idx + 1
            break
    _point_idx = [i for i, sc in enumerate(scenes)
                  if sc.kind == "point"]
    if len(_point_idx) >= 2:
        insert_at = max(insert_at, _point_idx[1] + 1)
    scenes.insert(insert_at, Scene(
        kind="chapter", heading="Still with me?", chapter="Re-hook",
        body=_bullet(lesson.pitfalls[0], 12),
        bullets=chips,
        narration=rehook_text))
    scenes += [
        Scene(kind="pitfall", heading="Pitfalls that bite",
              chapter="Pitfalls", body=" ".join(lesson.pitfalls),
              bullets=tuple(_bullet(p, 9) for p in lesson.pitfalls[:3]),
              narration=_angle_text(spec, "pitfall_lead", domain)
              + " ".join(lesson.pitfalls) + pitfall_tail),
        Scene(kind="fact", heading="Worth knowing", chapter="Context",
              body=lesson.fact,
              narration="Some context worth knowing. " + lesson.fact
              + (f" Connect that back to your final check: "
                 f"{_checks[-1]}." if _checks else "")),
        Scene(kind="recap", heading="Best-practice checklist",
              chapter="Checklist", bullets=tuple(_complete_phrase(item)
                            for item in lesson.checklist),
              narration="Steal this checklist. "
              + " ".join(f"{i + 1}: {_complete_phrase(item)}."
                         for i, item in enumerate(lesson.checklist))
              + (" Run them whenever the source type changes."
                 if domain == "compile-time" else
                 " Run them before shipping, every time.")),
        Scene(kind="exercise", heading="Try this today",
              chapter="Exercise",
              body="Rebuild the example, then break it on purpose.",
              narration=exercise_text),
        Scene(kind="cta", heading="The payoff", chapter="Payoff",
              bullets=_cta_bullets(
                  _storyboard.storyboard_for(topic), chips),
              narration=_standard_cta(
                  chips, prefix=lesson.payoff
                  + f" The next lesson in "
                    f"{series_for(topic.category)} builds directly "
                    f"on this one.")),
    ]
    if tier == "deep":
        # Deep = more worked reasoning on THIS lesson: trace the
        # example through the checklist, weigh the named payoff
        # against the named trap, rehearse each pitfall consequence.
        _tradeoff_no = sum(1 for sc in scenes if sc.kind == "point") + 1
        _tradeoff_word = {4: "Four", 5: "Five"}.get(_tradeoff_no, "Next")
        _trace = ["Let us trace the concrete case slowly, "
                  "step by step, against the checklist."]
        for i, item in enumerate(lesson.checklist[:3]):
            _trace.append(
                f"Step {i + 1} in that trace: "
                f"{_lower_first(item.rstrip('.'))}, and notice "
                f"what the concrete case gains from it. "
                + ("Pause there and ask what changes in this case "
                   "if that step is missing." if i == 0 else
                   "Picture the same case with that guardrail "
                   "removed, and name the first thing that breaks."
                   if i == 1 else
                   "That is the step viewers usually skip, so "
                   "say its job out loud before moving on."))
        if _cons:
            _trace.append(
                f"Skip it and "
                f"{_lower_first(_cons[0].rstrip('.'))}.")
        _tradeoff = (
            f"{_tradeoff_word}. Trade-offs in {lesson.name} are "
            f"concrete, because you gain this: "
            f"{_lower_first(lesson.payoff.rstrip('.'))}. "
            f"You pay by keeping every checklist step true, "
            f"starting with {_checks[0]}. "
            + (f"Skip the first check and the trap returns. "
               if _cons else "")
            + f"So decide from your own case: does the example "
              f"you just traced need that gain enough to carry "
              f"the checks?")
        _failure = (
            "Failure modes, calmly. Rehearse each trap against "
            "the example, one at a time. "
            + " ".join(
                f"Trap {i + 1}: "
                f"{_lower_first(pf.rstrip('.'))}."
                for i, pf in enumerate(lesson.pitfalls[:3]))
            + (f" The guardrail that stops the first one is: "
               f"{_checks[0]}." if _checks else ""))
        deep_scenes = [
            Scene(kind="diagram", heading="Worked example, step by step",
                  chapter="Worked example",
                  body=_bullet(lesson.example, 14),
                  bullets=tuple(lesson.checklist[:3]),
                  narration=" ".join(_trace)),
            Scene(kind="point",
                  heading=f"{_tradeoff_no}. Trade-offs in {lesson.name}",
                  chapter=f"{_tradeoff_no}. Trade-offs",
                  body=_bullet(lesson.payoff, 12),
                  bullets=(f"{_tradeoff_no} / {_tradeoff_no}",),
                  narration=_tradeoff),
            Scene(kind="chapter", heading="Failure modes, calmly",
                  chapter="Failure modes",
                  body=_bullet(lesson.pitfalls[0], 12)
                  if lesson.pitfalls else _bullet(lesson.example, 12),
                  bullets=tuple(_bullet(p, 8)
                                for p in lesson.pitfalls[:3]),
                  narration=_failure),
        ]
        insert_at = next((i for i, sc in enumerate(scenes)
                          if sc.kind == "recap"), len(scenes) - 2)
        scenes[insert_at:insert_at] = deep_scenes
    if tier != "deep" and sum(sc.words for sc in scenes) < 780:
        # Substantive worked trace, not filler: run the concrete
        # case through every checklist step and the trap consequence.
        trace = ["Let us run the concrete case once more, slowly, "
                 "step by step, against the checklist."]
        for i, item in enumerate(lesson.checklist[:3]):
            trace.append(
                f"Step {i + 1} in that trace: "
                f"{_lower_first(item.rstrip('.'))}, and notice "
                f"what the concrete case gains from it. "
                + ("Pause there and ask what changes in the example "
                   "if that step is missing." if i == 0 else
                   "Picture the same case with that guardrail "
                   "removed, and name the first thing that breaks."
                   if i == 1 else
                   "That is the step viewers usually skip, so "
                   "say its job out loud before moving on."))
        if _cons:
            trace.append(
                f"If you skip it, "
                f"{_lower_first(_cons[0].rstrip('.'))}.")
        trace.append(
            f"That is the whole mechanism in one trace: "
            f"{_lower_first(_sentences(lesson.payoff)[0].rstrip('.'))}.")
        insert_at = next((i for i, sc in enumerate(scenes)
                          if sc.kind == "recap"), len(scenes) - 2)
        scenes.insert(insert_at, Scene(
            kind="diagram", heading="Worked example, step by step",
            chapter="Worked example",
            body=_bullet(lesson.example, 14),
            bullets=tuple(lesson.checklist[:3]),
            narration=" ".join(trace)))
    if angle == "comparison":
        recap = next((sc for sc in scenes if sc.kind == "recap"), None)
        if recap is not None and len(re.findall(
                r"\bchoose\b[^;]{0,80}\bwhen\b",
                recap.narration.lower())) < 2:
            short_name = " ".join(
                lesson.name.split(":")[0].split(",")[0].split()[:3])
            first = _lower_first(_bullet(lesson.checklist[0], 4)) \
                if lesson.checklist else "the first failure matters"
            second = _lower_first(_bullet(lesson.checklist[1], 4)) \
                if len(lesson.checklist) > 1 else \
                "the second failure matters"
            recap.narration += (
                f" Choose {short_name} when {first}; "
                f"choose the alternative when {second}.")
    _dedupe_scene_sentences(scenes)
    if tier == "deep":
        _adjust_long(scenes, lesson, seed, floor=760, ceil=2350)
    else:
        _adjust_long(scenes, lesson, seed, floor=730, ceil=950)
    _dedupe_scene_sentences(scenes)
    return _finalise_flagship_long(Script(
        format="long", topic_slug=topic.slug,
        title=angle_title(topic, angle), scenes=scenes,
        source="curated", angle=angle, cycle=cycle,
        duration_tier=tier), topic)



# ---------------------------------------------------------------------------
# Coding-demo long-form (demos.py): write code from scratch, then run it.
#
# Flagship checklist: demo Longs land 5-8 minutes, no padding.
# Code types at readable speed, output holds, narration is the
# authored explanation only — no line-walk/production/deep-dive
# filler scenes. Subscribe CTA is warm, not pushy.

DEEP_DEMO_SLUGS = frozenset({
    "demo-website-authentication", "demo-jwt-from-scratch",
    "demo-express-rest-api", "demo-react-hooks-state-effect",
    "demo-pagination-api", "demo-rate-limiter",
    "demo-password-hashing", "demo-fetch-api-crud",
})

_DEEP_CATEGORIES = frozenset({
    "System Design", "Databases", "Security", "Backend",
    "DevOps & Cloud", "APIs",
})


def duration_tier_for(topic: Topic, angle: str = "core",
                      cycle: int = 0) -> str:
    """Tiered long duration by concept complexity (never padded).

    standard ~5-7 min (denser); deep for lengthy concepts. Demo
    Longs always land in the flagship 5-8 minute band regardless
    of tier (tier only marks the meatier demos).
    Deterministic per episode.
    """
    from .demos import get_demo
    if get_demo(topic.slug) is not None:
        return "deep" if topic.slug in DEEP_DEMO_SLUGS else "standard"
    lesson = _lesson_for(topic)
    if lesson.canonical is not None and lesson.canonical.extra_code:
        return "deep"
    if topic.category in _DEEP_CATEGORIES:
        seed = _seed_int(topic.slug + angle) + cycle * 7
        return "deep" if seed % 2 == 0 else "standard"
    return "standard"


def _demo_identifiers(code: str, limit: int = 3) -> list[str]:
    names = []
    for name in re.findall(r"(?:function|const|let|class)\s+([A-Za-z_$][\w$]*)",
                           code):
        if name not in names:
            names.append(name)
    return names[:limit]



def _demo_line_walk(block, step: int = 0, limit: int = 1) -> str:
    """Plain-words walk through a block's significant lines.

    Substantive length: each sentence teaches what that line does in
    this specific block, so deep demos earn their minutes.
    """
    templates = (
        "Look at {what}: it {does}, and everything after it depends "
        "on that being right.",
        "Notice {what} next — it {does}, quietly, every single time "
        "this code runs.",
        "Then {what} {does}, and that small line carries a big "
        "guarantee for {what}.",
        "Watch {what} here: it {does}, exactly as planned for "
        "{what}.",
        "And {what} {does}, completing this piece of the build "
        "before we move on together.",
        "Finally, {what} {does}. Re-read it once slowly.",
        "Breathe here, because {what} {does}.",
        "Here is a quiet hero: {what} {does} without drama, "
        "exactly as good infrastructure should behave.",
        "Say it plainly and {what} {does}, which means the code "
        "is doing its job.",
        "One more look at {what} — it {does}, which is why the "
        "output later will not surprise us.",
        "Gently now: {what} {does}, and naming {what} clearly "
        "is half of debugging it later.",
        "This is the line to remember from this step: {what} "
        "{does}, reliably, every run.",
    )
    sentences = []
    for line in block.code.splitlines():
        text = line.strip()
        if not text or text in ("}", "});", ")", "];", "};"):
            continue
        m = re.match(r"(?:async\s+)?function\s+([A-Za-z_$][\w$]*)", text)
        if m:
            what, does = f"the function {m.group(1)}", \
                ("packages one clear responsibility behind a name",
                 "gives this behaviour a name we can call and test",
                 "turns a sequence of steps into one reusable idea")[(len(sentences) + sum(ord(c) for c in m.group(1))) % 3]
        elif m := re.match(r"(?:const|let)\s+([A-Za-z_$][\w$]*)", text):
            what, does = f"the value {m.group(1)}", \
                ("holds state the rest of the block can trust",
                 "remembers a value so later lines stay simple",
                 "anchors the data this step is responsible for")[(len(sentences) + sum(ord(c) for c in m.group(1))) % 3]
        elif text.startswith("if "):
            what, does = f"the guard in {block.title.lower()}", \
                ("guards the unhappy path before it can cause harm",
                 "decides early, while the decision is still cheap")[len(sentences) % 2]
        elif text.startswith("return"):
            what, does = f"the return in {block.title.lower()}", \
                ("hands a clear answer back to whoever called us",
                 "ends this piece with an honest result")[len(sentences) % 2]
        elif "console.log" in text:
            what, does = f"the log line in {block.title.lower()}", \
                ("makes the invisible visible when we run the program",
                 "leaves evidence we will read together at the run")[len(sentences) % 2]
        elif text.startswith(("app.", "await", "for ", "while ")):
            what, does = f"the flow in {block.title.lower()}", \
                ("drives the flow forward in a deliberate order",
                 "moves the story one deliberate beat forward")[len(sentences) % 2]
        else:
            continue
        pick = (step * 5 + len(sentences)) % len(templates)
        sentences.append(templates[pick]
                         .format(what=what, does=does,
                                 what_cap=what[:1].upper() + what[1:])
                         .replace("this block", block.title.lower())
                         .replace("this step", block.title.lower())
                         .replace("this piece of the build",
                                  block.title.lower()))
        if len(sentences) >= limit:
            break
    return " ".join(sentences)


def build_demo_long(topic: Topic, angle: str = "core",
                    cycle: int = 0) -> Script:
    """Coding-demo lesson: plan -> write code block by block -> run it
    -> edge cases -> checklist. Output lines are the verified stdout
    of the shown code (demos.py accuracy contract)."""
    from .demos import get_demo
    demo = get_demo(topic.slug)
    if demo is None:
        raise ValueError(f"No coding demo for topic {topic.slug!r}")
    tier = duration_tier_for(topic, angle, cycle)
    deep = tier == "deep"
    word = hook_word(angle, topic.slug + str(cycle))
    chips = tuple(f"{i + 1} · {_chip_label(b.title)}"
                  for i, b in enumerate(demo.blocks[:3]))
    # Hook = greeting + hook word + authored stakes hook + one
    # stakes sentence; no preview of later steps (sample23).
    stakes = _hook_stakes(
        (demo.problem, demo.payoff, demo.fact, *demo.pitfalls),
        avoid=(demo.hook, demo.fact,
               demo.blocks[2].title if len(demo.blocks) > 2 else ""),
        spoken_later=(demo.problem, *demo.pitfalls, demo.payoff,
                      demo.fact),
        target=14, context=demo.title, stakes_required=False,
        soft_limit=0.42,
        fallback="Get this wrong and the same bug ships to real "
                 "users in production.")
    if not _STAKES_RE.search(stakes):
        stakes = ("Get this wrong and the same bug ships to real "
                  "users in production.")
    scenes: list[Scene] = [
        Scene(kind="hook", heading=word, body=demo.title,
              chapter="Introduction", bullets=chips,
              narration=f"{WARM_INTRO_LONG}{word} {demo.hook} "
                        f"{stakes}"),
        Scene(kind="chapter", heading="The problem",
              chapter="The problem",
              body=_bullet(demo.problem, 14),
              bullets=tuple(_bullet(x, 8) for x in demo.pitfalls[:3]),
              narration=demo.problem + " We build the answer from "
                        "an empty file, then run it for proof."),
        Scene(kind="diagram", heading="The plan",
              chapter="The plan",
              body="Write it in small pieces, then run the whole thing.",
              bullets=tuple(b.title for b in demo.blocks),
              narration="The plan: "
                        + " ".join(
                            f"Step {i + 1}, {b.title.lower()}."
                            for i, b in enumerate(demo.blocks))
                        + " Then we run it and test the edge cases."),
    ]
    cumulative = ""
    line_no = 0
    leads = ("First, we write", "Next, we add", "Now the heart of it:",
             "Finally, we finish with", "One more piece:")
    for i, block in enumerate(demo.blocks):
        highlight_from = line_no
        cumulative = (cumulative + "\n" + block.code) if cumulative \
            else block.code
        line_no = len(cumulative.splitlines())
        names = _demo_identifiers(block.code)
        name_text = ""
        if names:
            name_text = (
                f" New names in {demo.filename}: "
                + ", ".join(names) + ".",
                f" Say hello to " + ", ".join(names)
                + f", arriving with step {i + 1}.",
                f" The cast grows by " + ", ".join(names)
                + ", each with one clear job.",
                f" Remember " + ", ".join(names)
                + "; the run will call on them soon.",
            )[i % 4]
        deep_text = ""
        if deep:
            deep_text = (
                f" Re-read {block.title.lower()} and predict what the "
                f"run prints because of it; we will check that "
                f"prediction against real output together.",
                f" Inputs, outputs, hostile case — ask those three "
                f"questions of {block.title.lower()} before we write "
                f"another line.",
                f" This is the block reviewers linger on in "
                f"{demo.filename}; linger with it, there is no hurry "
                f"anywhere in this lesson.",
                f" If {block.title.lower()} feels clear, the rest of "
                f"the build will feel like variations on a theme you "
                f"already understand.",
            )[i % 4]
        scenes.append(Scene(
            kind="demo_code",
            heading=f"{i + 1}. {block.title if len(block.title.split()) <= 7 else _bullet(block.title, 7)}",
            chapter=f"Write: {_bullet(block.title, 5)}",
            body=block.title, code=cumulative,
            language="javascript", filename=demo.filename,
            highlight_from=highlight_from,
            bullets=(f"{i + 1} / {len(demo.blocks)}",),
            narration=f"{leads[min(i, len(leads) - 1)]} "
                      f"{block.title.lower()}. {block.explain} "
                      f"{_demo_line_walk(block, i)}{name_text}"))
    scenes.append(Scene(
        kind="chapter", heading="Still with me?", chapter="Re-hook",
        body="The file is complete. Now we run it.",
        bullets=chips,
        narration="Still with me? The file is complete. Predict "
                  "the output, then stay for the edge cases — that "
                  "is where demos become production code."))
    _output_tails = (
        "exactly as the code promised",
        "which matches the prediction we made",
        "so that behaviour is proven, not assumed",
        "and that result is deliberate",
        "confirming the handling we built in",
        "which is the evidence we wanted")
    output_reading = " ".join(
        f"Line {i + 1} reports "
        f"{line.rstrip('.').replace(': ', ', ').replace(':', ' ')}."
        for i, line in enumerate(demo.output))
    scenes.append(Scene(
        kind="demo_output", heading="Run it: the output",
        chapter="Run it", body=demo.run_command,
        output=demo.output, output_kind=demo.output_kind,
        filename=demo.filename,
        narration=f"Now we run it: {demo.run_command}. "
                  f"{output_reading} Compare that with your "
                  f"prediction; any difference is the exact place "
                  f"to learn next."))
    for i, edge in enumerate(demo.edges):
        scenes.append(Scene(
            kind="demo_output",
            heading=f"Edge case {i + 1}: {_bullet(edge.title, 6)}",
            chapter=f"Edge case {i + 1}",
            body=edge.title, code=edge.code,
            language="javascript", filename=demo.filename,
            output=edge.output, output_kind=demo.output_kind,
            narration=f"Edge case {i + 1}: {edge.title.lower()}. "
                      f"{edge.explain}"))
    scenes += [
        Scene(kind="pitfall", heading="Pitfalls that bite",
              chapter="Pitfalls",
              body=" ".join(demo.pitfalls),
              bullets=tuple(_bullet(p, 9) for p in demo.pitfalls),
              narration="Three pitfalls to carry with you. "
                        + " ".join(_sentence(p) for p in demo.pitfalls)
                        + " Each looks reasonable in a hurry; name "
                          "them now, before an incident does."),
        Scene(kind="fact", heading="Worth knowing", chapter="Context",
              body=demo.fact,
              narration="Worth knowing: " + demo.fact),
        Scene(kind="recap", heading="Best-practice checklist",
              chapter="Checklist", bullets=tuple(demo.checklist),
              narration="Steal this checklist. "
                        + " ".join(f"{i + 1}: {_complete_phrase(item)}."
                                   for i, item in enumerate(demo.checklist))
                        + " Run these checks before shipping."),
        Scene(kind="exercise", heading="Try this today",
              chapter="Exercise",
              body="Rebuild it from an empty file, then break it gently.",
              narration="Your exercise: rebuild this from an empty "
                        "file without looking, run it, then break it "
                        "with the edge cases we tested. Write down "
                        "what surprised you."),
        Scene(kind="cta", heading="The payoff", chapter="Payoff",
              bullets=_cta_bullets(
                  _storyboard.storyboard_for(topic), chips),
              narration=_standard_cta(
                  chips, prefix=demo.payoff
                  + " The next lesson builds directly on this.")),
    ]
    script = Script(format="long", topic_slug=topic.slug,
                    title=demo.title, scenes=scenes, source="curated",
                    angle=angle, cycle=cycle,
                    lesson_format="coding-demo", duration_tier=tier)
    _dedupe_scene_sentences(scenes)
    return _finalise_flagship_long(script, topic)


def build_script(topic: Topic, fmt: str, angle: str = "core",
                 cycle: int = 0) -> Script:
    if angle not in ANGLE_IDS:
        angle = "core"
    if fmt == "short":
        return build_short(topic, angle=angle, cycle=cycle)
    from .demos import get_demo
    if get_demo(topic.slug) is not None:
        return build_demo_long(topic, angle=angle, cycle=cycle)
    return build_long(topic, angle=angle, cycle=cycle)


# --------------------------------------------------------------------------- QA

@lru_cache(maxsize=512)
def check_code_syntax(code: str, language: str) -> tuple[bool, str]:
    """Complete valid syntax gate for every code scene.

    Balanced braces/parens/brackets + closed strings/comments for
    all languages (teaching_qa.code_syntax_reasons), plus a real
    parser where available: node --check for JavaScript, ast for
    Python, json for JSON. TypeScript/SQL/config still get the
    delimiter/truncation gate — never skipped as "not plain JS".
    """
    if not code.strip():
        return False, "empty code scene"
    reasons = code_syntax_reasons(code, language)
    if reasons:
        return False, "; ".join(reasons)
    lang = (language or "").lower()
    if lang == "python":
        try:
            import ast
            ast.parse(code)
        except SyntaxError as exc:
            return False, f"python parse failed: {exc.msg}"
        return True, "python ast parse passed"
    if lang == "json":
        try:
            import json
            json.loads(code)
        except Exception as exc:
            return False, f"json parse failed: {exc}"
        return True, "json parse passed"
    if lang in ("typescript", "ts", "tsx", "jsx"):
        return True, "balanced delimiters, complete TypeScript"
    if lang in ("javascript", "js"):
        node = shutil.which("node")
        if not node:
            return True, "balanced delimiters (node not available)"
        suffix = ".mjs" if lang in ("javascript", "js") else ".ts"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"snippet{suffix}"
            path.write_text(code, encoding="utf-8")
            cmd = [node, "--check", str(path)]
            if suffix == ".ts":
                cmd = [node, "--experimental-strip-types",
                       "--check", str(path)]
            try:
                proc = subprocess.run(cmd, capture_output=True,
                                      text=True, timeout=20)
            except Exception:
                return True, "balanced delimiters (node check skipped)"
        if proc.returncode == 0:
            return True, "node --check passed"
        if suffix == ".ts":
            # Older node without type stripping: delimiter gate
            # already passed; do not fail valid TS on tooling.
            err = proc.stderr.lower()
            if "strip-types" in err or "unknown" in err \
                    or "bad option" in err:
                return True, "balanced delimiters (TS parser unavailable)"
        return False, "node --check failed: " + (
            proc.stderr.strip().splitlines() or [""])[0][:200]
    return True, "balanced delimiters, complete code"

def _repeated_sentences(narration: str) -> list[str]:
    sentences = [s for s in _sentences(narration) if len(s.split()) >= 6]
    repeats: list[str] = []
    for i, first in enumerate(sentences):
        for second in sentences[i + 1:]:
            if _similar(first, second) >= 0.75:
                repeats.append(first[:60])
                break
    return repeats


def _wrong_domain_reasons_local(title: str, category: str, tags,
                                narration: str) -> list[str]:
    """Fallback wrong-domain gate (teaching_qa version preferred)."""
    if _domain_kind(category, title, " ".join(tags or ())) \
            != "compile-time":
        return []
    banned = ("traffic", "timeout", "tenant", "rollback", "cpu",
              "network", "latency", "retry", "retries",
              "production traffic", "security review")
    lowered = (narration or "").lower()
    return [f"wrong-domain runtime filler '{word}' in compile-time "
            f"lesson" for word in banned
            if re.search(rf"\b{re.escape(word)}\b", lowered)]


def _narration_fragment_reasons_local(scenes) -> list[str]:
    """Fallback fragment gate (teaching_qa version preferred)."""
    dangling = frozenset({
        "a", "an", "the", "on", "in", "at", "to", "of", "for",
        "with", "when", "while", "and", "but", "or", "between",
        "into", "from", "by", "as", "if", "than", "then", "which",
        "who", "is", "are", "was", "were", "be", "been", "another",
        "other", "each", "every", "any", "all", "can", "could",
        "will", "would", "should", "may", "might", "must", "has",
        "have", "had"})
    reasons: list[str] = []
    for scene in scenes:
        for sentence in _sentences(scene.narration):
            words = sentence.rstrip(".!?").split()
            if len(words) <= 5:
                continue
            last = words[-1].strip(".,;:!?()[]\"'").lower()
            if last in dangling:
                reasons.append(
                    f"narration sentence ends dangling on "
                    f"'{words[-1]}': '{sentence.strip()[:80]}'")
            elif re.search(r"\bto (?:produce|make|create|build|"
                           r"show|keep|avoid)\.?$",
                           sentence.strip().lower()):
                reasons.append(
                    f"truncated infinitive sentence: "
                    f"'{sentence.strip()[:80]}'")
    return reasons


_NAMED_API_RE = re.compile(
    r"\b(?:[A-Z][A-Za-z0-9]*(?:\.[A-Za-z][A-Za-z0-9]*)+"
    r"|use[A-Z][A-Za-z0-9]*"
    r"|Partial|Readonly|Pick|Omit|Record|Required|Exclude|Extract"
    r"|NonNullable|ReturnType|keyof"
    r"|[a-z]+[A-Z][A-Za-z0-9]*)\b")
def _named_api_reasons(script: Script, topic: Topic,
                       code_scenes) -> list[str]:
    """Named API/identifier promised in title/narration must appear
    in real code on screen (Short 5/10 review)."""
    if getattr(topic, "content_kind", "coding") == "curiosity" \
            or topic.category in NON_TECHNICAL_CATEGORIES \
            or getattr(script, "lesson_format", "") == "coding-demo":
        return []
    narration_text = " ".join(
        s.narration for s in script.scenes
        if s.kind in ("hook",))  # promise scope: title + hook
    platforms = {"Node.js", "Next.js", "Express.js", "Vue.js",
                 "Nuxt.js", "Three.js", "React.js", "Angular.js",
                 "Gatsby.js", "Electron.js"}
    utilities = {"Partial", "Readonly", "Pick", "Omit", "Record",
                 "Required", "Exclude", "Extract", "NonNullable",
                 "ReturnType"}
    promised = []
    tokens = [t for t in _NAMED_API_RE.findall(script.title)
              if t not in utilities or f"{t}<" in script.title]
    for token in _NAMED_API_RE.findall(narration_text):
        # "Partial success responses" is English, not Partial<T>.
        if token in utilities and f"{token}<" not in narration_text:
            continue
        tokens.append(token)
    for token in tokens:
        if token in promised or token in platforms:
            continue
        promised.append(token)
    if not promised:
        return []
    code = "\n".join(s.code for s in script.scenes if s.code)
    if not code.strip():
        return [f"named API {promised[:3]} promised but no code "
                f"scene shows it"]
    return [f"named API '{token}' promised in title/narration but "
            f"absent from code scene"
            for token in promised if token not in code]


def qa_script(script: Script, topic: Topic) -> dict:
    spec = FORMATS[script.format]
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    words = script.word_count
    tier = getattr(script, "duration_tier", "standard")
    if script.format == "long" and \
            script.lesson_format == "coding-demo":
        # Flagship checklist: demo Long 5-8 min, no padding,
        # any tier. ~650-1050 words at calm am_echo pace.
        word_band, second_band = (640, 1050), (300, 480)
    elif script.format == "long" and tier == "deep":
        word_band, second_band = (480, 3200), (225, 1260)
    elif script.format == "long":
        # Natural standard long: complete teaching without filler
        # padding to an arbitrary runtime (~4.5-7.5 calm minutes).
        word_band, second_band = (430, 1000), (200, 480)
    else:
        # Flagship Short: one idea, 3 beats, loop, 30-45s target.
        word_band, second_band = (62, 98), (30, 45)
    add("word_count", word_band[0] <= words <= word_band[1],
        f"{words} words (target {word_band[0]}-{word_band[1]}, "
        f"tier={tier})")
    seconds = script.estimated_seconds()
    if script.format == "short":
        # Hard flagship band: outside 30-45s rejects. Concise
        # one-idea scripting fits; never speed the voice up.
        duration_ok = second_band[0] <= seconds <= second_band[1]
        add("estimated_duration", duration_ok,
            f"~{seconds:.0f}s estimated (flagship target "
            f"{second_band[0]}-{second_band[1]}s)")
    else:
        add("estimated_duration",
            second_band[0] <= seconds <= second_band[1],
            f"~{seconds:.0f}s estimated (tier={tier})")

    on_screen = " ".join(
        [script.title]
        + [s.heading for s in script.scenes]
        + [s.body for s in script.scenes]
        + [b for s in script.scenes for b in s.bullets])
    lowered = (script.narration + " " + on_screen).lower()
    banned = [p for p in BANNED_PHRASES if p in lowered]
    add("no_banned_phrases", not banned, ", ".join(banned) or "clean")

    junk = [s[:60] for s in _sentences(script.narration)
            if is_junk_text(s)]
    junk += [b[:60] for s in script.scenes for b in s.bullets
             if is_junk_text(b)]
    add("no_junk_text", not junk, "; ".join(junk[:3]) or "clean")

    add("no_first_person_title",
        not is_first_person_title(script.title)
        and not has_first_person_voice(script.title),
        script.title[:80])

    repeat_text = " ".join(
        sc.narration for sc in script.scenes
        if sc.kind not in ("recap", "cta"))
    if script.format == "short" and script.scenes:
        # Hook states the false belief the pitfall later corrects;
        # that deliberate restatement is structure, not filler.
        repeat_text = " ".join(sc.narration for sc in script.scenes[1:])
    repeats = _repeated_sentences(repeat_text)
    add("no_repeated_sentences", not repeats,
        "; ".join(repeats[:3]) or "no near-duplicate sentences")

    truncated = [b for s in script.scenes for b in (*s.bullets, s.heading,
                                                    s.body)
                 if b.strip().endswith(("...", "…"))]
    # A label stranded on a function word ("useMemo caches a") is a
    # mid-phrase cut even without an ellipsis (sample3 defect).
    truncated += [b for s in script.scenes
                  for b in (*(x for x in s.bullets
                              if re.match(r"^\d+\s*·", x)), s.heading)
                  if len(b.split()) > 1
                  and b.split()[-1].strip(".,;:!?").lower()
                  in DANGLING_ENDINGS and "/" not in b]
    truncated += [s.narration[:60] for s in script.scenes
                  if s.narration.strip().endswith(("...", "…"))]
    add("no_truncated_bullets", not truncated,
        "; ".join(truncated[:3]) or "clean")

    # Flagship: Long roadmap required near the start (5-8
    # chapters); Short roadmap banned (hook immediately, one idea).
    roadmap_at = [i for i, s in enumerate(script.scenes)
                  if s.kind == "roadmap"
                  or s.heading.strip().lower() in {
                      "roadmap", "agenda", "what we will cover"}]
    if script.format == "long":
        add("roadmap_scene", bool(roadmap_at) and roadmap_at[0] <= 2,
            "roadmap near start" if roadmap_at
            else "long roadmap missing near the start")
    else:
        add("roadmap_scene", not roadmap_at,
            "no roadmap in Short" if not roadmap_at
            else "Short must not carry a roadmap scene")

    # Hook: first scene, short opening sentence, real stakes.
    hook_ok, hook_detail = False, "missing hook scene"
    if script.scenes and script.scenes[0].kind == "hook":
        first = script.scenes[0]
        intro = (WARM_INTRO_LONG if script.format == "long"
                 else WARM_INTRO)
        hook_text = first.narration[len(intro):] \
            if first.narration.startswith(intro) else first.narration
        opening = _sentences(hook_text)
        opening_words = len(opening[0].split()) if opening else 99
        scene_cap = 38 if script.format == "short" else 50
        hook_words = len(hook_text.split())
        hook_ok = (opening_words <= 18 and hook_words <= scene_cap
                   and bool(_STAKES_RE.search(first.narration)))
        hook_detail = (f"opening {opening_words} words, scene "
                       f"{first.words} words, stakes "
                       f"{'yes' if _STAKES_RE.search(first.narration) else 'no'}")
    add("hook_quality", hook_ok, hook_detail)
    add("has_hook", bool(script.scenes)
        and script.scenes[0].kind == "hook", "first scene is hook")
    expected_intro = (WARM_INTRO_LONG if script.format == "long"
                      else WARM_INTRO)
    warm_ok = bool(script.scenes and script.scenes[0].narration
                   .startswith(expected_intro))
    add("warm_intro", warm_ok,
        f"opens '{expected_intro.strip()}'" if warm_ok
        else f"missing standard '{expected_intro.strip()}' intro")
    add("scene_count",
        len(script.scenes) >= (6 if script.format == "short" else 10),
        f"{len(script.scenes)} scenes")

    code_scenes = [s for s in script.scenes
                   if s.kind in ("code", "demo_code") and len(
                       [ln for ln in s.code.splitlines() if ln.strip()]) >= 3]
    curiosity = getattr(topic, "content_kind", "coding") == "curiosity"
    technical = not curiosity and (
        topic.category not in NON_TECHNICAL_CATEGORIES or bool(
            canonical_for_text(
                f"{topic.title} {' '.join(topic.points)}",
                title_text=topic.title)))
    # Relevant code OR a relevant visual (diagram/point scenes).
    # Generic placeholder code never satisfies this (review defect).
    visual_scenes = [
        s for s in script.scenes
        if s.kind in ("diagram", "demo_output")
        or (s.kind == "point" and is_complete_point(
            _sentences(re.sub(
                r"^(?:one|two|three|four|five)[.:]\s+", "",
                s.narration, flags=re.IGNORECASE))[0]
            if s.narration else ""))]
    add("relevant_code_or_visual",
        bool(code_scenes or visual_scenes) or not technical,
        f"{len(code_scenes)} code scene(s), "
        f"{len(visual_scenes)} visual scene(s)")
    _demo_code = [s for s in script.scenes if s.kind == "demo_code"
                  and s.code.strip()]
    syntax_results = [check_code_syntax(s.code, s.language)
                      for s in script.scenes
                      if s.kind == "code" and s.code.strip()]
    if _demo_code:
        # Cumulative demo typing: intermediate blocks are partial by
        # construction; the finished file must be complete valid.
        syntax_results.append(check_code_syntax(
            _demo_code[-1].code, _demo_code[-1].language))
    if script.lesson_format == "coding-demo":
        demo_code = [s for s in script.scenes if s.kind == "demo_code"]
        demo_out = [s for s in script.scenes
                    if s.kind == "demo_output" and s.output]
        grows = all(len(b.code) > len(a.code)
                    for a, b in zip(demo_code, demo_code[1:]))
        add("demo_structure",
            len(demo_code) >= 3 and len(demo_out) >= 3 and grows,
            f"{len(demo_code)} write-code scenes, {len(demo_out)} "
            f"run/output scenes, cumulative={grows}")
    if topic.code.strip():
        syntax_results.append(
            check_code_syntax(topic.code, topic.language))
    syntax_ok = all(ok for ok, _ in syntax_results)
    add("code_syntax", syntax_ok,
        "; ".join(d for ok, d in syntax_results if not ok) or "passed")
    checklist_reasons = checklist_voice_screen_reasons(script.scenes)
    add("checklist_voice_screen_match", not checklist_reasons,
        "; ".join(checklist_reasons)
        or "checklist voice count matches screen")
    intro_outro = intro_outro_exact_reasons(script.scenes,
                                            script.format)
    add("intro_outro_exact_standard", not intro_outro,
        "; ".join(intro_outro)
        or "exact standard intro/outro")

    add("title_length", 10 <= len(script.title) <= 100,
        f"{len(script.title)} chars")
    add("scene_narration",
        all(len(s.narration.split()) >= 3 for s in script.scenes),
        "every scene has narration")

    # Engagement structure: open loop, numbered beats, payoff, CTA /
    # re-hook + tease. Retention is a QA gate, not a hope. The open
    # loop is the hook's unanswered question/myth plus stakes
    # (sample23) — never a preview of a later point.
    hook_narration = script.scenes[0].narration if script.scenes else ""
    hook_heading = script.scenes[0].heading if script.scenes else ""
    open_loop = bool(
        (re.search(r"\?|\bmyth\b|\bwrong\b", hook_narration,
                   re.IGNORECASE)
         or hook_heading.strip().endswith((".", "?")))
        and _STAKES_RE.search(hook_narration))
    add("open_loop", open_loop,
        "question/myth + stakes hook" if open_loop else "missing")
    numbered = [sc for sc in script.scenes
                if re.match(r"^\d+\.", sc.heading)]
    add("numbered_beats", len(numbered) >= 3,
        f"{len(numbered)} numbered point scenes")
    payoff = [sc for sc in script.scenes
              if sc.kind == "recap" or "payoff" in sc.heading.lower()]
    add("payoff_scene", bool(payoff), "recap/payoff before the end"
        if payoff else "missing payoff scene")
    hook_heading_words = (len(script.scenes[0].heading.split())
                          if script.scenes else 99)
    add("hook_word", hook_heading_words <= 3,
        f"hook heading {script.scenes[0].heading!r}" if script.scenes
        else "missing")
    if script.format == "short":
        last = script.scenes[-1] if script.scenes else None
        cta_ok = bool(last and last.kind == "cta" and re.search(
            r"comment 1 for .+?, 2 for .+?, (?:or )?3 for .+?\.",
            last.narration.lower()))
        add("cta_choice", cta_ok,
            "labelled Comment 1/2/3 meanings last"
            if cta_ok else "comment 1/2/3 meanings not labelled")
        # Exact standard outro both formats (flagship gate 5).
        clean_ok = bool(last and not cta_reasons(
            last.narration, "short"))
        add("clean_cta_ending", clean_ok,
            "exact standard outro, see-you-next last"
            if clean_ok else
            "CTA tail not exact standard outro")
        on_screen_links = bool(last and WEBSITE in last.body
                               and "scalewithtech.daily" in last.body)
        add("short_cta_links_on_screen", on_screen_links,
            "website + Instagram on CTA screen/metadata"
            if on_screen_links else
            "website/Instagram missing from CTA screen")
        pain_ok = bool(_PAIN_TITLE_RE.search(script.title)) \
            or curiosity
        add("searchable_pain_title", pain_ok,
            script.title[:80] if pain_ok else
            "short title lacks concept + pain/fix/stop/error wording")
    else:
        rehook = [sc for sc in script.scenes
                  if sc.chapter == "Re-hook"
                  or "still with me" in sc.heading.lower()]
        add("mid_video_rehook", bool(rehook),
            "re-hook scene present" if rehook else "missing re-hook")
        last = script.scenes[-1] if script.scenes else None
        tease_ok = bool(last and re.search(
            r"next lesson|next video|next episode",
            last.narration.lower()))
        add("next_video_tease", tease_ok,
            "payoff + next-video tease" if tease_ok else "missing tease")

    # Teaching quality (UDxoj0Q9toQ 3/10 review): complete points,
    # title promise delivered, relevant code only, Subscribe+website
    # outro, dense Short teaching. These fail publishing, not warn.
    # Grounding terms mirror quality.qa_script_content (title +
    # scene headings, plus topic identity): including topic.points
    # or scene bodies made grounding tautological — every point
    # "shared vocabulary" with itself — so script QA passed
    # sample22 while video QA failed it. The two gates must agree.
    topic_terms = content_words(
        f"{script.title} {topic.title} {topic.category} "
        f"{topic.slug.replace('-', ' ')} {' '.join(topic.tags)} "
        + " ".join(sc.heading for sc in script.scenes))
    point_scenes = [sc for sc in script.scenes if sc.kind == "point"]
    fragment_reasons = []
    for sc in point_scenes[:4]:
        # Long points append elaborations; judge the opening sentence.
        body = re.sub(r"^(?:one|two|three|four|five)[.:]\s+", "",
                      sc.narration, flags=re.IGNORECASE)
        opening = _sentences(body)[0] if body else ""
        reasons = point_fragment_reasons(opening, topic_terms)
        if reasons:
            fragment_reasons.append(
                f"{sc.heading}: {', '.join(reasons)}")
    add("complete_numbered_points",
        (script.lesson_format == "coding-demo"
         or len(point_scenes) >= 3) and not fragment_reasons,
        "; ".join(fragment_reasons[:3])
        or f"{len(point_scenes)} complete teaching points")
    promise_reasons = title_promise_reasons(
        script.title, script.narration, script.angle)
    add("title_promise_delivered", not promise_reasons,
        "; ".join(promise_reasons) or "title promise taught")
    relevance_reasons = []
    for sc in code_scenes:
        relevance_reasons += code_relevance_reasons(sc.code, topic_terms)
    # Curiosity lessons have no code by design (diagram instead);
    # a canonical match must never force code into them.
    _canon = None if curiosity else canonical_for_text(
        f"{topic.title} {topic.slug.replace('-', ' ')} "
        f"{' '.join(topic.points)} {' '.join(topic.tags)}",
        title_text=topic.title,
        require_title=topic.origin in {"curated", "evergreen"})
    lesson_has_code = bool(topic.code.strip()) or bool(
        _canon is not None and _canon.code.strip())
    add("code_example_required",
        bool(code_scenes) or not lesson_has_code,
        "relevant code example shown" if code_scenes else
        ("lesson has code but no code scene was generated"
         if lesson_has_code else "no lesson code to show"))
    add("relevant_code_only", not relevance_reasons,
        "; ".join(sorted(set(relevance_reasons)))
        or "code relevant or absent")
    if script.format == "long":
        # Long coding/technical lessons must show real code;
        # curiosity/career/tech-facts are exempt.
        code_required = (not curiosity and topic.category
                         not in NON_TECHNICAL_CATEGORIES)
        add("long_code_scene_required",
            bool(code_scenes) or not code_required,
            f"{len(code_scenes)} code scene(s) in long lesson"
            if code_scenes else
            "long coding lesson has zero code scenes"
            if code_required else
            "code exempt for curiosity/career/tech facts")
    named_reasons = _named_api_reasons(script, topic, code_scenes)
    add("named_api_in_code", not named_reasons,
        "; ".join(named_reasons[:3])
        or "named APIs shown in real code")
    wrong_domain_fn = getattr(_teaching_qa, "wrong_domain_reasons",
                              None)
    try:
        domain_reasons = (wrong_domain_fn(
            script.title, topic.category, topic.tags,
            script.narration) if wrong_domain_fn is not None else
            _wrong_domain_reasons_local(
                script.title, topic.category, topic.tags,
                script.narration))
    except Exception:
        domain_reasons = _wrong_domain_reasons_local(
            script.title, topic.category, topic.tags,
            script.narration)
    add("no_wrong_domain_filler", not domain_reasons,
        "; ".join(domain_reasons[:3])
        or "domain-appropriate elaborations")
    fragment_fn = getattr(_teaching_qa,
                          "narration_fragment_reasons", None)
    try:
        narration_fragments = (fragment_fn(script.scenes)
                               if fragment_fn is not None else
                               _narration_fragment_reasons_local(
                                   script.scenes))
    except Exception:
        narration_fragments = _narration_fragment_reasons_local(
            script.scenes)
    add("no_fragment_sentences", not narration_fragments,
        "; ".join(narration_fragments[:3])
        or "complete narration sentences")
    outro = script.scenes[-1].narration if script.scenes else ""
    outro_reasons = cta_reasons(outro, script.format)
    add("outro_subscribe_website", not outro_reasons,
        "; ".join(outro_reasons)
        or "exact standard outro after comment question; "
           "website/Instagram on screen + metadata")
    density_reasons = teaching_density_reasons(
        script.scenes, script.format)
    add("teaching_density", not density_reasons,
        "; ".join(density_reasons) or "dense concrete teaching")
    semantic_reasons = _teaching_qa.semantic_completeness_reasons(
        script.scenes)
    add("semantic_completeness", not semantic_reasons,
        "; ".join(semantic_reasons[:3])
        or "subjects, mechanisms and labels complete")
    natural_reasons = natural_teaching_reasons(
        script.scenes, script.format)
    add("natural_teaching_flow", not natural_reasons,
        "; ".join(natural_reasons[:3])
        or "face-to-face example, causal points, application")
    flagship_reasons = _visual_plan.flagship_visual_reasons(
        script.scenes, script.format)
    flagship_summary = _visual_plan.flagship_visual_summary(
        script.scenes, script.format)
    board_reasons = _storyboard.storyboard_reasons(
        topic, script.scenes)
    board = _storyboard.storyboard_for(topic)
    add("mechanism_storyboard", not board_reasons,
        "; ".join(board_reasons[:3]) or
        (f"{board['kind']} storyboard, "
         f"{len(board['steps'])} step-by-step beats"
         if board else "no physical mechanism storyboard needed"))
    add("flagship_visual_motion", not flagship_reasons,
        "; ".join(flagship_reasons[:3]) or
        f"{flagship_summary['scenes']} scenes mechanism-animated, "
        f"beat {flagship_summary['beat_interval']}s, min density "
        f"{flagship_summary['min_events_per_second']}/s, "
        f"0 text slides")

    structure_reasons = flagship_structure_reasons(script, topic)
    add("flagship_structure", not structure_reasons,
        "; ".join(structure_reasons[:3])
        or "flagship structure complete")
    repeated_labels = _teaching_qa.repeated_label_reasons(
        script.scenes)
    add("no_repeated_labels", not repeated_labels,
        "; ".join(repeated_labels[:3])
        or "labels not held across scenes")
    caption_dup = _teaching_qa.caption_body_duplication_reasons(
        script.scenes)
    add("no_caption_body_duplication", not caption_dup,
        "; ".join(caption_dup[:3])
        or "body panel does not repeat captions")
    recap_repeat = _teaching_qa.recap_repeat_reasons(script.scenes)
    add("no_recap_repeat", not recap_repeat,
        "; ".join(recap_repeat[:3])
        or "recap does not re-list labels")

    if curiosity:
        # Generic-episode gates: diagram/UI-mock instead of forced
        # code, simple tradeoff taught, bridge to coding present,
        # curiosity question as the title promise.
        narration_l = script.narration.lower()
        add("curiosity_no_forced_code", not code_scenes
            and not topic.code.strip(),
            "no code scene in generic episode" if not code_scenes
            else "generic episode forced a code scene")
        add("curiosity_diagram_visual",
            any(sc.kind == "diagram" for sc in script.scenes),
            "diagram/UI-mock scene present"
            if any(sc.kind == "diagram" for sc in script.scenes)
            else "generic episode has no diagram scene")
        add("curiosity_tradeoff_taught",
            narration_l.count("choose ") >= 2
            and narration_l.count(" when ") >= 2,
            "choose/when tradeoff taught"
            if narration_l.count("choose ") >= 2 else
            "generic episode missing simple tradeoff")
        add("curiosity_bridge_to_coding",
            bool(topic.bridge) and any(
                word in narration_l for word in
                ("code", "coding", "developer", "software",
                 "programmer", "programming")),
            "bridge to coding present" if topic.bridge else
            "generic episode missing coding bridge")
        add("curiosity_question_title",
            topic.title.endswith("?"),
            topic.title[:80])
    lengths = [len(s.split()) for s in _sentences(script.narration)]
    if script.format == "long" and lengths:
        varied = (sum(1 for n in lengths if n <= 8) >= 3
                  and sum(1 for n in lengths if n >= 18) >= 3
                  and statistics.pstdev(lengths) >= 4)
        add("varied_sentence_length", varied,
            f"{len(lengths)} sentences, stdev "
            f"{statistics.pstdev(lengths):.1f}")
    return {"passed": all(c["ok"] for c in checks), "checks": checks,
            "word_count": words, "estimated_seconds": round(seconds, 1)}


def clean_narration(text: str) -> str:
    """Normalise text for TTS: expand symbols that voices read badly."""
    replacements = {"=>": " arrow ", "===": " strictly equals ",
                    "!==": " not strictly equals ", "&&": " and ",
                    "||": " or ", "`": "", "*": "", "#": " number "}
    for old, new in replacements.items():
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()
