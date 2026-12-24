"""Text-policy regression: no audio generation, external services, or dialler."""
import unittest
from intro_policy import StrictIntro,conversation_category,MAX_INTRO_TURNS

class Bank:
    def available(self,k):return True

class IntroTests(unittest.TestCase):
    def brain(self):return StrictIntro(Bank(),lambda _:"unknown",training_review=True)
    def test_colloquial_clear(self):
        for x in ("بله فرصت دارم","بله، الان وقت دارم، بفرمایید","آره فرصت دارم بگید","بله بفرمایید","بگین","باشه","حتماً","الان فرصت دارم","آره اجازه میدم"):
            with self.subTest(x=x):self.assertEqual(conversation_category(x,.95),"agreement")
    def test_explicit_no_wins(self):
        for x in ("نه، وقت ندارم","بله نه","نه ممنون","دیگه تماس نگیرید","آره وقت ندارم"):
            with self.subTest(x=x):self.assertEqual(conversation_category(x,.2),"explicit_negative")
    def test_ambiguous_never_accepts(self):
        for x in ("بله ولی شما کی هستین","بله قیمت چقدره","بله شاید","من نمیدونم","آره فرصت ندارم", "بله در مورد ضبط چی"):
            with self.subTest(x=x):self.assertNotEqual(conversation_category(x,.99),"agreement")
        self.assertEqual(conversation_category("بله فرصت دارم",.89),"confidence_low")
    def test_repeat_identity_twice_then_yes(self):
        b=self.brain()
        self.assertEqual(b.respond("دوباره بگو کی هستی",.95).intent,"repeat_identity")
        self.assertEqual(b.respond("بله فرصت دارم",.89).intent,"repeat_permission")
        self.assertFalse(b.ended);self.assertFalse(b.permission)
        self.assertEqual(b.respond("بله الان فرصت دارم بفرمایید",.95).intent,"permission")
        self.assertTrue(b.permission);self.assertFalse(b.ended)
    def test_optout_at_each_stage(self):
        for n in range(MAX_INTRO_TURNS):
            b=self.brain()
            for _ in range(n):b.respond("نامفهوم",.1)
            self.assertEqual(b.respond("نه وقت ندارم",.4).intent,"intro_declined")
            self.assertTrue(b.ended);self.assertFalse(b.permission)
    def test_silence_bounded(self):
        b=self.brain()
        for _ in range(MAX_INTRO_TURNS-1):
            self.assertEqual(b.respond("",0).intent,"repeat_permission")
            self.assertFalse(b.ended)
        self.assertEqual(b.respond("",0).intent,"intro_declined")
        self.assertTrue(b.ended);self.assertFalse(b.permission)
    def test_advance_to_faq(self):
        b=self.brain();self.assertEqual(b.respond("بله فرصت دارم",.95).intent,"permission")
        self.assertEqual(b.respond("هزینه چقدره",.95).intent,"cost")
        self.assertEqual(b.respond("حدودی بگید",.95).clip,"price_range")
        self.assertEqual(b.respond("دیگه تماس نگیرید",.8).intent,"optout")
if __name__=="__main__":unittest.main()
