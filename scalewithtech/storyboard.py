"""Real-time mechanism storyboards (pure stdlib contract).

User invariant (2027-01-02, Camera Translation 4/10): when the
lesson is a physical / real-world mechanism, the video must SHOW
that mechanism step by step in real time — phone camera scanning a
foreign sign, OCR boxes locking onto words, translation morphing
in place — never a generic dashboard/App mock ("Today 99%") with
text slides around it. The thumbnail/first frame shows the same
mechanism, not a dashboard.

This module is the shared contract: visuals.py renders the
storyboard kinds, script.py narrates the steps, metadata.py picks
the mechanism thumbnail hook, quality.py / script QA enforce it.
A physical-mechanism topic whose scenes route to a generic mock
(phone/chart/settings/chat/browser dashboard) fails QA.
"""

from __future__ import annotations

import re

# Generic dashboard/App mocks: banned for physical mechanisms.
GENERIC_MOCK_KINDS = frozenset(
    {"phone", "chart", "settings", "chat", "browser", "signup"})

# Camera/OCR/translation: the named 4/10 defect. Any two signals
# (or the slug) select the dedicated storyboard.
_CAMERA_OCR_SIGNALS = (
    "camera translation", "translate camera", "ocr",
    "text recognition", "read signs", "foreign sign",
    "foreign text", "sign translation", "live translate",
    "lens translate", "scan text", "scanning text",
)

# Physical / real-world mechanism families. A topic matching one
# of these must animate its actual mechanism (input object ->
# sensing/processing steps -> visible result), storyboarded from
# its own diagram chain, instead of a generic app dashboard.
_PHYSICAL_FAMILIES = (
    ("camera", ("camera", "photo", "lens", "sensor", "image",
                "picture", "video call", "selfie")),
    ("face", ("face unlock", "fingerprint", "biometric", "iris")),
    ("location", ("gps", "location", "maps", "navigation",
                  "satellite", "compass")),
    ("radio", ("wifi", "wi-fi", "bluetooth", "5g", "4g", "signal",
               "antenna", "nfc", "airplane mode")),
    ("power", ("battery", "charging", "charger", "wireless charging",
               "power bank")),
    ("audio", ("microphone", "speaker", "headphone", "earbud",
               "noise cancelling", "voice assistant", "hearing")),
    ("display", ("screen", "display", "brightness", "refresh rate",
                 "oled", "pixel", "touchscreen")),
    ("device", ("phone", "smartwatch", "wearable", "drone",
                "robot", "printer", "keyboard", "mouse")),
    ("home", ("thermostat", "doorbell", "smart lock", "fridge",
              "washing machine", "air conditioner", "microwave")),
    ("vehicle", ("electric car", "ev charging", "self-driving",
                 "autopilot", "brake", "engine")),
    ("body", ("heart rate", "sleep tracking", "step counter",
              "blood oxygen", "fitness tracker")),
)

# Step-by-step camera-translation storyboard: each step is a
# visible real-time animation beat AND a narrated teaching beat.
CAMERA_OCR_STEPS = (
    ("scan_sign", "Phone camera scans the foreign sign",
     ("scan", "camera", "sign")),
    ("detect_boxes", "OCR boxes lock onto each word",
     ("box", "boxes", "ocr", "detect")),
    ("read_characters", "Letter shapes become digital characters",
     ("character", "letter", "recognis", "recogniz")),
    ("translate_meaning", "Meaning is translated with context",
     ("translat", "meaning", "language")),
    ("morph_in_place", "Translation morphs over the sign in place",
     ("morph", "redraw", "in place", "over the")),
    ("offline_pack", "Downloaded language pack works offline",
     ("offline", "language pack", "downloaded")),
)

CAMERA_OCR_HOOK = "Watch sign rewrite itself in your language — offline?"
CAMERA_OCR_THUMBNAIL = "SIGN REWRITES ITSELF"
CAMERA_OCR_COMMENT = "What surprised?"
CAMERA_OCR_COMMENT_LABELS = (
    "OCR boxes", "meaning translation", "offline pack")
CAMERA_OCR_APPLICATION = (
    "Next trip, point camera; watch sign rewrite.")

# Spam filter: flagship review 5.5/10 (2027-01-02). Same three
# labels repeated for 62s, no email ever shown. Authored real-time
# storyboard: email arrives -> signals light -> example score meter
# climbs to 92 -> flies to Junk -> OTP misclassified -> rescue.
_SPAM_SIGNALS = (
    "spam filter", "spam folder", "junk mail", "junk folder",
    "email spam", "spam score", "not spam",
)
SPAM_FILTER_STEPS = (
    ("email_arrives", "A real email arrives in the inbox",
     ("email", "arrives", "inbox")),
    ("signals_light", "Sender, authentication, links and wording "
     "signals light up",
     ("signal", "sender", "authentication", "link", "wording")),
    ("score_meter", "Example spam score climbs to 92 percent",
     ("score", "92", "percent", "probability", "threshold")),
    ("flies_to_junk", "The message flies into Junk, not Inbox",
     ("junk", "folder", "flies", "lands")),
    ("otp_misclassified", "A real OTP mail can be misclassified",
     ("otp", "misclassif", "borderline", "false positive")),
    ("rescue_retrain", "Mark Not spam to rescue it and retrain",
     ("not spam", "rescue", "retrain", "marking", "reported")),
)
SPAM_FILTER_HOOK = "Why did email land in Junk? Rescue follows."
SPAM_FILTER_THUMBNAIL = "92% SPAM? JUNK!"
SPAM_FILTER_COMMENT = "What first?"
SPAM_FILTER_COMMENT_LABELS = (
    "checking Junk", "verifying sender", "reporting spam")
SPAM_FILTER_APPLICATION = "Check Junk before resending expected mail."

# Notification system design: sample37 self-review FAIL. The
# evergreen compression spoke noun piles ("systems events",
# "that couples") over a generic chat mock. Authored mechanism:
# event -> queue -> channel choice -> dedupe/rate cap -> retry
# with backoff -> dead-letter queue, with real proof code.
_NOTIFICATION_SIGNALS = (
    "notification system", "notification systems",
    "notification service", "notification design",
    "push email sms", "dead-letter queue", "dead letter queue")
NOTIFICATION_STEPS = (
    ("event_queued", "Checkout queues one notification event",
     ("queue", "queued", "event")),
    ("channel_choice", "Workers choose push, email, or SMS",
     ("push", "email", "sms", "channel")),
    ("dedupe_event", "Event ID deduplication drops duplicates",
     ("dedupe", "deduplication", "duplicate", "event id")),
    ("rate_cap", "Per-user rate cap prevents notification storms",
     ("rate cap", "per user", "cap")),
    ("retry_backoff", "Provider failures retry with backoff",
     ("retry", "retries", "backoff")),
    ("dead_letter", "Poison jobs park in the dead-letter queue",
     ("dead-letter", "dead letter", "dlq", "poison")),
)
NOTIFICATION_HOOK = "One slow email provider can stall checkout."
NOTIFICATION_THUMBNAIL = "QUEUE IT. DON'T WAIT"
NOTIFICATION_COMMENT = "Which safeguard first?"
NOTIFICATION_COMMENT_LABELS = (
    "queueing events", "deduping duplicates",
    "capping notifications")
NOTIFICATION_APPLICATION = (
    "Check your queue before providers slow checkout.")

# Deleted files: sample39 self-review FAIL. The word "index" in
# "index entry pointing to data" routed every scene to the generic
# users-database "Saved" mock — text slides, no file ever shown.
# Authored mechanism: file blocks + index pointer -> delete removes
# the pointer -> blocks remain, marked free -> recovery scan finds
# them -> a new file overwrites the blocks -> recovery is gone.
_DELETED_FILE_SIGNALS = (
    "deleted file", "deleted files", "delete a file",
    "file recovery", "recover deleted", "data recovery",
    "recycle bin", "emptying the trash", "secure erasure",
    "overwrite destroys recovery", "undelete",
)
DELETED_FILE_STEPS = (
    ("file_blocks", "File lives as blocks on the drive",
     ("block", "blocks", "drive", "file")),
    ("index_pointer", "Index entry points to those blocks",
     ("index", "pointer", "points", "entry")),
    ("delete_pointer", "Delete removes the pointer, not blocks",
     ("delete", "deletion", "removes", "removed")),
    ("blocks_remain", "Blocks remain, space marked free",
     ("remain", "remains", "marked free", "reusable",
      "lingers", "survive")),
    ("recovery_scan", "Recovery scan finds the orphan blocks",
     ("recovery scan", "scan", "recover", "recovered",
      "recovery")),
    ("overwrite_gone", "New file overwrites blocks; recovery gone",
     ("overwrite", "overwrites", "overwritten", "new file",
      "new files", "gone")),
)
DELETED_FILE_HOOK = "Deleted it? Blocks may still be there."
DELETED_FILE_THUMBNAIL = "DELETED ≠ GONE"
DELETED_FILE_COMMENT = "What surprised?"
DELETED_FILE_COMMENT_LABELS = (
    "pointer removed", "blocks remain", "overwrite destroys")
DELETED_FILE_APPLICATION = (
    "Stop using the drive; scan before overwriting.")
# Sample42: authored Short lines are complete and fit-protected.
# Compression had produced "choose when privacy matters", a
# heading ending "scan finds", lowercase "files overwrite" and
# a loop takeaway that read as the fragment "That is why".
DELETED_FILE_BEATS = (
    "Delete removes the pointer, not the blocks.",
    "Blocks stay free until recovery scans find them.",
    "New files overwrite blocks; recovery ends.")
DELETED_FILE_HEADINGS = (
    "Pointer removed, blocks stay",
    "Free blocks can be scanned",
    "Overwrite ends recovery")
DELETED_FILE_PROOF = (
    "Choose stopping when recovery matters; "
    "choose erasure when privacy matters.")
DELETED_FILE_LOOP = (
    "That is why file-system code separates pointers "
    "from blocks.")

# Authored mechanism storyboards stage ONE mechanism across scenes
# (each point stage emphasises its own beat), so repeating their
# kind is the design. Generic mocks have no stages: the same
# generic mock in (nearly) every scene is the sample39 defect.
AUTHORED_MECHANISM_KINDS = frozenset({
    "camera_ocr", "spam_filter", "notification_system",
    "deleted_files", "storage", "physical", "autoscale", "cache"})
# Dashboard/App stock pictures. Diagram/transform/timer/debounce/
# test are staged mechanism mocks whose labels and stages change
# per beat, so repeating those kinds is not the sample39 defect.
GENERIC_VISUAL_KINDS = frozenset({
    "phone", "chart", "settings", "chat", "browser", "signup",
    "database"})

# The users-database "Saved" mock is only honest for a database
# lesson. A bare "index" (file-system index entry), "storage",
# "record" or "identity" mention must never summon it (sample39).
_DATABASE_TOPIC_SIGNALS = (
    "database", "sql", "postgres", "postgresql", "mysql",
    "sqlite", "mongodb", "primary key", "foreign key",
    "unique constraint", "database index", "database table",
    "database query", "database transaction", "table scan",
    "index scan", "query planner", "normalisation",
    "normalization", "acid transaction",
)


def _field(obj, name, default=""):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _topic_text(topic) -> str:
    parts = [
        str(_field(topic, "slug", "") or "").replace("-", " "),
        str(_field(topic, "title", "") or ""),
        str(_field(topic, "category", "") or ""),
        str(_field(topic, "domain", "") or ""),
        " ".join(str(t) for t in (_field(topic, "tags", ()) or ())),
        " ".join(str(d) for d in (_field(topic, "diagram", ()) or ())),
        str(_field(topic, "hook", "") or ""),
    ]
    return " ".join(parts).lower()


def _hits(signals, text) -> int:
    return sum(1 for s in signals
               if re.search(r"\b" + re.escape(s) + r"\b", text))


def is_spam_filter(topic) -> bool:
    slug = str(_field(topic, "slug", "") or "")
    if "spam-filter" in slug or "spam_filter" in slug:
        return True
    text = _topic_text(topic)
    return _hits(_SPAM_SIGNALS, text) >= 2 or (
        "spam" in text and ("email" in text or "inbox" in text
                            or "junk" in text))


def is_notification_system(topic) -> bool:
    slug = str(_field(topic, "slug", "") or "")
    if "notification-system" in slug or \
            "notification_system" in slug:
        return True
    text = _topic_text(topic)
    return _hits(_NOTIFICATION_SIGNALS, text) >= 1 and (
        "notification" in text)


def is_deleted_files(topic) -> bool:
    slug = str(_field(topic, "slug", "") or "")
    if "deleted-file" in slug or "deleted_file" in slug or \
            "file-recovery" in slug or "recover-deleted" in slug:
        return True
    text = _topic_text(topic)
    return _hits(_DELETED_FILE_SIGNALS, text) >= 1 and (
        "delet" in text or "recover" in text)


def is_database_topic(topic) -> bool:
    """True only for a genuine database lesson (sample39 gate).

    Title/tags/slug decide: a file-system "index entry" or a
    username "identity" mention inside another lesson is not a
    database topic and must not render the users-database mock."""
    if topic is None:
        return False
    if is_deleted_files(topic):
        return False
    title_tags = " ".join([
        str(_field(topic, "title", "") or ""),
        " ".join(str(t) for t in (_field(topic, "tags", ()) or ())),
        str(_field(topic, "slug", "") or "").replace("-", " "),
        str(_field(topic, "category", "") or ""),
    ]).lower()
    return _hits(_DATABASE_TOPIC_SIGNALS, title_tags) >= 1


def is_camera_ocr(topic) -> bool:
    slug = str(_field(topic, "slug", "") or "")
    if "translate-camera" in slug or "camera-translat" in slug:
        return True
    text = _topic_text(topic)
    return _hits(_CAMERA_OCR_SIGNALS, text) >= 2 or (
        "camera" in text and "translat" in text)


def physical_family(topic) -> str:
    """Physical mechanism family for a topic, or '' for pure code.

    Curiosity topics are everyday mechanisms by construction; a
    coding topic only counts when its own title/tags name a
    physical device/sensor (a React lesson mentioning "phone" in
    passing must not hijack the storyboard)."""
    if topic is None:
        return ""
    if is_spam_filter(topic):
        return "email"
    if is_camera_ocr(topic):
        return "camera"
    if is_notification_system(topic):
        return "notification"
    if is_deleted_files(topic):
        return "files"
    text = _topic_text(topic)
    curiosity = str(_field(topic, "content_kind", "") or "") == \
        "curiosity"
    title_tags = " ".join([
        str(_field(topic, "title", "") or ""),
        " ".join(str(t) for t in (_field(topic, "tags", ()) or ())),
        str(_field(topic, "slug", "") or "").replace("-", " "),
    ]).lower()
    for family, signals in _PHYSICAL_FAMILIES:
        if curiosity and _hits(signals, text):
            return family
        if not curiosity and _hits(signals, title_tags) >= 2:
            return family
    return "everyday" if curiosity else ""


def storyboard_for(topic) -> dict | None:
    """Mechanism storyboard for a topic, or None for pure code.

    Steps are ordered visible beats. Camera translation gets its
    authored six-step storyboard; other physical topics derive
    theirs from the authored diagram chain (input -> mechanism ->
    result) so every curiosity/coding-device lesson animates its
    own mechanism instead of a dashboard."""
    if topic is None:
        return None
    if is_spam_filter(topic):
        return {
            "kind": "spam_filter",
            "family": "email",
            "steps": [
                {"id": sid, "label": label, "keywords": list(kw)}
                for sid, label, kw in SPAM_FILTER_STEPS],
            "hook_line": SPAM_FILTER_HOOK,
            "thumbnail_text": SPAM_FILTER_THUMBNAIL,
            "comment_question": SPAM_FILTER_COMMENT,
            "comment_labels": list(SPAM_FILTER_COMMENT_LABELS),
            "application_line": SPAM_FILTER_APPLICATION,
            "thumbnail_kind": "spam_filter",
        }
    if is_notification_system(topic):
        return {
            "kind": "notification_system",
            "family": "notification",
            "steps": [
                {"id": sid, "label": label, "keywords": list(kw)}
                for sid, label, kw in NOTIFICATION_STEPS],
            "hook_line": NOTIFICATION_HOOK,
            "thumbnail_text": NOTIFICATION_THUMBNAIL,
            "comment_question": NOTIFICATION_COMMENT,
            "comment_labels": list(NOTIFICATION_COMMENT_LABELS),
            "application_line": NOTIFICATION_APPLICATION,
            "thumbnail_kind": "notification_system",
        }
    if is_deleted_files(topic):
        return {
            "kind": "deleted_files",
            "family": "files",
            "steps": [
                {"id": sid, "label": label, "keywords": list(kw)}
                for sid, label, kw in DELETED_FILE_STEPS],
            "hook_line": DELETED_FILE_HOOK,
            "thumbnail_text": DELETED_FILE_THUMBNAIL,
            "comment_question": DELETED_FILE_COMMENT,
            "comment_labels": list(DELETED_FILE_COMMENT_LABELS),
            "application_line": DELETED_FILE_APPLICATION,
            "proof_line": DELETED_FILE_PROOF,
            "loop_line": DELETED_FILE_LOOP,
            "thumbnail_kind": "deleted_files",
        }
    if is_camera_ocr(topic):
        return {
            "kind": "camera_ocr",
            "family": "camera",
            "steps": [
                {"id": sid, "label": label, "keywords": list(kw)}
                for sid, label, kw in CAMERA_OCR_STEPS],
            "hook_line": CAMERA_OCR_HOOK,
            "thumbnail_text": CAMERA_OCR_THUMBNAIL,
            "comment_question": CAMERA_OCR_COMMENT,
            "comment_labels": list(CAMERA_OCR_COMMENT_LABELS),
            "application_line": CAMERA_OCR_APPLICATION,
            "thumbnail_kind": "camera_ocr",
        }
    family = physical_family(topic)
    if not family:
        return None
    diagram = [str(d).strip()
               for d in (_field(topic, "diagram", ()) or ())
               if str(d).strip()]
    points = [str(p).strip()
              for p in (_field(topic, "points", ()) or ())
              if str(p).strip()]
    labels = diagram[:3] or [p.rstrip(".") for p in points[:3]]
    if len(labels) < 3:
        labels = (labels + ["Input arrives", "Mechanism runs",
                            "Result lands"])[:3]
    steps = [{"id": "observe_input",
              "label": "Real input appears on screen",
              "keywords": []}]
    for i, label in enumerate(labels):
        words = [w for w in re.findall(r"[a-z]+", label.lower())
                 if len(w) > 3][:3]
        steps.append({"id": f"step_{i + 1}", "label": label,
                      "keywords": words})
    steps.append({"id": "visible_result",
                  "label": "Visible result lands",
                  "keywords": []})
    return {
        # Named physical families get the physical storyboard
        # renderer; other everyday topics storyboard through the
        # mechanism diagram (signup/username stories keep theirs).
        "kind": "physical" if family != "everyday" else "diagram",
        "family": family,
        "steps": steps,
        "hook_line": "",
        "thumbnail_text": "",
        "comment_question": "",
        "comment_labels": [],
        "application_line": "",
        "thumbnail_kind": "physical" if family != "everyday"
        else "diagram",
    }


def expected_mock_kind(topic, scene=None) -> str:
    """Storyboard mock kind a scene must render, or '' if free."""
    board = storyboard_for(topic)
    if board is None:
        return ""
    kind = str(_field(scene, "kind", "") or "") if scene else ""
    if kind in ("code", "demo_code", "demo_output", "cta"):
        return ""
    return board["kind"]


def storyboard_reasons(topic, scenes, mock_kinds=None) -> list[str]:
    """QA reasons a physical-mechanism script is not storyboarded.

    Enforces: storyboard exists with >=4 ordered steps; every
    keyworded step is narrated/shown somewhere in the script
    (scan -> boxes -> OCR -> translate -> morph -> offline);
    no scene routes to a generic dashboard/App mock when the
    caller supplies the renderer's mock kinds."""
    board = storyboard_for(topic)
    if board is None:
        return []
    reasons: list[str] = []
    steps = board["steps"]
    if len(steps) < 4:
        reasons.append(
            f"mechanism storyboard has {len(steps)} steps, "
            "needs >=4 step-by-step beats")
    scene_list = list(scenes or [])
    haystack = " ".join(
        " ".join([
            str(_field(s, "heading", "") or ""),
            str(_field(s, "body", "") or ""),
            str(_field(s, "narration", "") or ""),
            " ".join(str(b) for b in
                     (_field(s, "bullets", ()) or ())),
        ]) for s in scene_list).lower()
    for step in steps:
        keywords = step.get("keywords") or []
        if keywords and not any(kw in haystack for kw in keywords):
            reasons.append(
                f"storyboard step '{step['id']}' "
                f"({step['label']}) is never narrated or shown")
    if mock_kinds and board["kind"] in ("camera_ocr", "physical",
                                         "spam_filter",
                                         "notification_system",
                                         "deleted_files"):
        for i, kind in enumerate(mock_kinds):
            if kind in GENERIC_MOCK_KINDS:
                reasons.append(
                    f"scene {i + 1} routes to generic dashboard "
                    f"mock '{kind}' for a physical mechanism "
                    f"(needs '{board['kind']}')")
    return list(dict.fromkeys(reasons))


def visual_variety_reasons(topic, scenes, mock_kinds) -> list[str]:
    """QA reasons the rendered visuals lack variety (sample39).

    ``mock_kinds`` is the renderer's per-scene mock kind, aligned
    with ``scenes`` (code/demo/CTA scenes may carry "" or their
    own kind and are ignored). Two defects fail:

    - the users-database mock appears for a topic that is not a
      database lesson (a file "index entry" is not a database);
    - one GENERIC mock kind fills (nearly) every visual scene —
      text slides over the same stock picture. Authored mechanism
      storyboards (spam/camera/deleted-files/...) stage one
      mechanism beat by beat, so their repetition is exempt.
    """
    kinds = [str(k or "") for k in (mock_kinds or [])]
    scene_list = list(scenes or [])
    visual = []
    for i, kind in enumerate(kinds):
        scene_kind = str(_field(
            scene_list[i], "kind", "") or "") if i < len(scene_list) \
            else ""
        if scene_kind in ("code", "demo_code", "demo_output",
                          "cta", "roadmap"):
            continue
        if kind:
            visual.append(kind)
    reasons: list[str] = []
    counts: dict[str, int] = {}
    for kind in visual:
        counts[kind] = counts.get(kind, 0) + 1
    # A single database scene inside another lesson can be honest
    # (identity registry, pagination rows); the users/Saved table
    # DOMINATING a non-database lesson is the sample39 defect.
    if counts.get("database", 0) >= 3 and visual and \
            counts["database"] / len(visual) >= 0.5 and \
            not is_database_topic(topic):
        reasons.append(
            "database mock dominates a non-database topic "
            "(users/Saved table is not this lesson's mechanism)")
    if len(visual) >= 4:
        kind, count = max(counts.items(), key=lambda kv: kv[1])
        # A topic-relevant mock staging its own mechanism beat by
        # beat (browser lesson in a browser, signup lesson on the
        # signup form) is variety of stages, not a stock picture.
        if kind in GENERIC_VISUAL_KINDS and count >= 4 and \
                count / len(visual) >= 0.8 and \
                not _mock_kind_relevant(kind, topic):
            reasons.append(
                f"generic mock '{kind}' fills {count}/"
                f"{len(visual)} visual scenes and is not this "
                "topic's mechanism — same stock picture behind "
                "every beat, no visual variety")
    return list(dict.fromkeys(reasons))


_MOCK_KIND_TOPIC_SIGNALS = {
    "browser": ("browser", "http", "https", "dns", "website",
                "web page", "webpage", "url", "internet", "web",
                "api", "server", "captcha", "cookie", "cookies",
                "search", "font", "fonts", "web font"),
    "signup": ("username", "password", "account", "login",
               "log in", "sign up", "signup", "register",
               "authentication", "two-factor", "phishing",
               "credential", "identity"),
    "phone": ("phone", "camera", "video", "photo", "mobile",
              "screen", "subtitle", "deepfake", "app"),
    "chat": ("message", "messages", "email", "chat", "inbox",
             "social", "recommendation", "recommendations",
             "notification", "spam"),
    "settings": ("settings", "permission", "privacy", "toggle",
                 "dark mode", "preference"),
    "chart": ("percent", "percentage", "benchmark", "measured"),
    "database": _DATABASE_TOPIC_SIGNALS,
}


def _mock_kind_relevant(kind, topic) -> bool:
    if topic is None:
        return False
    if kind == "database":
        return is_database_topic(topic)
    signals = _MOCK_KIND_TOPIC_SIGNALS.get(kind, ())
    text = " ".join([
        str(_field(topic, "title", "") or ""),
        " ".join(str(t) for t in (_field(topic, "tags", ()) or ())),
        str(_field(topic, "slug", "") or "").replace("-", " "),
        str(_field(topic, "category", "") or ""),
    ]).lower()
    return _hits(signals, text) >= 1
