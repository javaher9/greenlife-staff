from django.test import SimpleTestCase

from .animated_agent_operations import appointment_bucket


class AnimatedAgentOperationsTest(SimpleTestCase):
    def test_exact_one_stage_per_appointment(self):
        cases = [
            (("booked", "doctor", "in_person", False), "booked"),
            (("arrived", "doctor", "in_person", False), "scan"),
            (("arrived", "doctor", "in_person", True), "doctor"),
            (("arrived", "doctor", "online", False), "doctor"),
            (("arrived", "consultant", "in_person", False), "consultant"),
            (("arrived", "payment", "in_person", True), "payment"),
            (("completed", "closed", "in_person", True), "closed"),
            (("cancelled", "consultant", "in_person", False), None),
            (("no_show", "doctor", "online", False), None),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(appointment_bucket(*args), expected)
