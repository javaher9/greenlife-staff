import unittest,uuid,threading,concurrent.futures
from rose_actions import *
from rose_advanced import Rehearsal,BASE,DRAFT
class Bank:
 def available(self,k):return k in BASE|DRAFT
class Calendar:
 def __init__(self):
  self.calls=0;self.free=True
 def available(self,center,day):return (Slot(center,"fixture",day,"10:00"),Slot(center,"fixture",day,"10:15"))
 def final_check(self,slot):self.calls+=1;return self.free
class ActionTests(unittest.TestCase):
 def setUp(self):
  self.cal=Calendar();self.s=ActionSession("rose",self.cal,mode="isolated_rehearsal")
 def reply(self,action,body="پاسخ مورد تأیید. [صرفاً دستور برای بازبینی مدیر]"):
  return ApprovedReply("rose",body,True,action)
 def offer(self):
  slot=self.s.lookup(1,"2027-01-01")[0];return self.s.offer(slot)
 def confirm(self,offer,**kw):
  args={"session_id":offer.session_id,"offer_id":offer.offer_id,"exact_digest":offer.digest,
    "confirmed":True,"recipient_consent":True,"exact_offer_disclosed":True}
  args.update(kw);return SlotConfirmation(**args)
 def test_human_bracket_is_silent_not_executable(self):
  p=parse_approved_reply(ApprovedReply("all","ممنون. [لینک را ارسال کن.]",True),"rose")
  self.assertEqual(p.spoken,"ممنون.");self.assertIsNone(p.action)
 def test_typed_metadata_only(self):
  p=parse_approved_reply(self.reply(Action.BMI),"rose")
  self.assertEqual(p.action,Action.BMI);self.assertNotIn("[",p.spoken)
  with self.assertRaises(ValueError):parse_approved_reply(self.reply("BMI"),"rose")
 def test_controlled_template_and_hidden_token(self):
  p=parse_approved_reply(ApprovedReply("rose","قد و وزن را بفرمایید. [ACTION:BMI]",True,Action.BMI,True),"rose")
  self.assertEqual((p.spoken,p.action),("قد و وزن را بفرمایید.",Action.BMI))
  for reply in [ApprovedReply("rose","پاسخ [ACTION:BOOK]",True),ApprovedReply("rose","پاسخ [ACTION:BOOK]",True,Action.BMI,True),
                ApprovedReply("rose","پاسخ [ACTION:DELETE_ALL]",True,Action.BOOK,True),ApprovedReply("rose","پاسخ [ACTION:BMI][ACTION:BOOK]",True,Action.BMI,True),
                ApprovedReply("rose","پاسخ [دستور",True)]:
   with self.assertRaises(ValueError):parse_approved_reply(reply,"rose")
 def test_draft_and_cross_assistant_denied(self):
  for r in [ApprovedReply("rose","پاسخ",False),ApprovedReply("davoodi","پاسخ",True)]:
   with self.assertRaises(ValueError):parse_approved_reply(r,"rose")
 def test_bmi_exact_confirmation_and_reference(self):
  m=Measurements(42,"۱۷۶","۷۵",True)
  c=MeasurementConfirmation(self.s.session_id,m.digest(),True)
  text,result=self.s.dispatch(self.reply(Action.BMI),requested_action=Action.BMI,measurements=m,measurement_confirmation=c)
  self.assertEqual((result.bmi,result.approx_range_low_kg,result.approx_range_upper_exclusive_kg),("24.2","57.3","77.4"))
  self.assertTrue(result.not_diagnosis);self.assertNotIn("[",text)
  with self.assertRaises(ValueError):calculate_bmi(self.s.session_id,Measurements(42,"175","75",True),c)
 def test_bmi_underage_non_general_and_invalid(self):
  for m in [Measurements(19,"176","75",True),Measurements(42,"176","75",False),
            Measurements(42,"1.76","75",True),Measurements(42,"176","nan",True),
            Measurements(42,"176 cm","75",True),Measurements(42,"176","75 و 20",True)]:
   with self.assertRaises(ValueError):m.digest()
 def test_bmi_without_exact_yes_denied(self):
  m=Measurements(42,"176","75",True)
  for c in [MeasurementConfirmation(uuid.uuid4(),m.digest(),True),MeasurementConfirmation(self.s.session_id,m.digest(),False),MeasurementConfirmation(self.s.session_id,m.digest(),True,"audio")]:
   with self.assertRaises(ValueError):calculate_bmi(self.s.session_id,m,c)
 def test_slots_and_offer_exact(self):
  _,slots=self.s.dispatch(self.reply(Action.SLOTS),requested_action=Action.SLOTS,center=1,day="2027-01-01")
  offer=self.s.offer(slots[0]);self.assertIn("10:00",offer.typed_text);self.assertIn("2027-01-01",offer.typed_text)
  with self.assertRaises(ValueError):self.s.offer(Slot(2,"other","2027-01-01","10:00"))
 def test_booking_dry_run_and_retry(self):
  offer=self.offer();c=self.confirm(offer)
  _,r=self.s.dispatch(self.reply(Action.BOOK),requested_action=Action.BOOK,slot_confirmation=c)
  self.assertEqual(r.state,"dry_run_available");self.assertFalse(r.countable);self.assertIsNone(r.appointment_id);self.assertFalse(r.persisted)
  self.assertEqual(self.s.confirm_dry_run(c),r);self.assertEqual(self.cal.calls,1)
 def test_confirmation_bound_to_offer(self):
  offer=self.offer()
  for change in [dict(session_id=uuid.uuid4()),dict(offer_id=uuid.uuid4()),dict(exact_digest="bad"),
                 dict(confirmed=False),dict(recipient_consent=False),dict(exact_offer_disclosed=False),dict(mode="verified_audio")]:
   with self.assertRaises(ValueError):self.s.confirm_dry_run(self.confirm(offer,**change))
  self.assertEqual(self.cal.calls,0)
 def test_conflict_never_claims_booked(self):
  offer=self.offer();self.cal.free=False
  self.assertEqual(self.s.confirm_dry_run(self.confirm(offer)).state,"slot_conflict")
 def test_optout_closes_actions(self):
  offer=self.offer();self.s.stop()
  with self.assertRaises(ValueError):self.s.confirm_dry_run(self.confirm(offer))
 def test_assistant_roles_and_live_disabled(self):
  with self.assertRaises(ValueError):ActionSession("yasaman",self.cal,mode="isolated_rehearsal")
  with self.assertRaises(ValueError):ActionSession("rose",self.cal,mode="production")
  d=ActionSession("davoodi",self.cal,mode="isolated_rehearsal")
  offer=d.offer(d.lookup(1,"2027-01-01")[0]);self.assertEqual(d.confirm_dry_run(self.confirm(offer)).assistant,"davoodi")
 def test_conversation_action_glue_invalidates_on_optout(self):
  b=Rehearsal(Bank(),lambda _:"unknown",typed_actions=True)
  g=ConversationActions(b,self.s)
  g.turn("نوبت میخوام")
  _,slots=g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
  offer=g.select_slot(slots[0]);c=self.confirm(offer)
  g.turn("دیگه تماس نگیرین")
  with self.assertRaises(ValueError):g.confirm_slot(self.reply(Action.BOOK),c)
 def test_conversation_bare_yes_cannot_book(self):
  b=Rehearsal(Bank(),lambda _:"unknown",typed_actions=True)
  g=ConversationActions(b,self.s);g.turn("نوبت میخوام")
  _,slots=g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
  g.select_slot(slots[0]);g.turn("بله")
  self.assertEqual(self.cal.calls,0)
  with self.assertRaises(ValueError):g.answer(self.reply(Action.BOOK))
 def test_action_requires_controller_intent(self):
  with self.assertRaises(ValueError):self.s.dispatch(self.reply(Action.SLOTS),center=1,day="2027-01-01")
 def test_brain_requests_only_typed_nonwriting_actions(self):
  b=Rehearsal(Bank(),lambda _: "appointment",typed_actions=True)
  self.assertEqual(b.respond("نوبت میخوام").requested_action,Action.SLOTS)
  self.assertEqual(b.respond("BMI من را حساب کن").requested_action,Action.BMI)
  self.assertIsNone(b.respond("بله").requested_action)
  self.assertIsNone(b.respond("رمز بده").requested_action)
 def test_new_failed_lookup_invalidates_the_old_offer(self):
  o=self.offer();c=self.confirm(o)
  with self.assertRaises(ValueError):self.s.lookup(0,"2027-01-01")
  with self.assertRaises(ValueError):self.s.confirm_dry_run(c)
  self.assertEqual(self.cal.calls,0)
 def test_failed_selection_invalidates_prior_offer(self):
  o=self.offer();c=self.confirm(o)
  with self.assertRaises(ValueError):self.s.offer(Slot(2,"other","2027-01-01","10:00"))
  with self.assertRaises(ValueError):self.s.confirm_dry_run(c)
  self.assertEqual(self.cal.calls,0)
 def test_slot_decline_invalidates_future_stale_yes(self):
  o=self.offer();positive=self.confirm(o)
  with self.assertRaises(ValueError):self.s.confirm_dry_run(self.confirm(o,confirmed=False))
  with self.assertRaises(ValueError):self.s.confirm_dry_run(positive)
  self.assertEqual(self.cal.calls,0)
 def test_concurrent_same_confirmation_has_single_final_check(self):
  class SlowCalendar(Calendar):
   def __init__(self):
    super().__init__();self.started=threading.Event();self.release=threading.Event()
   def final_check(self,slot):
    self.calls+=1;self.started.set()
    if not self.release.wait(2):raise RuntimeError("fixture timed out")
    return True
  cal=SlowCalendar();session=ActionSession("rose",cal,mode="isolated_rehearsal")
  o=session.offer(session.lookup(1,"2027-01-01")[0]);c=self.confirm(o)
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as worker:
   first=worker.submit(session.confirm_dry_run,c)
   self.assertTrue(cal.started.wait(1))
   second=worker.submit(session.confirm_dry_run,c)
   cal.release.set()
   self.assertEqual(first.result(timeout=2),second.result(timeout=2))
  self.assertEqual(cal.calls,1)
 def test_conflicting_calendar_values_are_not_silently_selected(self):
  class AmbiguousCalendar(Calendar):
   def available(self,center,day):return (Slot(center,"first",day,"10:00"),Slot(center,"other name",day,"10:00"))
  s=ActionSession("rose",AmbiguousCalendar(),mode="isolated_rehearsal")
  with self.assertRaises(ValueError):s.lookup(1,"2027-01-01")
  self.assertIsNone(s.current_offer)
 def test_conversation_new_topic_closes_prior_offer(self):
  b=Rehearsal(Bank(),lambda _:"unknown",typed_actions=True);g=ConversationActions(b,self.s)
  g.turn("نوبت میخوام");_,slots=g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
  o=g.select_slot(slots[0]);c=self.confirm(o)
  g.turn("قیمت چنده")
  with self.assertRaises(ValueError):g.confirm_slot(self.reply(Action.BOOK),c)
  self.assertEqual(self.cal.calls,0)
 def test_location_question_does_not_request_slots(self):
  b=Rehearsal(Bank(),lambda _:"appointment",typed_actions=True)
  g=ConversationActions(b,self.s);d=g.turn("آدرس مجموعه کجاست؟")
  self.assertIsNone(d.requested_action)
  with self.assertRaises(ValueError):g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
 def test_failed_action_answer_consumes_prior_intent(self):
  b=Rehearsal(Bank(),lambda _:"unknown",typed_actions=True);g=ConversationActions(b,self.s)
  g.turn("نوبت میخوام")
  with self.assertRaises(ValueError):g.answer(self.reply(Action.SLOTS),center=0,day="2027-01-01")
  with self.assertRaises(ValueError):g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
 def test_exact_book_reply_is_required(self):
  b=Rehearsal(Bank(),lambda _:"unknown",typed_actions=True);g=ConversationActions(b,self.s)
  g.turn("نوبت میخوام");_,slots=g.answer(self.reply(Action.SLOTS),center=1,day="2027-01-01")
  o=g.select_slot(slots[0]);c=self.confirm(o)
  with self.assertRaises(ValueError):g.confirm_slot(ApprovedReply("rose","پاسخ",True),c)
  self.assertEqual(self.cal.calls,0)
if __name__=="__main__":unittest.main()
