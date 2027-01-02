"""Long18 self-review FAIL regressions.

WRONG clipped by the mock, generic browser search mock
("how does this work / First result"), headings truncated
("Run it: the"), and an empty payoff scene of nav labels.
"""

import unittest

from scalewithtech import quality, script as script_mod, visuals
from scalewithtech.config import FORMATS
from scalewithtech.topics import resolve_manual_topic


def _script():
    topic, _ = resolve_manual_topic("demo-session-storage-explained")
    return topic, script_mod.build_script(topic, "long")


class TestLong18(unittest.TestCase):
    def test_storage_mock_routing_not_browser(self):
        topic, script = _script()
        kinds = [visuals.ui_mock_kind(s, topic) for s in script.scenes]
        self.assertNotIn("browser", kinds)
        for scene in script.scenes:
            if scene.kind in ("hook", "diagram", "fact"):
                self.assertEqual(
                    visuals.ui_mock_kind(scene, topic), "storage",
                    scene.heading)
        self.assertIn("storage", visuals.UI_MOCK_KINDS)
        self.assertIn("storage", visuals._MOCK_DRAWERS)

    def test_hook_heading_not_clipped_by_mock(self):
        topic, script = _script()
        anim = visuals.SceneAnimator(
            script.scenes[0], FORMATS["long"], topic, 0,
            len(script.scenes), 12.0)
        box = anim.ui_mock["box"]
        # Mock is a real stage below the title/WRONG heading.
        self.assertGreater(box[3] - box[1], 380)
        self.assertGreater(box[2] - box[0], 3000)
        frame = anim.frame(1.6)
        self.assertEqual(frame.size, (3840, 2160))

    def test_headings_complete_early(self):
        topic, script = _script()
        for scene in script.scenes:
            if scene.kind in ("demo_output", "demo_code"):
                anim = visuals.SceneAnimator(
                    scene, FORMATS["long"], topic, 0,
                    len(script.scenes), 20.0)
                # Heading words all start within the first second.
                starts = [el["start"] for el in anim.word_elements]
                self.assertTrue(starts, scene.heading)
                self.assertLess(max(starts), 1.2, scene.heading)

    def test_payoff_content_and_labels(self):
        topic, script = _script()
        cta = script.scenes[-1]
        self.assertIn("Lifetime is the whole decision", cta.body)
        self.assertIn("Next lesson", cta.body)
        self.assertEqual(len(cta.bullets), 3)
        self.assertIn("sessionStorage", cta.narration)
        self.assertNotIn("canning", cta.narration)
        anim = visuals.SceneAnimator(
            cta, FORMATS["long"], topic, len(script.scenes) - 1,
            len(script.scenes), 20.0)
        self.assertIn("Lifetime is the whole decision",
                      anim.cta_layout["payoff"])
        self.assertTrue(script_mod.qa_script(script, topic)["passed"])
        self.assertTrue(quality.qa_script_content(
            script, fmt="long", topic=topic)["passed"])


if __name__ == "__main__":
    unittest.main()
