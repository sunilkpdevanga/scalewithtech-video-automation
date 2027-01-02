"""Sample42 self-review FAIL regressions.

Mechanism was tiny, hook/first frame already showed the
overwritten stage, point 2 heading panel was absent/truncated,
proof said "choose when privacy matters", and the loop read as
the fragment "That is why".
"""

import unittest

from scalewithtech import quality, script as script_mod
from scalewithtech import storyboard, visuals
from scalewithtech.config import FORMATS
from scalewithtech.models import Scene
from scalewithtech.teaching_qa import semantic_completeness_reasons
from scalewithtech.topics import resolve_manual_topic


def _topic():
    topic, _ = resolve_manual_topic(
        "curiosity-deleted-files-recoverable")
    return topic


class TestSample42Script(unittest.TestCase):
    def test_authored_lines_complete_and_fit_protected(self):
        topic = _topic()
        script = script_mod.build_script(topic, "short")
        by_kind = {}
        for scene in script.scenes:
            by_kind.setdefault(scene.kind, []).append(scene)
        self.assertIn("still be there", by_kind["hook"][0].narration)
        self.assertEqual(
            [s.heading for s in by_kind["point"]],
            [f"{i + 1}. {h}" for i, h in enumerate(
                storyboard.DELETED_FILE_HEADINGS)])
        self.assertEqual(
            [s.body for s in by_kind["point"]],
            list(storyboard.DELETED_FILE_HEADINGS))
        self.assertEqual(by_kind["diagram"][0].narration,
                         storyboard.DELETED_FILE_PROOF)
        self.assertNotIn("choose when",
                         by_kind["diagram"][0].narration.lower())
        self.assertIn("file-system code separates pointers",
                      by_kind["recap"][0].body)
        self.assertGreaterEqual(
            len(by_kind["recap"][0].body.split()), 7)
        self.assertTrue(
            script_mod.qa_script(script, topic)["passed"])
        self.assertTrue(quality.qa_script_content(
            script, fmt="short", topic=topic)["passed"])
        self.assertLessEqual(script.estimated_seconds(), 45.0)

    def test_semantic_qa_rejects_sample42_lines(self):
        bad = [
            Scene(kind="diagram", heading="See it happen",
                  narration="Choose stopping when recovery "
                            "matters; choose when privacy matters."),
            Scene(kind="diagram", heading="See it happen",
                  narration="Choose stopping when recovery "
                            "matters; choose secure when privacy "
                            "matters."),
            Scene(kind="point",
                  heading="2. Blocks remain free until a "
                          "recovery scan finds",
                  body="Blocks remain free until a recovery scan",
                  narration="Two. Blocks stay free."),
            Scene(kind="point",
                  heading="3. files overwrite blocks; "
                          "recovery is gone",
                  body="files overwrite blocks; recovery is gone",
                  narration="Three. Files overwrite blocks."),
            Scene(kind="recap", heading="Loop", body="That is why",
                  narration="That is why."),
        ]
        for scene in bad:
            self.assertTrue(
                semantic_completeness_reasons([scene]),
                scene.narration)


class TestSample42StageSync(unittest.TestCase):
    def test_hook_pointer_proof_scan_overwrite_recap_scan(self):
        topic = _topic()
        script = script_mod.build_script(topic, "short")
        spec = FORMATS["short"]
        stages = []
        boxes = []
        for i, scene in enumerate(script.scenes):
            anim = visuals.SceneAnimator(
                scene, spec, topic, i, len(script.scenes), 5.0)
            if anim.ui_mock:
                stages.append((scene.kind, anim.ui_mock["stage"]))
                boxes.append((scene.kind, anim.ui_mock["box"]))
        self.assertEqual(
            stages,
            [("hook", 1), ("point", 1), ("point", 2),
             ("point", 3), ("diagram", 4), ("recap", 2)])
        content_h = spec.height * 0.50
        for kind, box in boxes:
            if kind in ("hook", "point"):
                # Large mechanism stage, not the tiny sample42 strip.
                self.assertGreater(box[3] - box[1], content_h * 0.55,
                                   kind)
                self.assertGreater(box[2] - box[0],
                                   spec.width * 0.65, kind)

    def test_first_frame_not_overwritten(self):
        topic = _topic()
        script = script_mod.build_script(topic, "short")
        anim = visuals.SceneAnimator(
            script.scenes[0], FORMATS["short"], topic, 0,
            len(script.scenes), 5.0)
        first = anim.frame(0.05)
        # Violet NEW blocks / red gone status must not dominate
        # frame one; cyan DATA + index pointer stage instead.
        crop = first.crop(anim.ui_mock["box"]).resize((394, 296))
        pixels = list(crop.getdata())
        # DATA block fill vs NEW (overwritten) block fill.
        data = sum(1 for px in pixels if px == (16, 40, 56))
        new = sum(1 for px in pixels if px == (52, 36, 84))
        self.assertGreater(data, 1000)
        self.assertEqual(new, 0)


if __name__ == "__main__":
    unittest.main()
