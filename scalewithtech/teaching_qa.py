"""Teaching-quality gates shared by script generation and video QA.

Born from the 2027-01-01 review of Short UDxoj0Q9toQ (3/10): numbered
points 2 and 3 were meaningless fragments ("In Testing work, the test
of Performance Test."), the title promised "what to choose and when"
without teaching a decision, and a generic category code snippet was
shown. These pure checks make that class of failure unshippable:

- every numbered point is a complete, meaningful teaching sentence;
- a title promise (choice/comparison/how/why/checklist/...) is
  delivered in the narration, with decision criteria for comparisons;
- code is relevant to the lesson or absent — never generic filler;
- the outro carries Subscribe (YouTube) + website, Instagram secondary;
- Shorts teach densely: concrete points, no meta filler sentences;
- points are taught in order (sample23): the hook never previews a
  later point ("Third: ...") before point 1, and numbered point
  scenes run 1, 2, 3, ... in scene order.
"""

from __future__ import annotations

import re

WEBSITE = "scalewithtech.pages.dev"
INSTAGRAM_HANDLE = "scalewithtech.daily"

# Flagship checklist intro/outro (user direction 2027-01-02).
# Long opens with the full exact intro. Short opens with only the
# precious-viewers line and the hook sentence immediately after it:
# no welcome/title/signpost delay. Both formats put the comment
# question + labelled Comment 1/2/3 BEFORE the exact spoken outro.
# Website + Instagram stay on screen and in metadata, not spoken.
STANDARD_INTRO_SHORT = "Hi precious viewers."
STANDARD_INTRO_LONG = (
    "Hi precious viewers, welcome to ScaleWithTech, where you will "
    "get daily tech insights, JavaScript, frameworks, AI tools, and "
    "interesting real-time facts to help you grow faster.")
# Backward-compatible alias: the full/long intro.
STANDARD_INTRO = STANDARD_INTRO_LONG
STANDARD_THANK_YOU = "Thank you precious viewers for watching."
STANDARD_SUBSCRIBE = (
    "Subscribe to ScaleWithTech for daily tech insights and "
    "interesting real-time facts.")
STANDARD_SEE_YOU = "See you in the next video."
STANDARD_OUTRO = (
    f"{STANDARD_THANK_YOU} {STANDARD_SUBSCRIBE} {STANDARD_SEE_YOU}")
# Backward-compatible alias: the exact spoken outro.
STANDARD_OUTRO_TAIL = STANDARD_OUTRO


STANDARD_COMMENT_QUESTION = "Which matches your experience?"


def standard_outro(labels, question: str = "") -> str:
    """The one standard outro for both formats.

    ``labels`` is exactly three short meanings for Comment 1/2/3
    ("Comment 1 for ..., 2 for ..., or 3 for ..."). Raises
    ValueError on anything else rather than emitting an outro
    cta_reasons would reject.
    """
    cleaned = [" ".join(str(label).split()).strip(" .")
               for label in (labels or ())]
    if len(cleaned) != 3 or not all(cleaned):
        raise ValueError(
            "standard_outro needs exactly three non-empty "
            "Comment 1/2/3 labels")
    lowered = [label[:1].lower() + label[1:] for label in cleaned]
    ask = " ".join(str(question or "").split()).strip()
    if not ask:
        ask = STANDARD_COMMENT_QUESTION
    if not ask.endswith("?"):
        ask += "?"
    return (f"{ask} Comment 1 for {lowered[0]}, "
            f"2 for {lowered[1]}, or 3 for {lowered[2]}. "
            f"{STANDARD_OUTRO}")

DANGLING_ENDINGS = frozenset({
    "the", "a", "an", "and", "or", "but", "to", "of", "with",
    "which", "is", "are", "as", "can", "could", "will",
    "would", "should", "may", "might", "must", "was", "were",
    "be", "been", "being", "has", "have", "had", "do", "does",
    "did", "while", "when", "than", "then", "that", "into",
    "from", "by", "on", "in", "at", "per", "via", "over",
    "under", "after", "before", "during", "without", "within",
    "about", "against", "through", "your", "their", "our",
    "each", "every", "any", "all", "no", "not", "it", "its",
    "this", "these", "those"})

# Generic template points that teach nothing about the concept. The
# evergreen catalogue used to emit category/level/focus templates as
# points 2-3; word-capping then stranded them as fragments.
GENERIC_POINT_PATTERNS = (
    r"ideas like this change",
    r"understanding the mechanism early",
    r"\bin \w+(?: & \w+)? work, the test of\b",
    r"\bthe trade-off with .+ is deliberate\b",
    r"\bthe next step is edge cases\b",
    r"\bstart with the smallest example that shows\b",
    r"\bthe fundamentals to lock in are\b",
    r"\bseparates suites that catch\b",
    r"\bfrom the (?:fundamentals|debugging|performance|testing|"
    r"production|interview prep) angle\b",
    r"\bfor (?:beginner|intermediate|advanced) developers\b",
    r"\bname the input, the transformation, and the output\b",
    r"\bmakes the next decision easier: the interface states\b",
    r"\bthat is the whole mechanism\b",
    r"\bas a mechanism you can reason about\b",
)

# Placeholder code that could belong to any lesson — the exact failure
# in UDxoj0Q9toQ (a generic parse("") test under performance tests).
GENERIC_CODE_PATTERNS = (
    r"\bfunction demonstrate\b",
    r"\btransform\(input\)",
    r"\bloadData\(req\.params",
    r"\bservice\.execute\(request\)",
    r"\bexpect\(\(\) => parse\(\"\"\)\)",
    r"\bconst result = transform\b",
    r"\bdeps\.cache\.get\(request\.key\)",
    r"\bmodel\.generate\(\{ question, docs \}\)",
    r"\brenderPage\(data\)",
    r"\bresource\.ownerId === user\.id\b",
    r"\bFROM records\b",
    r"\bPerformanceObserver\b.*\bentry\.duration\b",
)

_VERBS = frozenset("""
adapt adapts reflect reflects distinguish distinguishes mirror mirrors layer layers compensate compensates accumulate accumulates decide decides
design designs timestamp timestamps profile profiles manage manages
overwhelm overwhelms demand demands negotiate negotiates authenticate
authenticates classify classifies reserve reserves declare declares
tighten tightens beat beats ship ships track tracks grant grants
solve solves expose exposes consume consumes model models chain chains cascade cascades centralize centralizes standardize standardizes affect affects tokenize tokenizes resist resists trick tricks limit limits embed embeds hijack hijacks
is are was were be been being has have had do does did can could will
would should may might must measure measures measured test tests reveal
reveals show shows prove proves catch catches find finds hide hides
break breaks fail fails cost costs save saves keep keeps make makes
take takes give gives need needs use uses used choose chooses run runs
hold holds store stores return returns capture captures remember
remembers spread spreads handle handles avoid avoids prevent prevents
cause causes create creates build builds write writes read reads send
sends receive receives check checks verify verifies compare compares
decide decides depend depends matter matters work works behave behaves
stay stays remain remains become becomes grow grows shrink shrinks
change changes move moves add adds remove removes replace replaces
protect protects expose exposes leak leaks exhaust exhausts sustain
sustains push pushes pull pulls block blocks wait waits retry retries
share shares isolate isolates group groups sort sorts anchor anchors
fetch fetches insert inserts update updates delete deletes validate
validates reject rejects accept accepts allow allows deny denies
render renders paint paints load loads stress soak soaks expect expects generate keep reproduce teach publish scope verify hash assign look looks see sees watch watches fetch fetches anchor anchors sort sorts encode encodes decode decodes compare compares form forms test shrink reproduce match matches pair pairs
accept accepts act acts add adds align aligns allow allows appear appears
apply applies ask asks assign assigns assume assumes avoid avoids bend bends
block blocks blur blurs boost boosts bounce bounces break breaks bring brings
build builds cache caches call calls capture captures carry carries cause causes
change changes charge charges check checks choose chooses claim claims close closes
collect collects come comes compare compares compile compiles compress compresses
connect connects contain contains convert converts copy copies corrupt corrupts
cost costs count counts create creates cut cuts decide decides decode decodes
delay delays delete deletes deliver delivers depend depends describe describes
detect detects differ differs disable disables discard discards disconnect disconnects
display displays distribute distributes divide divides drain drains draw draws
drive drives drop drops earn earns eject ejects emit emits enable enables
encode encodes encrypt encrypts end ends enforce enforces enter enters erase erases
escape escapes estimate estimates exceed exceeds exchange exchanges exist exists
expand expands expect expects expire expires explain explains expose exposes
extend extends fail fails fall falls fetch fetches fill fills filter filters
find finds finish finishes fit fits fix fixes flip flips flood floods flush flushes
follow follows force forces form forms freeze freezes gain gains generate generates
get gets give gives go goes grow grows guarantee guarantees guess guesses
handle handles happen happens hide hides hit hits hold holds identify identifies
ignore ignores improve improves include includes increase increases insert inserts
inspect inspects install installs interrupt interrupts introduce introduces invent invents
invite invites isolate isolates keep keeps kill kills land lands leak leaks
learn learns leave leaves let lets limit limits listen listens live lives
load loads lock locks log logs look looks lose loses make makes manage manages
map maps match matches matter matters mean means measure measures merge merges
miss misses model models monitor monitors move moves multiply multiplies name names
need needs notice notices notify notifies offer offers open opens operate operates
opt opts overflow overflows pack packs pass passes pause pauses pay pays
perform performs permit permits pick picks place places play plays point points
predict predicts prefer prefers prepare prepares present presents preserve preserves
prevent prevents print prints process processes produce produces protect protects
prove proves provide provides publish publishes pull pulls push pushes put puts
queue queues raise raises reach reaches read reads receive receives recognise recognises
recognize recognizes record records reduce reduces reflect reflects refresh refreshes
register registers reject rejects release releases rely relies remain remains
remember remembers remove removes render renders repeat repeats replace replaces
report reports require requires reset resets resolve resolves respond responds
restart restarts restore restores restrict restricts retain retains reveal reveals
rewrite rewrites route routes run runs save saves scale scales scan scans
schedule schedules score scores search searches secure secures see sees
select selects sell sells send sends separate separates serve serves set sets
share shares sharpen sharpens shift shifts show shows shrink shrinks sign signs
signal signals sit sits skip skips slow slows solve solves sort sorts
spend spends spread spreads squeeze squeezes stabilise stabilises stabilize stabilizes
stand stands start starts stay stays steady steadies stop stops store stores
stream streams stretch stretches strip strips substitute substitutes support supports
survive survives switch switches sync syncs take takes teach teaches tell tells
test tests throttle throttles throw throws touch touches trace traces track tracks
trade trades transfer transfers transform transforms translate translates treat treats
trigger triggers trust trusts try tries tune tunes turn turns understand understands
update updates use uses validate validates vanish vanishes verify verifies
wait waits wake wakes want wants warn warns waste wastes watch watches
wear wears win wins work works wrap wraps write writes yield yields
control controls govern governs determine determines define defines
smooth smooths permit permits satisfy satisfies catch catches unpack unpacks
own owns compose composes block blocks let lets follow follows connect connects
collect collects enforce enforces bother bothers review reviews ask asks
track tracks sign signs deploy deploys release releases require requires
host hosts serve serves handle handles process processes store stores
send sends receive receives deliver delivers route routes render renders
paint paints load loads fetch fetches insert inserts update updates
delete deletes validate validates reject rejects accept accepts deny denies
grant grants revoke revokes expire expires refresh refreshes rotate rotates
encrypt encrypts decrypt decrypts hash hashes encode encodes decode decodes
compress compresses expand expands merge merges split splits join joins
group groups sort sorts filter filters map maps reduce reduces fold folds
scan scans seek seeks probe probes measure measures profile profiles
trace traces log logs monitor monitors alert alerts scale scales shrink shrinks
grow grows shrink shrinks rise rises fall falls drop drops climb climbs
stick sticks protrude protrudes bend bends focus focuses steady steadies
capture captures record records play plays stream streams buffer buffers
cache caches evict evicts invalidate invalidates expire expires persist persists
survive survives restart restarts recover recovers fail fails succeed succeeds
pass passes miss misses hit hits reach reaches arrive arrives leave leaves
enter enters exit exits open opens close closes start starts stop stops
begin begins end ends continue continues pause pauses resume resumes
wait waits sleep sleeps wake wakes lock locks unlock unlocks share shares
isolate isolates separate separates combine combines attach attaches detach detaches
mount mounts unmount unmounts register registers unregister unregisters
subscribe subscribes publish publishes emit emits listen listens trigger triggers
invoke invokes call calls return returns throw throws raise raises catch catches
retry retries timeout times out abort aborts cancel cancels schedule schedules
queue queues drain drains flush flushes commit commits rollback rollbacks
crop crops estimate estimates guess guesses belong belongs apply applies
count counts gather gathers decide decides reserve reserves shift shifts
cancel cancels reflect reflects suffer suffers preserve preserves blend blends
convert converts trap traps transfer transfers align aligns hold holds
wash washes flip flips reverse reverses become becomes notice notices
store stores carry carries contain contains include includes consist consists
receive receives describe describes explain explains indicate indicates
represent represents govern governs determine determines define defines
control controls smooth smooths permit permits satisfy satisfies
move moves travel travels pass passes cross crosses enter enters
leave leaves reach reaches arrive arrives return returns bounce bounces
scatter scatters absorb absorbs emit emits radiate radiates conduct conducts
insulate insulates heat heats cool cools warm warms freeze freezes melt melts
expand contracts contract contracts shrink shrinks stretch stretches
bend bends twist twists vibrate vibrates oscillate oscillates rotate rotates
spin spins orbit orbits pull pulls push pushes attract attracts repel repels
lift lifts drop drops fall falls rise rises sink sinks float floats
flow flows leak leaks spill spills pour pours drip drips spray sprays
glow glows shine shines flash flashes flicker flickers fade fades
dim dims brighten brightens darken darkens sharpen sharpens soften softens
blur blurs focus focuses zoom zooms magnify magnifies shrink shrinks
listen listens hear hears speak speaks talk talks whisper whispers shout shouts
ring rings buzz buzzes beep beeps chirp chirps hum hums click clicks
inflate inflates deflate deflates swell swells shrink shrinks expand expands
generate generates produce produces create creates build builds make makes
decide decides choose chooses pick picks select selects prefer prefers
balance balances hunt hunts request requests distrust distrusts budget budgets
target targets trade trades encode encodes restart restarts watch watches
see sees flip flips watch watches guard guards protect protects expose exposes
communicate communicates bound bounds lean leans parse parses defer defers
suit suits outnumber outnumbers remap remaps query queries clear clears
renegotiate renegotiates detour detours mix mixes redirect redirects
age ages compete competes forgive forgives accumulate accumulates
suggest suggests cap caps extract extracts predict predicts subtract subtracts
mute mutes hand hands adjust adjusts label labels forward forwards
identify identifies group groups help helps arrive arrives fly flies
recognise recognises recognize recognizes share shares follow follows
visit visits name names pass passes add adds take takes change changes
reuse reuses watch watches steal steals circulate circulates create creates
recur recurs dominate dominates demand demands receive receives deserve deserves
struggle struggles upgrade upgrades remove removes add adds disable disables
enable enables optimise optimises optimize optimizes stall stalls exploit exploits
discard discards notify notifies weaponise weaponises authenticate authenticates
slip slips inspect inspects profile profiles guess guesses measure measures
eat eats rank ranks overrule overrules type types predict predicts learn learns
reset resets share shares help helps touch touches reach reaches start starts
upload uploads download downloads preload preloads refresh refreshes allow allows
remove removes mask masks reveal reveals matter matters deliver delivers
force forces drop drops reconnect reconnects choose chooses cause causes
clone clones hide hides pressure pressures click clicks check checks
power powers derive derives render renders verify verifies retain retains
delay delays refresh refreshes sync syncs upload uploads download downloads
persist persists tempt tempts overload overloads instruct instructs
outweigh outweighs misbehave misbehaves act acts edit edits call calls
want wants keep keeps lock locks matter matters risk risks







expand expands apply applies authenticate authenticates authorize authorizes
pass passes mark marks intercept intercepts limit limits recognize recognizes
represent represents indicate indicates describe describes explain explains
contain contains include includes consist consists comprise comprises
belong belongs matter matters count counts amount amounts total totals
average averages range ranges vary varies differ differs match matches
resemble resembles seem seems appear appears look looks feel feels
sound sounds smell smells taste tastes remain remains stay stays
become becomes grow grows turn turns prove proves turn out
""".split())

# Finite-verb evidence for fragment detection. A word merely ending
# in "s" is not a verb ("a longer lens path inside the bump" and
# "cleaner night photo for moving lens" are noun phrases, and the
# old any-s-ending rule passed both). Only a known finite/base verb
# form, an auxiliary/modal, or a known verb stem with a regular
# inflection counts.
_AUX_VERBS = frozenset("""
is are was were am be been being has have had do does did can could
will would shall should may might must ought
""".split())


def has_finite_verb(words) -> bool:
    """True when a word list carries a finite/base verb form."""
    for raw in words or ():
        word = str(raw).strip(".,;:!?()[]\"'").lower()
        if word in _VERBS or word in _AUX_VERBS or word in (
                "defeats", "defeat", "lacks", "lack", "describes",
                "describe", "contains", "contain", "represents",
                "represent", "infers", "infer", "converts", "convert",
                "synchronises", "synchronise", "synchronizes",
                "synchronize", "recycles", "recycle", "guarantees",
                "guarantee", "demonstrates", "demonstrate",
                "loads", "load", "encapsulates", "encapsulate"):
            return True
        # Regular inflections of known base verbs not listed above
        # in every form (collects/collecting is participle, not
        # finite; collects/collected count).
        for suffix in ("es", "s", "ed", "d"):
            if word.endswith(suffix) and len(word) > len(suffix) + 2:
                stem = word[:-len(suffix)]
                if stem in _VERBS or (stem + "e") in _VERBS:
                    return True
    return False

_DETAIL_MARKERS = frozenset("""
when if because so before after under without with within beyond
expected sustained extreme peak hours minutes seconds production
empty duplicate late maximum minimum instead rather than against
through during until once every each only first second third in on
from into over per via always never not no is are to for by inside default
more less automatically usually rarely often already still together
""".split())

_STOP = frozenset(
    "the a an and or of to in for with on is are be as at by from that "
    "this it its you your we our they their when what which who how why "
    "one two three number point points lesson video".split())


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 5:
        word = word[:-3] + "y"
    for suffix in ("ing", "edly", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) > len(suffix) + 3:
            word = word[:-len(suffix)]
            break
    if word.endswith("ing") and len(word) > 6:
        word = word[:-3]
    if word.endswith("ur"):
        word += "e"
    return word


def content_words(text: str) -> set[str]:
    return {_stem(w.strip(".-")) for w in re.findall(r"[a-z][a-z0-9+#-]*",
                                         (text or "").lower())
            if w not in _STOP and len(w) > 2}


def _strip_lead(text: str) -> str:
    text = " ".join((text or "").split())
    text = re.sub(r"^(?:one|two|three|four|five|\d+)[.:]\s+", "",
                  text, flags=re.IGNORECASE)
    return text


# Phrasal-verb endings ("narrow on", "opt out") are complete
# sentences; only true stranded function words/modal endings fail.
_POINT_DANGLING = DANGLING_ENDINGS - {
    "on", "in", "at", "over", "under", "after", "before",
    "during", "through", "against", "about", "within", "without",
    "any", "each", "every", "all", "it", "this", "that", "those",
    "these", "from", "with", "for", "by", "to", "of",
    "did", "do", "does", "has", "have", "had", "not", "no"}


def point_fragment_reasons(text: str,
                           topic_terms: set[str] | None = None) -> list[str]:
    """Why a numbered point is not a complete teaching sentence."""
    sentence = _strip_lead(text)
    words = sentence.rstrip(".!?").split()
    lowered = sentence.lower()
    reasons: list[str] = []
    if re.match(r"^(?:them|they)\b", lowered):
        reasons.append("pronoun fragment without antecedent")
    if re.match(r"^(?:is|are|was|were) (?:why|how|what)\b", lowered):
        reasons.append("auxiliary fragment without subject")
    clean_words = [w.strip(".,;:!?()[]\"'").lower() for w in words]
    # Participle fragment: "Balancing bright skies against dark
    # faces automatically." A gerund subject with a later finite
    # verb ("Ejecting flushes those writes...") is complete.
    if clean_words and clean_words[0].endswith("ing") \
            and len(clean_words[0]) > 4 \
            and not has_finite_verb(clean_words[1:]):
        reasons.append("participle fragment without finite verb")
    # Third-person verb with no subject: "Expects editing before
    # the image looks finished." / "Asks you to approve...". A
    # plural noun subject followed by its verb ("Phones merge...",
    # "Updates add...") has the verb second and stays legal, as
    # does an imperative base verb ("Limit by API key...").
    # Plural noun subject phrase: "Tests that share state fail",
    # "Downloads and bookmarks created ... remain", "Models trained
    # ... predict" — the first word is the subject, not a stranded
    # third-person verb, when a relative/conjunction/participle
    # modifier leads to the real finite verb.
    subject_phrase = len(clean_words) >= 3 and (
        clean_words[1] in ("that", "and", "or")
        or (clean_words[1] in ("with", "for", "from", "in", "on")
            and has_finite_verb(clean_words[2:]))
        or (clean_words[1].endswith("ed")
            and has_finite_verb(clean_words[2:])))
    if len(clean_words) >= 2 and clean_words[0] in _VERBS \
            and clean_words[0].endswith(("s", "es")) \
            and not clean_words[0].endswith("ss") \
            and clean_words[0] not in _AUX_VERBS \
            and not subject_phrase \
            and "," not in " ".join(words[:4]) \
            and not has_finite_verb(clean_words[1:2]):
        reasons.append("verb fragment without subject")
    # Relative clause stranded before its verb: "Constraints
    # guarantee the properties your function." (relies on cut).
    possessive_tail = re.search(
        r"\b(\w+s) (?:your|their|its|his|her) \w+[.!?]?$",
        lowered)
    if possessive_tail and possessive_tail.group(1) not in _VERBS \
            and has_finite_verb(clean_words):
        reasons.append("possessive relative clause without verb")
    # Object + stranded participle: "leaves the core feature
    # working." Progressive, prepositional, list-gerund-noun
    # ("caching, codes, and tooling") and "for fast searching"
    # endings are complete and stay legal.
    if len(clean_words) >= 3 and clean_words[-1].endswith("ing") \
            and clean_words[-1] not in (
                "nothing", "something", "everything", "anything",
                "thing", "king", "ring", "string", "spring",
                "setting", "warning", "meaning", "building",
                "opening", "beginning", "ending", "heading",
                "landing", "understanding", "morning", "evening",
                "answering", "scaling", "handling", "captioning") \
            and clean_words[-2] not in (
                _AUX_VERBS | {"you're", "it's", "that's", "there's",
                              "we're", "they're", "he's", "she's",
                              "before", "after", "without", "by",
                              "for", "from", "during", "while",
                              "of", "to", "in", "on", "at", "instead",
                              "keep", "keeps", "start",
                              "starts", "stop", "stops", "finish",
                              "finishes", "and", "or", "busy",
                              "worth", "mechanical", "simple",
                              "rate", "fast", "genuinely", "helps",
                              "still", "not", "already", "now",
                              "share", "shares", "full", "modulo",
                              "quick", "ordinary", "manual",
                              "unnecessary", "asynchronous",
                              "become", "becomes"}) \
            and not ("," in sentence and clean_words[-1] in (
                "caching", "tooling", "networking", "shopping",
                "styling", "posting", "saving", "waiting",
                "searching", "limiting", "convincing", "hashing",
                "sharding", "scanning", "handling", "checking",
                "editing")) \
            and not (len(clean_words) >= 4
                     and clean_words[-3] in ("for", "without",
                                             "before", "after")) \
            and has_finite_verb(clean_words[:-1]):
        reasons.append("sentence ends on stranded participle")
    if re.search(r"\bmeasure[sd]?\s+(?:the\s+)?behaviou?r\.?$",
                 lowered):
        reasons.append("measures behaviour with no condition or "
                       "consequence named")
    if len(words) < 6:
        reasons.append(f"only {len(words)} words")
    if not sentence.endswith((".", "!", "?")):
        reasons.append("no sentence ending")
    if words and words[-1].strip(".,;:!?()[]").lower() \
            in _POINT_DANGLING:
        reasons.append(f"dangling ending '{words[-1]}'")
    colon = sentence.rfind(":")
    if colon > len(sentence) * 0.45 and re.search(
            r":\s*[a-z]+\s*[.!?]?$", sentence.strip()):
        reasons.append("one-word colon tail")
    if re.search(r"\b(?:a|an|the) \w+(?:ed|en|ous|ive|al|ing)"
                 r"\s*[.!?]?$", lowered) and not re.search(
            r"\b(?:a|an|the) (?:rival|signal|total|final|central|"
            r"general|local|global|original|seed|thing|king|ring|"
            r"string|spring|setting|warning|meaning|building|"
            r"opening|beginning|ending|heading|landing|"
            r"understanding)\s*[.!?]?$", lowered):
        reasons.append("article+adjective with no noun")
    if len(words) <= 8 and re.match(
            r"^(?:prove|choose|verify|test)\b", lowered) and not re.search(
            r"\b(?:when|where|with|under|on|because|before|after|against)\b",
            lowered):
        reasons.append("imperative naming the lesson, no criterion")
    word_set = {w.strip(".,;:!?()[]").lower() for w in words}
    if not has_finite_verb(clean_words):
        reasons.append("no finite verb")
    for pattern in GENERIC_POINT_PATTERNS:
        if re.search(pattern, lowered):
            reasons.append("generic template point")
            break
    # Flagship concise beats (30-45s, three beats): a concrete
    # enumeration ("Sender, authentication, links, wording signals
    # light up") or a two-clause mechanism ("OCR boxes lock words;
    # letters become characters") is concrete detail in itself, so
    # it does not need a condition marker to count as teaching.
    concrete_list = sentence.count(",") >= 2 or ";" in sentence
    # A 6-7 word flagship beat with subject, finite verb and a
    # concrete object ("The phone estimates a depth map") teaches
    # completely; requiring an extra condition marker would force
    # the longer authored sentence and break the 30-45s band.
    if (len(words) < 6 and not (word_set & _DETAIL_MARKERS)
            and not concrete_list
            and not re.search(r"\d", sentence)):
        reasons.append("no condition, consequence, or concrete detail")
    if topic_terms:
        overlap = content_words(sentence) & topic_terms
        # A point about the lesson shares vocabulary with it; a purely
        # generic point shares at most the concept name itself.
        if len(overlap) < 1:
            reasons.append("not grounded in the lesson topic")
    return reasons


def is_complete_point(text: str,
                      topic_terms: set[str] | None = None) -> bool:
    return not point_fragment_reasons(text, topic_terms)


def _options_in_title(title: str) -> list[str]:
    """Named alternatives in a comparison title, e.g. Load/Stress/Soak."""
    head = re.split(r"[:—-]", title or "", maxsplit=1)[0]
    options: list[str] = []
    if re.search(r"\bor\b|\bvs\.?\b", head, re.IGNORECASE):
        for part in re.split(r",|\bor\b|\bvs\.?\b", head, flags=re.IGNORECASE):
            words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", part)
                     if w.lower() not in _STOP]
            if words:
                options.append(words[-1].lower())
    return options


def title_promise_reasons(title: str, narration: str,
                          angle: str = "") -> list[str]:
    """A title must deliver what it promises, in the narration."""
    title_l = (title or "").lower()
    text = (narration or "").lower()
    reasons: list[str] = []
    choice = bool(re.search(
        r"what to choose|which (?:one|test|option)|choose .* when|"
        r"comparison|difference between",
        title_l)) or angle == "comparison"
    if "myth vs" in title_l and angle != "comparison":
        choice = False  # myth-vs-reality is a correction, not a choice
    if choice:
        options = _options_in_title(title)
        named = [o for o in options if o in text]
        criteria = len(re.findall(
            r"\bchoose\b[^;]{0,80}\bwhen\b|\buse\b[^;]{0,60}\bwhen\b|"
            r"\bwhen\b[^;]{0,80}\bchoose\b|\btrade-off\b|\bthreshold\b|"
            r"\bexpected\b|\bbeyond\b|\bsustained\b|"
            r"\bchoose\b[^;]{0,60}\botherwise\b|"
            r"\bsimpler path\b[^;]{0,40}\botherwise\b", text))
        if len(options) >= 2 and len(named) < min(2, len(options)):
            reasons.append(
                f"title options {options} not taught (named: {named})")
        if criteria < 2:
            reasons.append(
                "comparison title without decision criteria "
                f"(found {criteria}, need >=2 choose/when rules)")
    if re.search(r"\bhow to\b", title_l):
        if not re.search(r"\bfirst\b|\bstep\b|\bthen\b|\bchecklist\b|"
                         r"\bcomment 1\b", text):
            reasons.append("'how to' title without steps")
    if re.search(r"\bwhy\b", title_l):
        if not re.search(r"\bbecause\b|\bso\b|\btherefore\b|that(?:'s| is) why|"
                         r"\bbefore\b|\bafter\b|\bfirst\b|\bmakes\b|"
                         r"\bcauses\b", text):
            reasons.append("'why' title without a cause")
    if "checklist" in title_l or angle == "checklist":
        if text.count("check") < 1 and "comment 1" not in text:
            reasons.append("checklist title without checks")
    if "myth" in title_l or angle == "myth-busting":
        if "wrong" not in text and "actually" not in text:
            reasons.append("myth title without a correction")
    return reasons


def code_relevance_reasons(code: str,
                           topic_terms: set[str] | None = None) -> list[str]:
    """Generic placeholder code is worse than no code scene."""
    if not (code or "").strip():
        return []
    reasons: list[str] = []
    for pattern in GENERIC_CODE_PATTERNS:
        if re.search(pattern, code, re.DOTALL):
            reasons.append("generic placeholder code")
            break
    # Vocabulary overlap is not required: relevant code often teaches
    # through identifiers (Result<T>, profiles.load) that never name
    # the concept. Generic placeholder patterns above are the gate.
    return reasons


# Labelled choice: each number carries its meaning in narration
# ("Comment 1 for X, 2 for Y, or 3 for Z"), sample22 — a bare
# "Comment 1, 2 or 3" left viewers guessing what they were picking.
LABELLED_COMMENT_RE = re.compile(
    r"comment 1 for .+?, 2 for .+?, (?:or )?3 for .+?[.?:]",
    re.IGNORECASE)


def cta_reasons(narration: str, fmt: str = "short") -> list[str]:
    """Exact outro, both formats, strict and in order:

    comment question -> labelled Comment 1/2/3 -> exact
    "Thank you precious viewers for watching. Subscribe to
    ScaleWithTech for daily tech insights and interesting
    real-time facts. See you in the next video.", nothing after.
    Website + Instagram are on screen / in metadata, never spoken
    in the outro. The old "Subscribe on YouTube. website.
    Instagram. See you in the next one." tail is rejected.
    """
    raw = " ".join((narration or "").split())
    text = raw.lower()
    reasons: list[str] = []
    comment = LABELLED_COMMENT_RE.search(text)
    question = re.search(r"[^.!?]*\?[^.!?]*comment 1\b", text)
    if not question:
        reasons.append(
            "outro missing comment question before Comment 1/2/3 "
            "and before the exact outro")
    if not comment:
        reasons.append(
            "outro comment 1/2/3 meanings not labelled "
            "('Comment 1 for ..., 2 for ..., or 3 for ...')")
    outro_at = raw.find(STANDARD_OUTRO)
    if outro_at < 0:
        reasons.append(
            f"outro must end exactly '{STANDARD_OUTRO}'")
    if WEBSITE in text or INSTAGRAM_HANDLE in text:
        reasons.append(
            "website/Instagram belong on screen and in metadata, "
            "not in spoken outro narration")
    if "subscribe on youtube" in text or \
            "see you in the next one" in text or \
            "thank you, precious viewers" in text:
        reasons.append(
            "old outro wording rejected; use the exact standard "
            "outro")
    positions = [
        question.start() if question else -1,
        comment.start() if comment else -1,
        outro_at,
    ]
    if all(pos >= 0 for pos in positions) \
            and positions != sorted(positions):
        reasons.append(
            "outro order must be comment question, labelled "
            "Comment 1/2/3, then the exact outro")
    if outro_at >= 0 and raw[outro_at + len(STANDARD_OUTRO):].strip():
        reasons.append(
            "padding after exact outro: "
            f"'{raw[outro_at + len(STANDARD_OUTRO):].strip()}'")
    return reasons


_META_FILLER = (
    "that is the whole mechanism", "now the fix. read the code",
    "here is the bad version. it looks fine",
    "number three breaks production",
    "as a mechanism you can reason about",
    "worth knowing. worth knowing",
)

# Generic template filler named in the 2027-01-01 sample17 review
# (6.5/10): sentences that fit any concept teach none. Regexes so
# concept-name interpolation cannot evade the gate.
GENERIC_FILLER_PATTERNS = (
    r"\bthird (?:matters|decides|traps|answers|ships|checks|"
    r"corrects|protects)\b",
    r"\bsmallest concrete case\b",
    r"\bone input, one expected output\b",
    r"\bwhen its guarantee matters\b",
    r"\bthe failure hides until real users arrive\b",
    r"\bwrong .{0,60} choices hide until real users\b",
    r"\btest empty, duplicate, and late inputs before shipping\b",
    r"\bthat mistake breaks production\b",
    r"\bwatch the boundary case in code\b",
    # Loop-slogan padding (sample18: CTA ended "Myth checked.").
    # Word count comes from meaningful teaching, never a slogan.
    r"\bmyth (?:checked|busted|debunked)\b",
    r"\b(?:case closed|lesson learned|now you know|"
    r"done and dusted)\b",
    r"\bstop (?:\w+ )?guessing\b",
    r"\bstart checking\b",
    r"\bthat(?:'s| is) the whole trick\b",
    # Autoscaling review 4.5/10: evergreen decision/boundary/
    # checklist templates spoken as teaching. Concept-name
    # interpolation must not evade the gate.
    r"\bchoose .{0,80} when correctness under real traffic\b",
    r"\bchoose .{0,80} when correctness matters\b",
    r"\bsimpler path (?:otherwise|when)\b",
    r"\bmeasured cost buys nothing\b",
    r"\bextra mechanism (?:earns its complexity|buys nothing)\b",
    r"\bname the failure this design must prevent\b",
    r"\btest the boundary case before shipping\b",
    r"\btest .{0,80} with empty, duplicate, and (?:late|unusual) inputs\b",
    r"\bpredict the output before you run it\b",
    r"\bverify .{0,80} behaviour users see, then keep the proving test\b",
    r"\bkeep the (?:smallest )?proving test\b",
    r"\bcompare options on correctness, cost and operational burden\b",
    # Caching Long 7/10: generic elaboration/reserve padding that
    # fits every lesson teaches none. Length must come from the
    # lesson's example, code, pitfalls and checklist.
    r"\bsurvives handover\b",
    r"\bsecond year, not the second week\b",
    r"\bmissing feedback loop\b",
    r"\bfollow the cost\. every mechanism moves work\b",
    r"\bordering is usually the hidden requirement\b",
    r"\bcompare it with the naive version honestly\b",
    r"\bblast radius is usually larger than the diff\b",
    r"\bverify with evidence, not vibes\b",
    r"\bdocument the why in one sentence where the next engineer\b",
    r"\bhealthy use of .{0,60} reports back\b",
    r"\bmaintenance tail of\b",
    r"\bteam dimension\b.{0,80}\boperational risk\b",
    r"\binterface you expose decides how hard correct use feels\b",
    r"\bconnect .{0,60} back to the (?:user|reader)\b",
    r"\bprobe .{0,60} at its limits: zero items\b",
    r"\bwrite the rollback before the rollout\b",
    r"\bdocumentation earns its keep\b",
    r"\bsecurity review for .{0,60} asks who can trigger it\b",
    r"\bmigration is the hidden cost\b",
    r"\buseful review question for\b",
    r"\bnotice the pattern underneath\b",
    r"\bscale changes the verdict\b",
    r"\bone more angle on\b",
    r"\bwatch the interaction with caching and retries around\b",
    r"\bkeep the blast radius small\b",
    r"\bobservability is part of .{0,60} not an afterthought\b",
    r"\bperformance work on .{0,60} starts with a profile\b",
)


def generic_filler_hits(text: str) -> list[str]:
    lowered = (text or "").lower()
    return [p for p in GENERIC_FILLER_PATTERNS
            if re.search(p, lowered)]


def label_fragment_reasons(text: str) -> list[str]:
    """Why an on-screen label/chip/recap bullet reads truncated.

    Sample17 recap: "Fetch requests in server components can" — a
    double word-cap stranded the modal. Any label ending on a modal,
    auxiliary, preposition, article or conjunction is a mid-phrase
    cut, ellipsis or not."""
    label = re.sub(r"^\d+\s*[·.)]\s*", "", " ".join(
        (text or "").split())).strip()
    reasons: list[str] = []
    if not label:
        return ["empty label"]
    if label.endswith(("...", "…")):
        reasons.append("ellipsis truncation")
    if re.search(r":\s*[a-z]+$", label):
        reasons.append("label ends on one-word colon tail")
    words = label.rstrip(".!?").split()
    if words and words[-1].strip(".,;:!?()[]").lower() \
            in (DANGLING_ENDINGS - {"it", "this", "that", "all"}):
        reasons.append(f"label ends on '{words[-1]}'")
    if len(words) < 2:
        reasons.append("label under two words")
    lowered = label.lower().rstrip(".!?")
    last = words[-1].strip(".,;:!?()[]").lower() if words else ""
    # Autoscaling chips: "Test Autoscaling Signal Choices with
    # empty" / "...keys of another" — adjective/determiner stranded
    # by a word cap is a fragment even though it is a content word.
    if last in ("empty", "another", "other", "each", "whose",
                "which", "who", "new", "changed", "latest",
                "personalised", "personalized", "such", "real",
                "quick", "tiny", "sent", "phone", "rather",
                "instead", "actually", "whether", "how",
                "valid", "other's"):
        reasons.append(f"label ends on stranded '{words[-1]}'")
    if re.search(r"\b(?:with|needs|requires|wants|an|a|the) "
                 r"(?:empty|duplicate|late|unusual|sensible|careful|"
                 r"relevant|explicit|valid|mutable|partial|new|"
                 r"changed|latest)$",
                 lowered):
        reasons.append("label ends mid-list after 'with'")
    if re.search(r"\b(?:whose|which|who|that) (?:is|are|was|were) "
                 r"(?:safe|fine|ok|okay)\b", lowered):
        reasons.append("label has stranded relative clause")
    if re.search(r"(?:\b(?:a|an|the|with|by)|,)\s+"
                 r"(?:\w+,?\s+)?(?:explicit|deterministic|unique|"
                 r"optional|public|private|personal|static|dynamic|"
                 r"careful|relevant|sensible)$", lowered):
        reasons.append("label ends on stranded adjective")
    if re.search(r"\b(?:a|an|the) \w+(?:ed|ous|ive|al)$", lowered) \
            and last not in ("rival", "signal", "total", "final",
                             "central", "general", "local", "global"):
        reasons.append("label ends on article+adjective with no noun")
    # Word-cap fragments: "React state should be treated" (missing
    # complement), "Creating a new array gives React" (missing
    # object), "...latest state and avoid" (stranded verb).
    if re.search(r"\b(?:should|must|can|could|will|would) be "
                 r"\w+(?:ed|en)$", lowered):
        reasons.append("label ends on modal passive with no complement")
    if re.search(r"\b(?:gives|give|avoids|receives|returns|creates) "
                 r"[A-Z][A-Za-z]*$", label):
        reasons.append("label ends on verb+name with no object")
    if re.search(r"\band (?:avoid|use|check|keep|watch|test|verify|"
                 r"measure|choose|name|state)$", lowered):
        reasons.append("label ends on stranded verb after 'and'")
    # Comment-label prefixes cut at two words: "debounce for",
    # "fetching one", "constraints using", "deploy it" — a label
    # meaning must be a noun/gerund phrase with its object, never
    # a stranded preposition, quantifier, gerund or pronoun.
    if last in ("for", "one", "using", "it", "this", "that",
                "them", "they", "more", "most", "very", "so",
                "until", "across", "into", "onto", "upon",
                "toward", "towards", "behind", "beyond",
                "alongside", "within", "without", "during",
                "before", "after", "between", "through",
                "against", "under", "over", "from", "with",
                "by", "at", "in", "on", "to", "of"):
        reasons.append(f"label ends on stranded '{words[-1]}'")
    clean = [w.strip(".,;:!?()[]\"'").lower() for w in words]
    if last == "all" and not has_finite_verb(clean[:-1]):
        reasons.append("label ends on stranded 'all'")
    if last == "itself" and len(clean) >= 2 and \
            clean[-2] in ("becoming", "being", "turning"):
        reasons.append("label ends on stranded 'itself'")
    if clean and clean[0] in ("and", "or", "so", "such", "as",
                              "whether", "how"):
        reasons.append(f"label starts on stranded '{words[0]}'")
    if len(clean) >= 2 and clean[0] in _VERBS \
            and clean[0].endswith(("s", "es")) \
            and clean[0] not in _AUX_VERBS \
            and clean[1] not in ("and", "or", "that") \
            and not has_finite_verb(clean[1:2]):
        reasons.append("label starts on verb with no subject")
    _label_nouns = {
        "pack", "boxes", "score", "signal", "change", "update",
        "check", "test", "watch", "state", "form", "light",
        "junk", "code", "data", "type", "types", "name", "names",
        "key", "keys", "row", "rows", "page", "pages", "list",
        "lists", "map", "maps", "set", "sets", "range", "ranges",
        "value", "values", "result", "results", "input", "inputs",
        "output", "outputs", "request", "requests", "response",
        "responses", "event", "events", "stream", "streams",
        "cache", "caches", "index", "indexes", "model", "models",
        "folder", "folders", "message", "messages", "sender",
        "senders", "translation", "translations", "meaning",
        "meanings", "metadata", "graph", "cursor", "parameters",
        "parameter", "constraints", "constraint", "generics",
        "generic", "unknown", "top", "static", "open", "extra",
        "deterministic", "unique", "sorting", "anchoring",
        "fetching", "deploying", "forming", "using", "checking",
        "verifying", "reporting", "meaning", "let", "const", "var",
        "paint", "render", "verify", "retain", "delay", "delays",
        "reads", "writes", "calls", "checks", "tests", "runs",
        "load", "contract", "success", "input", "hotspot", "trap"}
    # A label with an earlier finite verb ends on its object
    # noun even when that noun is a verb homograph ("adds
    # delays", "by distance estimate"); an imperative with a
    # what/how clause ("Watch what closures retain") is complete.
    if len(clean) >= 2 and clean[-1] in _VERBS \
            and clean[-1] not in _label_nouns \
            and not clean[-1].endswith("ing") \
            and not has_finite_verb(clean[:-1]) \
            and not any(w in clean for w in (
                "what", "how", "whether", "which", "who", "when",
                "where", "why", "everything", "something",
                "anything", "nothing")) \
            and clean[-2] not in (
                "on", "during", "before", "after", "in", "for",
                "with", "by", "to", "from", "at", "into", "over",
                "under", "through", "against", "without"):
        reasons.append(
            f"label ends on verb '{words[-1]}' with no object")
    if len(clean) <= 4 and re.search(
            r"\b(?:is|are|was|were) \w+$", lowered) and last not in (
            "explicit", "ready", "safe", "available", "complete",
            "visible", "hidden", "valid", "stable", "fresh",
            "stale", "empty", "full", "open", "closed"):
        reasons.append("label ends on auxiliary plus one word")
    return reasons


_CONTRAST_PAIRS = (("fresh", "stale"), ("fast", "slow"),
                   ("safe", "vulnerable"), ("correct", "wrong"),
                   ("empty", "full"), ("cached", "fresh"))


def hook_grammar_reasons(text: str) -> list[str]:
    """Confusing hook grammar, sample17: "Data is fresh while a
    cached fetch keeps serving stale responses." A false belief that
    asserts X *while* not-X reads as a contradiction, not a myth;
    it must be framed as appearance vs reality ("looks fresh, but
    the cache is serving stale responses")."""
    if (text or "").strip().upper() in (
            "WHO?", "WHY?", "HOW?", "WHAT?", "WHICH?", "REALLY?",
            "CAN YOU?", "MYTH.", "STOP.", "WAIT."):
        return []
    lowered = (text or "").lower()
    reasons: list[str] = []
    for good, bad in _CONTRAST_PAIRS:
        if re.search(rf"\bis {good} while\b[^.]*\b{bad}\b", lowered):
            reasons.append(
                f"hook asserts 'is {good} while ... {bad}' — "
                "frame as looks-vs-reality with 'but'")
    if re.search(r"\bfalse belief:\s*(?:data|it|this) is \w+ while\b",
                 lowered):
        reasons.append("false-belief clause joined by 'while'")
    # Autoscaling first frame: "services whose is safe" — a word cap
    # cut the relative clause ("whose bottleneck is ...") and the
    # gerund suffix "is safe" landed after the stranded pronoun.
    if re.search(r"\bwhose (?:is|are|was|were)\b", lowered):
        reasons.append(
            "stranded relative clause 'whose is/are' — cut before "
            "'whose' or keep the full clause")
    if re.search(r"\b(?:which|who|that) (?:is|are|was|were) "
                 r"(?:safe|fine|ok|okay)\b", lowered):
        reasons.append("stranded relative clause before 'is safe'")
    if re.search(r"\b(?:whose|who)\s*(?:[.!?]|$)", lowered):
        reasons.append("hook ends on a relative pronoun")
    if re.search(r"(?:^|[.!?]\s+)(?:services|users|requests|"
                 r"instances|workers|jobs|rows|keys) is safe\b",
                 lowered):
        reasons.append("plural subject with singular 'is safe'")
    return reasons


_GENERIC_COMMENT_LABELS = frozenset({
    "choices", "choice", "signal", "signals", "autoscaling",
    "scaling", "flapping", "correctness",
    "simplicity", "mechanism", "failure",
    "lesson", "concept", "approach", "option", "options", "next",
    "beat", "empty", "another", "other", "test", "keep",
    "message", "model", "folder", "first", "second", "third",
    "name", "verify", "measure", "choose", "watch", "state"})


def comment_choice_reasons(scenes: list) -> list[str]:
    """Comment 1/2/3 must be concrete viewer choices.

    Autoscaling CTA: "Comment 1 flapping, 2 Autoscaling, 3
    Choices" — title fragments, not options a viewer can pick.
    One-word Short labels and labelled Long choices are both
    checked: distinct, non-generic, and not a stranded fragment.
    """
    reasons: list[str] = []
    for scene in scenes:
        if str(_field(scene, "kind", "")) != "cta":
            continue
        narration = str(_field(scene, "narration", "") or "")
        match = re.search(
            r"comment 1 ([^,.]+), 2 ([^,.]+), (?:or )?3 ([^.]+)\.",
            narration, re.IGNORECASE)
        if not match:
            continue
        raw_labels = [g.strip() for g in match.groups()]
        raw_labels = [re.sub(r"^for\s+", "", label, flags=re.I)
                      for label in raw_labels]
        labels = [label.lower() for label in raw_labels]
        if len(set(labels)) < 3:
            reasons.append(f"comment choices not distinct: {labels}")
        for label in labels:
            words = label.split()
            if not words or all(w in _GENERIC_COMMENT_LABELS
                                 for w in words):
                reasons.append(
                    f"comment choice '{label}' is a generic/title "
                    "fragment, not a concrete viewer option")
            if words and words[-1] in ("empty", "another", "whose",
                                        "which", "who"):
                reasons.append(
                    f"comment choice '{label}' is truncated")
            elif len(words) > 1 and label_fragment_reasons(
                    raw_labels[labels.index(label)]):
                reasons.append(
                    f"comment choice '{label}' is a fragment: "
                    f"{label_fragment_reasons(raw_labels[labels.index(label)])[0]}")
            for reason in semantic_label_reasons(label, allow_one_word=True):
                reasons.append(f"comment choice {reason}")
    return list(dict.fromkeys(reasons))


_GENERIC_HOOK_PATTERNS = (
    r"\breviewers spot hidden\b.*\bassumptions?\b",
    r"\binterviewers probe hidden\b.*\btraps?\b",
    r"\bmost developers get\b.*\bbackwards\b",
    r"\bin production,\s+.+\bbites hard\b",
    r"\bchoosing\b.+\bwrong costs you\b",
    r"\bquietly costs you performance\b",
    r"\bhides real security bugs\b",
    r"\bthat mistake (?:silently reaches users|breaks real code)\b",
    r"\bthe cost lands on (?:real users|the next reader)\b",
)

_VAGUE_LABEL_NOUNS = frozenset({
    "events", "actions", "channels", "storms", "things", "stuff",
    "systems", "mechanism", "mechanisms", "failure", "failures",
    "choices", "options", "assumptions", "traps", "bugs"})


def semantic_label_reasons(label: str, *, allow_one_word: bool = False) -> list[str]:
    """A comment/recap label must name a concrete action or thing.

    Sample37 labels "systems events", "rate storms" and
    "that couples" are compression noun-piles / pronoun fragments:
    grammatically label-shaped, semantically meaningless. A valid
    label is a gerund+object ("queueing events"), an adjective+noun
    ("offline pack"), a singular-modifier noun phrase ("queue
    depth") or a named mechanism ("dead-letter queue").
    """
    text = " ".join(str(label or "").split()).strip(" .")
    text = re.sub(r"^\d+\s*[·.)]\s*", "", text)
    words = [w.strip(".,;:!?()[]").lower() for w in text.split()
             if w.strip(".,;:!?()[]")]
    if len(words) < 2:
        if allow_one_word and words and words[0] not in \
                _GENERIC_COMMENT_LABELS:
            return []
        return [f"label '{text}' is not a concrete meaning"]
    reasons: list[str] = []
    if words[0] in ("that", "this", "it", "they", "them", "which",
                    "who", "whose", "what", "when", "where"):
        reasons.append(
            f"label '{text}' starts with a pronoun fragment")
    if words[0] in _GENERIC_COMMENT_LABELS and not words[0].endswith(
            "ing") and all(w in _GENERIC_COMMENT_LABELS
                           or w in _VAGUE_LABEL_NOUNS for w in words):
        # "name collisions" is concrete: a generic modifier with a
        # concrete head noun is a meaning, not a generic label.
        reasons.append(f"label '{text}' is generic")
    # Plural noun + plural noun is a noun pile, not a modifier
    # phrase ("systems events"); singular modifiers stay legal
    # ("queue depth", "event queue", "OCR boxes" via acronym).
    def _plural(word: str) -> bool:
        return (len(word) > 3 and word.endswith("s")
                and not word.endswith(("ss", "us", "is"))
                and word not in ("this", "status", "process",
                                 "access", "business", "series"))
    if _plural(words[0]) and _plural(words[-1]) \
            and not words[0].isupper():
        reasons.append(
            f"label '{text}' is a plural noun pile, not a meaning")
    if words[-1] in _VAGUE_LABEL_NOUNS and not words[0].endswith(
            "ing") and words[0] not in (
                "queue", "event", "dead-letter", "offline",
                "push", "email", "sms"):
        reasons.append(
            f"label '{text}' ends on a vague noun, not a mechanism")
    if len(words) > 3 and words[-1] in (
            "send", "handle", "queue", "retry", "cap",
                      "dedupe", "park", "pick", "choose"):
        reasons.append(
            f"label '{text}' ends on a transitive verb")
    if words[-1] in ("what", "quietly", "separately", "directly",
                      "automatically", "silently"):
        reasons.append(f"label '{text}' ends on a stranded modifier")
    if words[-1] in ("first", "entire", "occur", "occurs",
                      "placed", "discarding", "without"):
        reasons.append(
            f"label '{text}' ends on a stranded modifier/verb")
    if len(words) == 2 and words[0].endswith("ing") and \
            words[1].endswith("ing"):
        reasons.append(
            f"label '{text}' stacks two gerunds with no object")
    if len(words) == 2 and words[1] in _VERBS \
            and words[1].endswith(("s", "es")) \
            and not words[0].endswith(("ing", "ed")) \
            and words[1] not in ("names", "values", "types",
                                 "keys", "fields", "records"):
        reasons.append(
            f"label '{text}' is a stranded subject+verb fragment")
    return reasons


def semantic_completeness_reasons(scenes: list) -> list[str]:
    """Meaning/grammar completeness beyond surface fragments.

    Sample37 passed fragment QA while saying almost nothing:
    generic career hook, points compressed until their objects and
    conditions vanished, "Picture order route events...", loop
    "Watch systems events..." and comment "that couples". Every
    spoken sentence must keep an explicit subject, a finite verb
    and a concrete object/complement; hooks must name this
    lesson's actual pain; diagram/loop lines must describe the
    mechanism, not the act of picturing/watching a noun pile.
    """
    scene_list = list(scenes or [])
    reasons: list[str] = []
    for scene in scene_list:
        kind = str(_field(scene, "kind", "") or "")
        narration = str(_field(scene, "narration", "") or "")
        body = str(_field(scene, "body", "") or "")
        heading = str(_field(scene, "heading", "") or "")
        for text in (narration, body, heading):
            lowered = " ".join(str(text or "").lower().split())
            if not lowered:
                continue
            if kind == "hook":
                for sentence in _sentences(text):
                    sentence_lower = sentence.lower()
                    if "welcome to scalewithtech" in sentence_lower:
                        continue
                    if any(re.search(pattern, sentence_lower)
                           for pattern in _GENERIC_HOOK_PATTERNS):
                        reasons.append(
                            "generic angle hook with no lesson "
                            f"mechanism: '{sentence.strip()[:80]}'")
                        break
            if re.search(r"\bpicture order\b", lowered) or \
                    re.search(r"\bpicture the order on screen\b",
                              lowered):
                reasons.append(
                    "diagram line describes picturing, not the "
                    f"mechanism: '{text.strip()[:80]}'")
            if re.search(
                    r"\bwatch (?:systems events|rate storms|"
                    r"that couples)\b", lowered):
                reasons.append(
                    "loop watches a noun pile, not a concrete "
                    f"result: '{text.strip()[:80]}'")
            if re.search(
                    r"\bprove\b.+\bunder (?:the )?failure it "
                    r"prevents\b", lowered):
                reasons.append(
                    "meta proof point names no failure or test: "
                    f"'{text.strip()[:80]}'")
            # Gerund + adverb + bare noun with the preposition
            # compressed out: "Sending notifications
            # synchronously requests, coupling core actions."
            if re.search(
                    r"^\s*(?:hi precious viewers\.\s*|fix:\s*)?"
                    r"\w+ing\s+(?:\w+\s+){0,3}\w+ly\s+"
                    r"(?:requests|users|actions|events|channels|"
                    r"messages|jobs|rows|keys)\b",
                    lowered):
                reasons.append(
                    "compressed gerund clause lost its "
                    f"preposition/object: '{text.strip()[:80]}'")
            if text == narration and re.search(
                    r"\bbefore \w+s (?:checkout|deploy|merge|ship)\b",
                    lowered):
                reasons.append(
                    "compressed clause dropped its verb: "
                    f"'{text.strip()[:80]}'")
            if text == narration and re.search(
                    r"\bchoose\s+when\b", lowered):
                reasons.append(
                    "choose/when rule lost its choice: "
                    f"'{text.strip()[:80]}'")
            if text == narration and re.search(
                    r"\bchoose\s+(?:secure|safe|better|bigger|"
                    r"smaller|faster|slower|stronger|weaker|slimmer|"
                    r"higher|lower|larger|thinner|thicker|wider|"
                    r"narrower|brighter|darker|cheaper|pricier|"
                    r"lighter|heavier|quieter|louder|sharper|"
                    r"smoother|rougher|hotter|colder|warmer|cooler|"
                    r"longer|shorter|deeper|shallower|fuller|"
                    r"emptier|cleaner|dirtier|safer|riskier|"
                    r"richer|poorer|older|newer|one)\s+when\b",
                    lowered):
                reasons.append(
                    "choose/when choice is a bare adjective with "
                    f"no object: '{text.strip()[:80]}'")
            if text == narration and re.search(
                    r"\bwhen (?:matter|matters|is|are|was|were|invariants|stateless)\s*(?:;|\.|$)",
                         lowered):
                reasons.append(
                    "choose/when condition lost its subject: "
                    f"'{text.strip()[:80]}'")
            if text == narration and kind in (
                    "recap", "code", "diagram", "point") and any(
                    re.search(
                        r"\b(?:handle|queue|send|"
                        r"retry|cap|dedupe|park|pick|choose)\s*[.!?]$",
                        sentence.lower())
                    and len(sentence.split()) <= 12
                    for sentence in _sentences(text)):
                reasons.append(
                    "sentence ends on a transitive verb with no "
                    f"object: '{text.strip()[:80]}'")
            if kind == "code" and re.match(
                    r"^(?:fix:\s*)?\w+ing\b", lowered) and \
                    len(lowered.split()) <= 12:
                reasons.append(
                    "proof narration is a gerund label, not a "
                    f"complete sentence: '{text.strip()[:80]}'")
            if text == narration and any(re.search(
                    r"\b(?:is|are|was|were)\s+\w+ed\s+"
                    r"(?:parks|drops|keeps|makes|turns|leaves)\b",
                    sentence.lower())
                    for sentence in _sentences(text)):
                reasons.append(
                    "spliced clauses with two finite verbs: "
                    f"'{text.strip()[:80]}'")
            if re.search(r",\s+(?:coupling|causing|leaving|making|"
                         r"turning|blocking|flooding)\s+"
                         r"(?:core\s+)?\w+\s*[.!?]?$", lowered) \
                    and kind in ("hook", "point", "diagram",
                                 "recap"):
                reasons.append(
                    "sentence ends on a stranded participle "
                    f"consequence: '{text.strip()[:80]}'")
        if kind == "point":
            # Sample42: heading/body must be a complete capitalised
            # phrase, not a word-capped slice ("2. Blocks remain
            # free until a recovery scan finds", lowercase
            # "3. files overwrite blocks...").
            for label_text in (heading, body):
                clean_label = re.sub(
                    r"^\d+\s*[·.)]\s*", "",
                    str(label_text or "").strip())
                if not clean_label:
                    continue
                first_word = clean_label.split()[0] if \
                    clean_label.split() else ""
                if first_word[:1].islower() and \
                        first_word.isalpha() and \
                        first_word.islower() and first_word not in (
                            "unknown", "any", "null", "undefined",
                            "true", "false", "this", "string",
                            "number", "boolean", "void", "never"):
                    reasons.append(
                        "point heading/body starts lowercase, a "
                        f"truncated slice: '{clean_label[:80]}'")
                last = clean_label.rstrip(".;:!?").split()[-1].lower() \
                    if clean_label.split() else ""
                if last in ("finds", "removes", "overwrites",
                            "destroys"):
                    reasons.append(
                        "point heading/body ends on a transitive "
                        f"verb with no object: '{clean_label[:80]}'")
            opening = _strip_lead(narration)
            opening = _sentences(opening)[0] if _sentences(
                opening) else opening
            lowered = opening.lower()
            if re.match(r"^(?:that|this|it)\s+\w+(?:s|es)\b",
                        lowered):
                reasons.append(
                    "point starts with a pronoun consequence "
                    f"and no subject: '{opening.strip()[:80]}'")
            if re.search(r"\broute events through channels\b",
                         lowered) and not re.search(
                    r"\b(?:push|email|sms|queue|worker|channel "
                    r"preference)\b", lowered):
                reasons.append(
                    "point routes through unnamed channels; name "
                    f"the channel/mechanism: '{opening.strip()[:80]}'")
            if re.search(r"\bprevent\w*\s+\w+\s+storms\b",
                         lowered) and not re.search(
                    r"\b(?:duplicate|dedupe|rate cap|per user|"
                    r"upstream|retry)\b", lowered):
                reasons.append(
                    "point prevents an unnamed storm; name the "
                    f"cause and cap: '{opening.strip()[:80]}'")
        if kind == "recap":
            # Sample42 loop: "That is why" alone / a takeaway body
            # sliced before its object is incomplete.
            for loop_text in (narration, body):
                clean_loop = str(loop_text or "").strip()
                if re.match(r"that(?:'s| is) why\b", clean_loop,
                            re.IGNORECASE) and \
                        len(clean_loop.split()) < 7:
                    reasons.append(
                        "loop 'that is why' has no complete "
                        f"subject/verb/object: '{clean_loop[:80]}'")
        if kind in ("cta", "recap"):
            for bullet in (_field(scene, "bullets", ()) or ()):
                if not re.match(r"^\d+\s*[·.)]", str(bullet).strip()):
                    continue  # end-screen/nav labels, not choices
                label = re.sub(r"^\d+\s*[·.)]\s*", "",
                               str(bullet).strip())
                if re.fullmatch(r"\d+\s*/\s*\d+", label):
                    continue
                reasons += semantic_label_reasons(label, allow_one_word=True)
    reasons += comment_choice_reasons(scene_list)
    return list(dict.fromkeys(reasons))


def _field(scene, name: str, default=""):
    if isinstance(scene, dict):
        return scene.get(name, default)
    return getattr(scene, name, default)


_STRETCHED_CONSEQUENCE_RE = re.compile(
    r"\b(?:attackers?|hackers?|criminals?|thieves|scammers?)\b",
    re.IGNORECASE)
_SECURITY_CONTEXT_RE = re.compile(
    r"\b(?:security|password|phishing|scam|fraud|breach|stolen|"
    r"attack|hack|credential|malware|spam|spoof\w*|privacy|"
    r"tracking|surveillance|encrypt\w*|weak|expos\w*|risk|danger|fake|hotspot|leak\w*|stack trace|internal detail)\b", re.IGNORECASE)


def stretched_point_reasons(scenes: list) -> list[str]:
    """Sample22 point-3 defect: a numbered point that wanders into
    an attacker/security consequence the lesson never set up
    (username point 3: predictable numbers -> attackers guessing).
    The mechanism must stay grounded in the title/hook/other
    scenes; a security consequence is only grounded when the rest
    of the script is actually about security."""
    points = [s for s in scenes
              if str(_field(s, "kind", "")) == "point"]
    reasons: list[str] = []
    for scene in points:
        narration = _strip_lead(
            str(_field(scene, "narration", "") or ""))
        opening = narration.strip()
        if not _STRETCHED_CONSEQUENCE_RE.search(opening):
            continue
        context = " ".join(
            str(_field(other, field, "") or "")
            for other in scenes if other is not scene
            for field in ("narration", "heading", "body"))
        context += " " + " ".join(
            str(bullet) for other in scenes if other is not scene
            for bullet in (_field(other, "bullets", ()) or ()))
        if not _SECURITY_CONTEXT_RE.search(context):
            reasons.append(
                "stretched point consequence not grounded in the "
                f"lesson: '{opening[:70]}'")
    return reasons


# Sample23 hook-order ban: the hook used to end with a preview of
# the third takeaway ("Third: new names collide.") before point 1
# was ever taught. Viewers hear point 3 first, then 1, 2, 3 — the
# numbering stops meaning anything. The hook may state the belief /
# stakes / question; later points are taught only in their turn.
# Ordinary ordinal language is NOT a preview and stays legal:
# "third-party cookies", "one third of requests", "the third
# request fails" name no numbered point.
_LATER_ORDINAL = r"(?:second|third|fourth|fifth)"
_HOOK_PREVIEW_PATTERNS = (
    # Label form, incl. angle tag: "Third: ...", "Third (myth): ..."
    rf"\b{_LATER_ORDINAL}(?:\s*\([^)]*\))?\s*:",
    # Sentence-initial enumeration label: "Third. ...", "Third, ..."
    rf"(?:^|[.!?]\s+){_LATER_ORDINAL}\s*[.,]",
    # Named later point: "the third point/takeaway/step/...",
    # "the third one is ..."
    rf"\b{_LATER_ORDINAL}\s+(?:point|takeaway|step|rule|lesson|"
    rf"check|reason|thing|idea|one)\b",
    # "point three", "point 3", "number three"
    r"\bpoint\s+(?:two|three|four|five|[2-9])\b",
    r"\bnumber\s+(?:two|three|four|five)\b",
)
_HOOK_PREVIEW_RES = tuple(
    re.compile(p, re.IGNORECASE) for p in _HOOK_PREVIEW_PATTERNS)

_ORDINAL_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4,
                  "five": 5}


def hook_preview_reasons(scenes: list) -> list[str]:
    """Later-point preview in narration before point 1 (sample23).

    Every scene before the first point scene is checked (the hook
    above all); with no point scenes at all, hook scenes are still
    checked, since a "Third:" preview with no point 1 is worse, not
    better. Narration only: on-screen 1/2/3 chips are a roadmap,
    not a spoken preview.
    """
    first_point = next(
        (i for i, s in enumerate(scenes)
         if str(_field(s, "kind", "")) == "point"), None)
    if first_point is None:
        pre_point = [s for s in scenes
                     if str(_field(s, "kind", "")) == "hook"]
    else:
        pre_point = scenes[:first_point]
    reasons: list[str] = []
    for scene in pre_point:
        narration = str(_field(scene, "narration", "") or "")
        for pattern in _HOOK_PREVIEW_RES:
            match = pattern.search(narration)
            if match:
                kind = str(_field(scene, "kind", "") or "scene")
                reasons.append(
                    f"{kind} narration previews a later point "
                    f"before point 1: '{match.group(0).strip()}' "
                    f"in '{narration.strip()[:70]}' (sample23: "
                    "teach points in order, no 'Third:' hook "
                    "preview)")
                break
    return reasons


def _point_numbers(scene) -> dict[str, int]:
    """Point numbers a scene declares: heading/chapter, narration
    lead ("One. ..."), or progress bullet ("1 / 3")."""
    numbers: dict[str, int] = {}
    for field in ("heading", "chapter"):
        match = re.match(r"\s*(\d+)\s*[.)]",
                         str(_field(scene, field, "") or ""))
        if match:
            numbers[field] = int(match.group(1))
            break
    lead = re.match(r"\s*(one|two|three|four|five|[1-9])[.:]\s",
                    str(_field(scene, "narration", "") or ""),
                    re.IGNORECASE)
    if lead:
        token = lead.group(1).lower()
        numbers["narration"] = _ORDINAL_WORDS.get(
            token, int(token) if token.isdigit() else 0)
    for bullet in (_field(scene, "bullets", ()) or ()):
        match = re.match(r"\s*(\d+)\s*/\s*\d+\s*$", str(bullet))
        if match:
            numbers["bullet"] = int(match.group(1))
            break
    return numbers


def points_order_reasons(scenes: list) -> list[str]:
    """Numbered point scenes must run 1, 2, 3, ... in scene order.

    A point that declares a number (heading, narration lead, or
    progress bullet) must declare its own position, and all of its
    declarations must agree. Wholly unnumbered point scenes are
    left to the other gates; they cannot be out of order.
    """
    points = [s for s in scenes
              if str(_field(s, "kind", "")) == "point"]
    reasons: list[str] = []
    for position, scene in enumerate(points, start=1):
        numbers = _point_numbers(scene)
        if not numbers:
            continue
        declared = set(numbers.values())
        heading = str(_field(scene, "heading", "") or "")
        if len(declared) > 1:
            reasons.append(
                f"point at position {position} declares "
                f"conflicting numbers {numbers} ('{heading}')")
        elif declared != {position}:
            reasons.append(
                f"points out of order: point scene {position} is "
                f"numbered {declared.pop()} ('{heading}'), "
                f"expected {position}")
    return reasons


def hook_point_order_reasons(scenes: list) -> list[str]:
    """Sample23 combined gate: no hook preview + points in order."""
    return hook_preview_reasons(scenes) + points_order_reasons(scenes)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip())
    return [part.strip() for part in parts if part.strip()]


def _as_scene_list(scenes) -> list:
    if scenes is None:
        return []
    if isinstance(scenes, str):
        return [{"kind": "body", "narration": scenes}]
    if isinstance(scenes, dict) or hasattr(scenes, "narration"):
        return [scenes]
    return list(scenes)


# Compile-time lessons (TypeScript types) teach a checker, not a
# running system. Runtime-incident vocabulary in such a lesson is
# wrong-domain filler: mapped types do not cause timeouts, tenants
# or rollbacks. Explicit negation / compile-time-only framing is
# the correct way to say so and stays legal.
_COMPILE_TIME_RE = re.compile(
    r"\b(?:typescript|mapped|conditional|generics?|utility|keyof|"
    r"partial|readonly|type[-\s]level)\b", re.IGNORECASE)
_WRONG_DOMAIN_TERMS = (
    ("production traffic", r"\bproduction traffic\b"),
    ("traffic", r"\btraffic\b"),
    ("timeout", r"\btimeouts?\b"),
    ("tenant", r"\btenants?\b"),
    ("rollback", r"\brollbacks?\b"),
    ("CPU", r"\bcpu\b"),
    ("network latency", r"\bnetwork latency\b"),
    ("retries", r"\bretr(?:y|ies|ying)\b"),
    ("security review", r"\bsecurity review\b"),
    ("load test", r"\bload test(?:s|ing)?\b"),
)
_COMPILE_TIME_ALLOW_RE = re.compile(
    r"\b(?:no runtime|zero runtime|compile[-\s]time only|"
    r"never runs?|does not run|doesn't run|not a runtime|"
    r"no effect at runtime|nothing runs|erased (?:at|before) "
    r"runtime|types? (?:are )?erased)\b", re.IGNORECASE)
_NEGATION_WORDS = frozenset({
    "no", "never", "not", "without", "cannot", "can't", "doesn't",
    "won't", "isn't", "aren't", "impossible"})


def _negated_before(sentence: str, match_start: int) -> bool:
    before = re.findall(r"[a-z']+", sentence[:match_start].lower())
    return any(word in _NEGATION_WORDS for word in before[-5:])


def wrong_domain_reasons(title: str = "", category: str = "",
                         tags=None, narration="") -> list[str]:
    """Runtime-incident claims inside a compile-time lesson.

    Compile-time topics are detected from the TypeScript category
    or mapped/conditional/generic/utility/keyof/Partial/Readonly/
    type-level keywords in title/category/tags. In such a lesson,
    any sentence invoking traffic, timeouts, tenants, rollback,
    CPU, network latency, retries, a security review, load tests
    or production traffic is wrong-domain — unless the sentence
    explicitly negates it ("no runtime", "compile-time only",
    "never runs", "no timeouts can happen", ...). Non-compile-time
    topics return no reasons. ``narration`` may be raw text or a
    scene list.
    """
    if isinstance(tags, str):
        tag_text = tags
    else:
        tag_text = " ".join(str(tag) for tag in (tags or ()))
    haystack = " ".join(
        str(part or "") for part in (title, category, tag_text))
    if not _COMPILE_TIME_RE.search(haystack):
        return []
    if isinstance(narration, (list, tuple)):
        text = " ".join(
            str(_field(scene, "narration", "") or "")
            for scene in narration)
    else:
        text = str(narration or "")
    reasons: list[str] = []
    seen: set[tuple[str, str]] = set()
    for sentence in _sentences(text):
        if _COMPILE_TIME_ALLOW_RE.search(sentence):
            continue
        matched_labels: set[str] = set()
        for label, pattern in _WRONG_DOMAIN_TERMS:
            if label == "traffic" \
                    and "production traffic" in matched_labels:
                continue
            match = re.search(pattern, sentence, re.IGNORECASE)
            if not match:
                continue
            after = re.findall(
                r"[a-z']+", sentence[match.end():].lower())[:4]
            if _negated_before(sentence, match.start()) or any(
                    word in _NEGATION_WORDS for word in after):
                continue
            matched_labels.add(label)
            key = (label, sentence.lower())
            if key in seen:
                continue
            seen.add(key)
            reasons.append(
                "wrong-domain runtime claim in compile-time "
                f"lesson: '{label}' in '{sentence.strip()[:80]}'")
    return reasons


def fake_metric_reasons(scenes) -> list[str]:
    """Invented metrics: 'live results' and made-up % bars.

    A percentage in on-screen text (heading/body/bullets) is a
    metric bar with no source behind it; a percentage performance
    claim in narration ("92% faster") is the same invention spoken.
    Plain conceptual percentages in narration (an SLA target, a
    share of users) are not flagged."""
    reasons: list[str] = []
    for scene in _as_scene_list(scenes):
        visual_texts = [
            str(_field(scene, field, "") or "")
            for field in ("heading", "body")]
        visual_texts += [str(bullet) for bullet in
                         (_field(scene, "bullets", ()) or ())]
        narration = str(_field(scene, "narration", "") or "")
        for text in visual_texts + [narration]:
            if re.search(r"\blive results?\b", text, re.IGNORECASE):
                reasons.append(
                    "fake metric: 'live results' presented as "
                    f"measured data in '{text.strip()[:70]}'")
        for text in visual_texts:
            match = re.search(r"\b\d+(?:\.\d+)?\s*%", text)
            if match:
                reasons.append(
                    "fake metric: invented % bar text "
                    f"'{match.group(0)}' in '{text.strip()[:70]}'")
        match = re.search(
            r"\b\d+(?:\.\d+)?\s*(?:%|percent)\s+"
            r"(?:faster|slower|better|worse|improvement|accuracy|"
            r"success|results?)\b", narration, re.IGNORECASE)
        if match:
            reasons.append(
                "fake metric: invented percentage claim "
                f"'{match.group(0)}' in narration")
    return list(dict.fromkeys(reasons))


# Sentence endings that cannot complete a clause. Pronouns and
# phrasal-verb particles ("cache it", "opt in", "talked about")
# legitimately end sentences and are excluded; another/other/each
# are included because "...into another." / "...for each." is the
# truncated shape this gate exists to catch.
_SENTENCE_DANGLING = frozenset({
    "the", "a", "an", "and", "or", "but", "to", "of", "with",
    "which", "is", "are", "as", "can", "could", "will",
    "would", "should", "may", "might", "must", "was", "were",
    "be", "been", "being", "while", "when",
    "than", "that", "into", "from", "by", "your", "their", "our",
    "every", "if", "because",
    "unless", "whether"})

# Recap/checklist/CTA/roadmap scenes restate earlier points by
# design; they are excluded from the near-duplicate pool.
_RESTATE_KINDS = frozenset({"recap", "checklist", "cta", "roadmap"})


def narration_fragment_reasons(scenes) -> list[str]:
    """Fragment / repetition / fake-metric defects in narration.

    - sentences over five words ending on a dangling word
      (including another/other/each);
    - truncated recap/checklist labels (ellipsis or dangling end);
    - repeated near-duplicate sentences (>=6 words, content-word
      Jaccard similarity >= 0.65), recap-style restatement scenes
      excluded;
    - fake metrics (see fake_metric_reasons)."""
    scene_list = _as_scene_list(scenes)
    reasons: list[str] = []
    pool: list[tuple[str, set[str]]] = []
    for scene in scene_list:
        kind = str(_field(scene, "kind", "") or "")
        narration = str(_field(scene, "narration", "") or "")
        for sentence in _sentences(narration):
            words = sentence.rstrip(".!?").split()
            if len(words) > 5 and words:
                # "into a saturated." / "not CPU: backlog." — caps
                # stranding article+adjective or a one-word colon
                # tail are fragments, not complete trap/recap lines.
                if re.search(r"\b(?:a|an|the) \w+(?:ed|ous|ive|al)"
                             r"\s*[.!?]?$", sentence.strip(),
                             re.IGNORECASE) and not re.search(
                        r"\b(?:a|an|the) (?:rival|drive|signal|total|"
                        r"final|central|general|local|global|original|seed)"
                        r"\s*[.!?]?$", sentence.strip(),
                        re.IGNORECASE):
                    reasons.append(
                        "narration ends on article+adjective with "
                        f"no noun: '{sentence.strip()[:80]}'")
                colon = sentence.rfind(":")
                if colon > len(sentence) * 0.45 and re.search(
                        r":\s*[a-z]+\s*[.!?]?$", sentence.strip()):
                    reasons.append(
                        "narration ends on one-word colon tail: "
                        f"'{sentence.strip()[:80]}'")
                last = words[-1].strip(
                    ".,;:!?()[]\"'").lower()
                if (last in _SENTENCE_DANGLING
                        or sentence.lower().rstrip(".").endswith(
                            ("keys of another", "of another"))) and not (
                        sentence.strip().endswith("?")
                        or (last == "by" and len(words) > 1
                            and words[-2].lower() == "order")
                        or (last == "be" and " however " in
                            sentence.lower())):
                    reasons.append(
                        "narration sentence ends dangling on "
                        f"'{words[-1]}': '{sentence.strip()[:80]}'")
            if kind not in _RESTATE_KINDS and len(words) >= 6:
                content = content_words(sentence)
                if len(content) >= 4:
                    pool.append((sentence.strip(), content))
        if kind in ("recap", "checklist"):
            for bullet in (_field(scene, "bullets", ()) or ()):
                label = str(bullet).strip()
                if re.match(r"^\d+\s*/\s*\d+$", label):
                    continue  # progress chip, not a label
                label_reasons = [
                    reason for reason in label_fragment_reasons(label)
                    if "ellipsis" in reason
                    or reason.startswith("label ends on")]
                words = label.rstrip(".!?").split()
                if words and words[-1].strip(
                        ".,;:!?()[]").lower() in ("another", "other") \
                        and not label_reasons:
                    label_reasons.append(
                        f"label ends on '{words[-1]}'")
                for reason in label_reasons:
                    reasons.append(
                        f"truncated {kind} label '{label}': {reason}")
    duplicates: list[str] = []
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            first, first_words = pool[i]
            second, second_words = pool[j]
            union = first_words | second_words
            if not union:
                continue
            similarity = len(first_words & second_words) / len(union)
            if similarity >= 0.75:
                duplicates.append(
                    "repeated near-duplicate sentences "
                    f"(similarity {similarity:.2f}): "
                    f"'{first[:60]}' / '{second[:60]}'")
                if len(duplicates) >= 5:
                    break
        if len(duplicates) >= 5:
            break
    reasons += duplicates
    reasons += fake_metric_reasons(scene_list)
    return list(dict.fromkeys(reasons))



def natural_teaching_reasons(scenes: list, fmt: str = "short") -> list[str]:
    """Face-to-face teaching flow, not rushed fragments.

    Natural narration (user direction 2027-01-01) thinks through
    every bit: a concrete example/mechanism scene, complete points
    with causal links, direct address/signposting, breathable
    sentence lengths, and a concrete application before the CTA.
    Flagship Short: 30-45s, one idea, exactly three beats, proof,
    loop/application, exact outro. Concise complete sentences fit;
    narration is never rushed to fit.
    """
    scene_list = list(scenes or [])
    if fmt == "short" and len(scene_list) < 6:
        return []
    if fmt != "short" and len(scene_list) < 10:
        return []
    reasons: list[str] = []
    narration = " ".join(
        str(_field(s, "narration", "") or "") for s in scene_list)
    lowered = narration.lower()
    sentences = [s.strip() for s in re.split(
        r"(?<=[.!?])\s+", narration) if s.strip()]
    max_sentence = 30 if fmt == "short" else 34
    long_sentences = [s for s in sentences
                      if len(s.split()) > max_sentence]
    if long_sentences:
        reasons.append(
            f"narration sentence over {max_sentence} words is not "
            f"breathable face-to-face teaching: "
            f"'{long_sentences[0][:70]}'")
    points = [s for s in scene_list
              if str(_field(s, "kind", "")) == "point"]
    if fmt == "short":
        if len(scene_list) < 7:
            reasons.append(
                f"only {len(scene_list)} scenes; flagship Short "
                "needs hook, 3 beats, proof, loop and CTA")
        if not any(str(_field(s, "kind", "")) in
                   ("diagram", "code", "fact", "demo_output")
                   for s in scene_list):
            reasons.append(
                "no concrete example/mechanism scene; narration "
                "must show the idea happening, not only state it")
        for scene in points[:3]:
            text = str(_field(scene, "narration", "") or "")
            if len(text.split()) < 7:
                reasons.append(
                    "numbered beat too compressed for complete "
                    f"teaching ({len(text.split())} words): "
                    f"'{text[:70]}'")
        causal = len(re.findall(
            r"\b(?:because|so|therefore|that means|for example|"
            r"when|before|after|instead|watch|notice|which|while|"
            r"without|until|through)\b", lowered))
        if causal < 2:
            reasons.append(
                "beats lack causal/example links; explain why "
                "each step happens, not only what it is")
    direct = len(re.findall(
        r"\b(?:you|your|let's|ask yourself|notice|watch|try|"
        r"stay with me|here's why|in your own)\b", lowered))
    if direct < (2 if fmt == "short" else 5):
        reasons.append(
            "narration is not face-to-face: use direct address, "
            "signposting and a concrete viewer application")
    if fmt == "short":
        recap = next((str(_field(s, "narration", "") or "")
                      for s in scene_list
                      if str(_field(s, "kind", "")) == "recap"), "")
        if recap and not re.search(
                # Plural bridge subjects ("Developers call this a
                # pipeline") are the same concrete coding
                # application as the singular; the flagship loop
                # bridges curiosity back to coding by design.
                # A comparison loop's choose/when decision
                # criteria are the concrete application.
                r"\b(?:you|your|check|watch|notice|try|ask|choose|next time|code|coding|software|developers?|programmers?|engineers?|"
                r"in review|in production|in your editor)\b",
                recap, re.IGNORECASE):
            reasons.append(
                "recap lacks a concrete viewer application; end "
                "with what to check, watch or try")
    return list(dict.fromkeys(reasons))


def teaching_density_reasons(scenes: list, fmt: str = "short", *,
                             title: str | None = None,
                             category: str | None = None,
                             tags=None) -> list[str]:
    """Both formats teach concretely: no generic template filler,
    clear hook grammar, complete recap/hook labels, grounded
    points, no later-point hook preview and points in order
    (sample23). Shorts: three numbered points and a brief
    one-sentence recap (decision/bridge), never a repeat of all
    three points.

    When topic info is provided (any of title/category/tags, even
    empty), the wrong-domain, narration-fragment and fake-metric
    gates run too. Calls without the kwargs keep their previous
    behaviour exactly (backward compatible)."""
    reasons: list[str] = []
    narration = " ".join(str(_field(s, "narration", "") or "")
                         for s in scenes)
    lowered = narration.lower()
    for phrase in _META_FILLER:
        if phrase in lowered:
            reasons.append(f"meta filler: '{phrase}'")
    for pattern in generic_filler_hits(narration):
        reasons.append(f"generic filler: /{pattern}/")
    on_screen = " ".join(
        str(_field(scene, field, "") or "")
        for scene in scenes for field in ("body", "heading"))
    on_screen += " " + " ".join(
        str(bullet) for scene in scenes
        for bullet in (_field(scene, "bullets", ()) or ()))
    for pattern in generic_filler_hits(on_screen):
        reasons.append(f"generic filler on screen: /{pattern}/")
    if scenes:
        hook = scenes[0]
        for field in ("narration", "body", "heading"):
            reasons += hook_grammar_reasons(
                str(_field(hook, field, "") or ""))
        for bullet in (_field(hook, "bullets", ()) or ()):
            reasons += hook_grammar_reasons(str(bullet))
    for scene in scenes:
        if str(_field(scene, "kind", "")) in ("recap", "hook", "cta"):
            for bullet in (_field(scene, "bullets", ()) or ()):
                if re.match(r"^\d+\s*[·.)]", str(bullet)):
                    for reason in label_fragment_reasons(str(bullet)):
                        reasons.append(
                            f"truncated recap label '{bullet}': {reason}")
    reasons += stretched_point_reasons(scenes)
    reasons += comment_choice_reasons(scenes)
    reasons += semantic_completeness_reasons(scenes)
    # Trap/recap must teach, not restate a checklist template.
    for scene in scenes:
        kind = str(_field(scene, "kind", ""))
        if kind not in ("pitfall", "recap"):
            continue
        text = " ".join(str(_field(scene, f, "") or "")
                        for f in ("narration", "body"))
        if generic_filler_hits(text):
            reasons.append(
                f"{kind} scene is generic template filler: "
                f"'{text.strip()[:70]}'")
    # Sample23: no later-point preview in the hook, points in
    # order. Here (not only in quality.py) so script QA, which
    # calls teaching_density_reasons, enforces the same ban.
    reasons += hook_point_order_reasons(scenes)
    if title is not None or category is not None or tags is not None:
        reasons += wrong_domain_reasons(
            title or "", category or "", tags, narration)
        reasons += narration_fragment_reasons(scenes)
    if fmt == "short":
        points = [s for s in scenes
                  if str(_field(s, "kind", "")) == "point"]
        if len(points) != 3:
            reasons.append(
                f"flagship Short needs exactly 3 beats, "
                f"found {len(points)}")
        for scene in scenes:
            if str(_field(scene, "kind", "")) != "recap":
                continue
            recap = str(_field(scene, "narration", "") or "").strip()
            sentences = [s for s in re.split(
                r"(?<=[.!?])\s+", recap) if s.strip()]
            if len(sentences) > 2 or len(recap.split()) > 22:
                reasons.append(
                    "short loop/recap must be brief decision/bridge "
                    "plus concrete application, not a repeat "
                    f"({len(recap.split())} words, "
                    f"{len(sentences)} sentences)")
    return list(dict.fromkeys(reasons))


_ING_TO_THIRD = {
    "moving": "moves",
    "including": "includes",
    "trading": "trades",
    "changing": "changes", "hitting": "hits", "losing": "loses",
    "getting": "gets", "hiding": "hides", "assuming": "assumes",
    "being": "is", "letting": "lets", "making": "makes",
    "causing": "causes", "resulting": "results",
    "weakening": "weakens", "allowing": "allows",
    "drowning": "drowns", "slowing": "slows", "breaking": "breaks",
    "leaving": "leaves", "keeping": "keeps", "turning": "turns",
    "multiplying": "multiplies", "exceeding": "exceeds",
    "removing": "removes", "creating": "creates",
    "producing": "produces", "forcing": "forces",
    "inviting": "invites", "leaking": "leaks",
    "blocking": "blocks", "starving": "starves",
    "flooding": "floods", "corrupting": "corrupts",
    "letting": "lets", "aiding": "aids", "racing": "races",
    "overloading": "overloads", "watching": "watches",
    "exposing": "exposes", "hiding": "hides", "wasting": "wastes",
    "paying": "pays", "sending": "sends", "reading": "reads",
    "writing": "writes", "holding": "holds", "keeping": "keeps",
    "wrapping": "wraps", "giving": "gives", "cutting": "cuts",
    "reducing": "reduces", "accepting": "accepts",
    "obscuring": "obscures", "ensuring": "ensures",
    "requiring": "requires", "using": "uses", "securing": "secures",
    "featuring": "features", "measuring": "measures",
    "capturing": "captures", "configuring": "configures",
    "taking": "takes", "coming": "comes", "becoming": "becomes",
    "serving": "serves", "storing": "stores", "sharing": "shares",
    "forcing": "forces", "racing": "races", "caching": "caches",
    "limiting": "limits", "preventing": "prevents",
    "invalidating": "invalidates", "eroding": "erodes",
    "coupling": "couples", "delaying": "delays",
    "corrupting": "corrupts", "breaking": "breaks",
    "making": "makes", "leaking": "leaks", "wasting": "wastes",
    "creating": "creates", "paying": "pays",
    "cascading": "cascades", "pushing": "pushes",
}


def consequence_clause(pitfall: str) -> str:
    """Concrete consequence tail of a pitfall, as a sentence.

    Evergreen pitfalls are gerund mistakes with a consequence
    clause ("...whose bottleneck is downstream capacity",
    "..., which lets later handlers run early", "...and hitting a
    ReferenceError"). Point 3 / trap teach that consequence instead
    of repeating "Avoid <same gerund>" after the hook belief.
    Returns "" when no complete consequence can be extracted.
    """
    text = " ".join((pitfall or "").split()).rstrip(".")
    if not text:
        return ""
    # Explicit subject: the mistake itself, never a bare "That"
    # whose antecedent compression later strands ("That couples"
    # became a comment label in sample37).
    subject = re.split(r",|\s+and\s+(?:accidentally\s+)?\w+ing\b",
                       text, maxsplit=1)[0].strip()
    if 3 <= len(subject.split()) and \
            subject.split()[0].lower().endswith("ing"):
        words = subject.split()
        cut = len(words)
        for i, word in enumerate(words[2:], start=2):
            if word.lower() in ("inside", "with", "under", "for",
                                "to", "into", "across", "through",
                                "without", "before", "after"):
                cut = i
                break
        subject = " ".join(words[:min(cut, 5)])
    else:
        subject = "That mistake"
    # Relative / subordinate consequence clause.
    match = re.search(
        r",\s+(?:which|when|causing|resulting in|allowing|"
        r"weakening|losing)\s+(.+)$", text, re.IGNORECASE)
    if match:
        tail = match.group(1).strip()
        first = tail.split()[0].lower() if tail.split() else ""
        if first in _ING_TO_THIRD:
            tail = subject + " " + _ING_TO_THIRD[first] + tail[len(first):]
        elif first.endswith("ing"):
            stem = first[:-3]
            if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "aeiou":
                stem = stem[:-1]
            tail = subject + " " + stem + "s" + tail[len(first):]
        if len(tail.split()) >= 5:
            return tail[:1].upper() + tail[1:] + "."
    match = re.search(
        r",\s+(?:where|when)\s+(.+)$", text, re.IGNORECASE)
    if match and len(match.group(1).split()) >= 5:
        tail = match.group(1).strip()
        return tail[:1].upper() + tail[1:] + "."
    match = re.search(
        r",\s+(?:\w+ly\s+)?(\w+ing)\b\s*(.+)$", text,
        re.IGNORECASE)
    if match:
        verb = _ING_TO_THIRD.get(match.group(1).lower())
        if verb is None and match.group(1).lower().endswith("ing"):
            stem = match.group(1).lower()[:-3]
            if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "aeiou":
                stem = stem[:-1]
            verb = stem + ("es" if stem.endswith(("s", "x", "ch"))
                           else "s")
        rest = re.sub(r"\s+(?:then|accidentally|instead)$", "",
                      match.group(2).strip(), flags=re.IGNORECASE)
        if verb and len(rest.split()) >= 3:
            return f"{subject} {verb} {rest}."
    match = re.search(r"\s+whose\s+(.+)$", text, re.IGNORECASE)
    if match and len(match.group(1).split()) >= 4:
        tail = match.group(1).strip()
        return "The " + tail + "."
    match = re.search(
        r"\s+and\s+(?:accidentally\s+)?(\w+ing)\b\s*(.+)$",
        text, re.IGNORECASE)
    if match:
        verb = _ING_TO_THIRD.get(match.group(1).lower())
        rest = re.sub(r"\s+(?:then|accidentally|instead)$", "",
                      match.group(2).strip(), flags=re.IGNORECASE)
        if verb and len(rest.split()) >= 3:
            return f"{subject} {verb} {rest}."
    match = re.search(r"\s+so\s+(.+)$", text, re.IGNORECASE)
    if match and len(match.group(1).split()) >= 5:
        tail = match.group(1).strip()
        return tail[:1].upper() + tail[1:] + "."
    return ""


def checklist_voice_screen_reasons(scenes: list) -> list[str]:
    """Recap/checklist: spoken numbered count == on-screen bullets,
    and every on-screen item is spoken (caching Long review: voice
    counted 4 while the screen capped labels at 3)."""
    reasons: list[str] = []
    for scene in scenes:
        if str(_field(scene, "kind", "")) not in ("recap", "checklist"):
            continue
        bullets = [str(b).strip() for b in
                   (_field(scene, "bullets", ()) or ()) if str(b).strip()]
        bullets = [re.sub(r"^\d+\s*[·.)]\s*", "", b) for b in bullets]
        narration = str(_field(scene, "narration", "") or "")
        heading = str(_field(scene, "heading", "") or "").lower()
        numbered = re.findall(r"(?:^|\s)(\d+)\s*:\s*", narration)
        if "checklist" not in heading and not numbered:
            continue  # Short brief recap: labels visual, bridge spoken
        if bullets and numbered and len(numbered) != len(bullets):
            reasons.append(
                f"checklist voice/screen count mismatch: voice "
                f"{len(numbered)} vs screen {len(bullets)}")
        spoken = re.sub(r"[^a-z0-9]+", " ",
                        narration.lower().replace("n't", " not")
                        .replace("'re", " are").replace("'s", " is"))
        for bullet in bullets:
            words = [w for w in re.sub(r"[^a-z0-9]+", " ",
                                       bullet.lower()).split()
                     if len(w) > 2]
            if words and sum(w in spoken.split() for w in words) \
                    < max(1, len(words) - 1):
                reasons.append(
                    f"checklist item on screen but not spoken: "
                    f"'{bullet[:60]}'")
    return reasons


def intro_outro_exact_reasons(scenes: list, fmt: str) -> list[str]:
    """Exact flagship intro/outro, format-specific, no drift.

    Short: "Hi precious viewers." then the hook sentence at once.
    Long: the full exact daily-tech-insights intro. Both formats:
    comment question + labelled Comment 1/2/3, then the exact
    spoken outro; website/Instagram on screen + metadata only.
    """
    reasons: list[str] = []
    if not scenes:
        return ["missing scenes for intro/outro"]
    first = " ".join(str(_field(scenes[0], "narration", "") or "")
                     .split())
    if fmt == "short":
        expected = STANDARD_INTRO_SHORT
        if not first.startswith(expected):
            reasons.append(
                f"short intro must open exactly '{expected}' "
                "with the hook immediately after")
        else:
            rest = first[len(expected):].strip()
            if not rest:
                reasons.append(
                    "short hook missing after precious-viewers line")
            elif re.match(r"welcome to scalewithtech\b", rest,
                          re.IGNORECASE):
                reasons.append(
                    "short intro delays hook with welcome line; "
                    "precious line then hook only")
            elif re.match(r"(?:today|in this video|let's|here is|"
                          r"here's|first)\b", rest, re.IGNORECASE):
                reasons.append(
                    "short hook delayed by signpost after "
                    "precious-viewers line")
    else:
        expected = STANDARD_INTRO_LONG
        if not first.startswith(expected):
            reasons.append(
                f"long intro must open exactly '{expected}'")
    last = str(_field(scenes[-1], "narration", "") or "")
    reasons.extend(cta_reasons(last, fmt))
    if not last.rstrip().endswith(STANDARD_OUTRO):
        reasons.append(
            f"outro must end exactly '{STANDARD_OUTRO}'")
    return list(dict.fromkeys(reasons))


def code_syntax_reasons(code: str, language: str = "") -> list[str]:
    """Complete-code gate: balanced braces/parens/brackets, closed
    strings/comments, no truncated trailing operator/comma.

    Caching Long review: a code scene must be complete valid syntax,
    never a fragment with missing braces/parens. Language parsers
    (node --check, ast, json) run in script.check_code_syntax; this
    pure scanner covers every language including TypeScript/SQL.
    """
    text = str(code or "")
    if not text.strip():
        return ["empty code scene"]
    lang = (language or "").lower()
    pairs = {"(": ")", "[": "]", "{": "}"}
    closers = {v: k for k, v in pairs.items()}
    stack: list[str] = []
    i, n = 0, len(text)
    state = None  # ', ", `, //, /*, #
    template_depth: list[int] = []
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "//":
            if ch == "\n":
                state = None
            i += 1
            continue
        if state == "/*":
            if ch == "*" and nxt == "/":
                state = None
                i += 2
            else:
                i += 1
            continue
        if state == "#":
            if ch == "\n":
                state = None
            i += 1
            continue
        if state in ("'", '"'):
            if ch == "\\":
                i += 2
                continue
            if ch == state:
                state = None
            elif ch == "\n" and lang not in ("python", "sql"):
                return [f"unterminated {state} string in code"]
            i += 1
            continue
        if state == "`":
            if ch == "\\":
                i += 2
                continue
            if ch == "$" and nxt == "{":
                template_depth.append(len(stack))
                stack.append("{")
                state = None
                i += 2
                continue
            if ch == "`":
                state = None
            i += 1
            continue
        # Normal state.
        if ch == "/" and nxt == "/":
            state = "//"
            i += 2
            continue
        if ch == "/" and nxt == "*":
            state = "/*"
            i += 2
            continue
        if ch == "#" and lang in ("python", "sql", "bash", "shell"):
            state = "#"
            i += 1
            continue
        if ch in ("'", '"', "`"):
            # SQL '' escaped quote.
            if lang == "sql" and ch == "'" and nxt == "'":
                i += 2
                continue
            state = ch
            i += 1
            continue
        if ch in pairs:
            stack.append(ch)
        elif ch in closers:
            if not stack or stack[-1] != closers[ch]:
                return [f"unbalanced '{ch}' in code "
                        f"(no matching '{closers[ch]}')"]
            stack.pop()
            if template_depth and len(stack) == template_depth[-1]:
                template_depth.pop()
                state = "`"
        i += 1
    if state in ("'", '"', "`"):
        return [f"unterminated {state} string in code"]
    if state == "/*":
        return ["unterminated block comment in code"]
    if stack:
        return [f"unclosed '{stack[-1]}' in code "
                f"({len(stack)} delimiter(s) never closed)"]
    # Truncated tail: strip comments/strings crudely for last token.
    tail = re.sub(r"(?m)^\s*//[^\n]*$", "", text)
    tail = re.sub(r"/\*.*?\*/", "", tail, flags=re.DOTALL).strip()
    if tail and tail[-1] in ",+-*/%=<>!&|?:.\\":
        return [f"code ends truncated on '{tail[-1]}'"]
    if re.search(r"\b(?:function|if|for|while|class|return|const|"
                 r"let|var|await|new|typeof|instanceof)\s*$", tail):
        return ["code ends mid-statement (truncated)"]
    return []


# ---------------------------------------------------------------------------
# Flagship gate helpers: repeated labels / caption duplication / recap.
# Spam Short 5.5/10: the same three labels ("Message features scored /
# Model predicts junk / Folder decided") sat on screen for 62s, text
# slides duplicated the captions, and the recap repeated the recap.

def _norm_label(text) -> str:
    text = re.sub(r"^\d+\s*[·.)]\s*", "", str(text or "").strip())
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def repeated_label_reasons(scenes: list) -> list[str]:
    """Same bullet/label set on screen in 3+ scenes = template hold.

    Recap + CTA may share the comment meanings (2 scenes); hook +
    diagram + recap + CTA all carrying the identical three labels
    for the whole video is the spam-Short defect and rejects.
    Individual labels repeated as bullets in 4+ scenes also reject.
    """
    from collections import Counter
    set_counts: Counter = Counter()
    label_counts: Counter = Counter()
    for scene in scenes or []:
        labels = [_norm_label(b) for b in
                  (_field(scene, "bullets", ()) or ())]
        labels = [label for label in labels
                  if label and not re.fullmatch(r"\d+ \d+", label)]
        if len(labels) >= 2:
            set_counts[tuple(sorted(labels))] += 1
        for label in set(labels):
            label_counts[label] += 1
    reasons = []
    for label_set, count in set_counts.items():
        if count >= 3:
            reasons.append(
                f"same {len(label_set)} on-screen labels repeated in "
                f"{count} scenes: {'; '.join(label_set[:3])}")
    for label, count in label_counts.items():
        if count >= 4 and len(label.split()) >= 2:
            reasons.append(
                f"on-screen label '{label}' repeated in {count} scenes")
    return reasons


_CAPTION_STOPWORDS = frozenset(
    "the a an and or of to in on for with is are was were be been "
    "it its this that you your we our they their as at by from "
    "one two three".split())


def caption_body_duplication_reasons(scenes: list) -> list[str]:
    """Point body panel repeating the narration the captions carry.

    Burned captions always show (Camera review); de-dup therefore
    shortens the on-screen body to a brief clause when a mechanism
    mock is present. A body that is (near-)verbatim narration of
    10+ words, in a scene whose heading also repeats it, crowds the
    frame with the same sentence three times (spam 5.5/10).
    """
    reasons = []
    for scene in scenes or []:
        kind = str(_field(scene, "kind", ""))
        if kind not in ("point", "fact", "pitfall", "chapter"):
            continue
        body = str(_field(scene, "body", "") or "").strip()
        narration = str(_field(scene, "narration", "") or "")
        narration = re.sub(
            r"^(?:one|two|three|trap|fix)[.:]\s+", "", narration,
            flags=re.IGNORECASE)
        body_words = [w for w in _norm_label(body).split()
                      if w not in _CAPTION_STOPWORDS]
        if len(body_words) < 10:
            continue
        narr_words = {w for w in _norm_label(narration).split()
                      if w not in _CAPTION_STOPWORDS}
        if not narr_words:
            continue
        overlap = len(set(body_words) & narr_words) / len(set(body_words))
        heading = _norm_label(_field(scene, "heading", ""))
        heading_repeats = bool(heading) and heading in _norm_label(body)
        if overlap >= 0.9 and heading_repeats:
            reasons.append(
                f"{kind} body repeats narration verbatim and heading "
                f"repeats body (caption duplication/crowding): "
                f"'{body[:60]}'")
    return reasons


def recap_repeat_reasons(scenes: list) -> list[str]:
    """Recap must not re-list all three labels / repeat itself.

    Spam Short: 62s recap repeated the recap. Recap narration that
    enumerates the three diagram/recap labels again, or repeats a
    sentence already spoken in the recap, rejects. CTA bullets must
    be comment meanings, not the recap set verbatim when a recap
    already showed it AND the narration labels differ.
    """
    reasons = []
    scene_list = list(scenes or [])
    recap = next((s for s in scene_list
                  if str(_field(s, "kind", "")) == "recap"), None)
    if recap is None:
        return reasons
    narration = str(_field(recap, "narration", "") or "")
    # Long checklist is a spoken practice list, not a Short recap
    # repeat, when it carries 4+ items and labels appear nowhere else
    # (repeated_label_reasons gates that separately).
    if "checklist" in str(_field(recap, "heading", "")).lower() and \
            len(_field(recap, "bullets", ()) or ()) >= 4:
        labels = []
    else:
        labels = [_norm_label(b) for b in
                  (_field(recap, "bullets", ()) or ())]
    labels = [label for label in labels if len(label.split()) >= 2]
    spoken = _norm_label(narration)
    listed = [label for label in labels if label and label in spoken]
    if len(listed) >= 3:
        reasons.append(
            "recap narration re-lists all three labels "
            f"({'; '.join(listed[:3])})")
    sentences = [re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()
                 for s in re.split(r"(?<=[.!?])\s+", narration)
                 if len(s.split()) >= 5]
    if len(sentences) != len(set(sentences)):
        reasons.append("recap repeats its own sentence")
    return reasons
