import unittest
from natural_intro import Recovery,natural_category
class Natural(unittest.TestCase):
 def test_natural_agreement(self):
  for t in ["بله","آره بفرما","سلام بفرمایید در خدمتم","بگو ببینم","خواهش می کنم بفرمایید","بله گوش می دم"]:
   self.assertEqual(natural_category(t,.99),"agreement",t)
 def test_low_confidence(self):
  self.assertEqual(natural_category("بگو ببینم",.87),"confidence_low")
 def test_neg(self):
  for t in ["نه","بله نه","نه بفرمایید","نمی خوام"]:
   self.assertEqual(natural_category(t,.5),"explicit_negative",t)
 def test_line(self):
  for t in ["الو الو","سلام","صدامو داری"]:
   self.assertEqual(natural_category(t,.99),"line_check",t)
 def test_unrelated(self):
  for t in ["بله مشتری هستم","بله قیمت چنده","این چیه","شاید","باشه نمی دونم"]:
   self.assertNotEqual(natural_category(t,.99),"agreement",t)
 def test_sadeghi(self):
  r=Recovery()
  self.assertEqual(r.next("no_speech","unclear","fresh"),"short")
  self.assertEqual(r.next("no_speech","no_speech","no_speech"),"clarify")
  self.assertEqual(r.next("no_speech","no_speech","no_speech"),"decline")
 def test_no_speech_twice(self):
  r=Recovery();self.assertEqual(r.next("no_speech","no_speech","no_speech"),"clarify")
  self.assertEqual(r.next("no_speech","no_speech","no_speech"),"decline")
 def test_after_short(self):
  r=Recovery();self.assertEqual(r.next("no_speech","unclear","fresh"),"short")
  self.assertEqual(r.next("no_speech","agreement","fresh"),"grant")
 def test_overlapping(self):
  r=Recovery();self.assertEqual(r.next("agreement","no_speech","no_speech"),"short")
  self.assertEqual(r.next("no_speech","agreement","fresh"),"grant")
 def test_early_refusal(self):
  r=Recovery();self.assertEqual(r.next("explicit_negative","agreement","fresh"),"decline")
 def test_identity_only_once(self):
  r=Recovery();self.assertEqual(r.next("identity","no_speech","no_speech"),"identity")
  self.assertNotEqual(r.next("identity","no_speech","no_speech"),"identity")
 def test_line_check_not_consent(self):
  r=Recovery();self.assertEqual(r.next("no_speech","line_check","fresh"),"short")
  self.assertEqual(r.next("no_speech","agreement","fresh"),"grant")
 def test_not_grant_incomplete(self):
  r=Recovery();self.assertNotEqual(r.next("no_speech","agreement","incomplete"),"grant")
 def test_ambig_twice(self):
  r=Recovery();self.assertEqual(r.next("no_speech","unclear","fresh"),"short")
  self.assertEqual(r.next("no_speech","unclear","fresh"),"clarify")
  self.assertEqual(r.next("no_speech","agreement","fresh"),"grant")
if __name__=="__main__":unittest.main()
