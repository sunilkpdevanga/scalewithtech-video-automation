"""Phone-camera tradeoff + prototype-chain specific regressions.

The five failures: content-mix curiosity QA (x2), curiosity
all-angles grounding, hook-stakes curiosity, and the evergreen
sample hitting prototype-chain Long with no code scene. Root
causes were bare-comparative tradeoff compression ("choose
slimmer when..."), loops judged before contraction ("That is
why" 7 words -> "That's why" 6), and no canonical prototype
lesson grounding the evergreen concept.
"""

import unittest
from dataclasses import replace

from scalewithtech.evergreen import ANGLE_IDS, resolve_evergreen_slug
from scalewithtech.script import build_script, qa_script
from scalewithtech.topics import CURIOSITY_ANGLES, get_topic


class TestPhoneCameraSpecific(unittest.TestCase):
    def test_phone_camera_all_angles_both_formats_pass_qa(self):
        topic = get_topic("curiosity-phone-camera-bump")
        for angle in CURIOSITY_ANGLES:
            variant = replace(
                topic,
                slug=topic.slug + (f"-{angle}"
                                   if angle != "core" else ""))
            for fmt in ("short", "long"):
                script = build_script(variant, fmt, angle=angle)
                qa = qa_script(script, variant)
                self.assertTrue(
                    qa["passed"],
                    (angle, fmt,
                     [(c["name"], c["detail"])
                      for c in qa["checks"] if not c["ok"]]))
                if fmt == "short":
                    proof = [s for s in script.scenes
                             if s.kind == "diagram"][0]
                    self.assertNotIn("choose slimmer when",
                                     proof.narration.lower())
                    self.assertNotIn("choose bigger when",
                                     proof.narration.lower())


class TestPrototypeSpecific(unittest.TestCase):
    def test_prototype_all_angles_both_formats_pass_qa(self):
        for angle in ANGLE_IDS:
            topic, resolved = resolve_evergreen_slug(
                f"ev-prototype-chain-lookup-{angle}")
            for fmt in ("short", "long"):
                script = build_script(topic, fmt, angle=resolved)
                qa = qa_script(script, topic)
                self.assertTrue(
                    qa["passed"],
                    (angle, fmt,
                     [(c["name"], c["detail"])
                      for c in qa["checks"] if not c["ok"]]))
                code = "\n".join(s.code for s in script.scenes)
                self.assertIn("Object.create", code)
                self.assertIn("dog.legs", code)


if __name__ == "__main__":
    unittest.main()
