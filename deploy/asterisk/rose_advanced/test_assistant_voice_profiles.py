import unittest
from unittest.mock import patch,MagicMock
from assistant_voice_profiles import DIRECTIONS,opening_for,load_private_assistant_bank,BASE,estimated_opening_seconds

class Tests(unittest.TestCase):
    def test_distinct_voice_and_role_text(self):
        y=opening_for("yasaman",contact_allowed=True,verified_event="previous_request")
        c=opening_for("camellia",contact_allowed=True,verified_event="completed_visit")
        self.assertIn("یاسمن",y[1].spoken);self.assertNotIn("کاملیا",y[1].spoken)
        self.assertIn("کاملیا",c[1].spoken);self.assertNotIn("یاسمن",c[1].spoken)
        self.assertIn("درخواست",y[2].spoken);self.assertIn("مراجعه",c[2].spoken)
        for cue in (*y,*c):
            self.assertTrue(0<=cue.pause_ms<=350)
            self.assertNotIn("[",cue.spoken)
        self.assertGreater(DIRECTIONS["yasaman"].pace_words_per_minute[0],DIRECTIONS["camellia"].pace_words_per_minute[0])
    def test_role_does_not_invent_prior_interest_or_visit(self):
        for name,event in (("yasaman","previous_request"),("camellia","completed_visit")):
            with self.assertRaises(ValueError):opening_for(name,contact_allowed=False,verified_event=event)
            with self.assertRaises(ValueError):opening_for(name,contact_allowed=True,verified_event=None)
            with self.assertRaises(ValueError):opening_for(name,contact_allowed=True,verified_event="other")
    def test_listening_and_recording_questions_are_independent(self):
        for direction in DIRECTIONS.values():
            self.assertIn("ضبط",direction.record_question)
            self.assertNotIn("هم‌زمان",direction.record_question)
            self.assertIn("هم‌زمان",direction.listen_question)
            self.assertNotIn("ضبط",direction.listen_question)
    def test_no_rose_or_wrong_voice_bank_fallback(self):
        for name in DIRECTIONS:
            with self.assertRaises(ValueError):load_private_assistant_bank(name,"/tmp/rose",{"assistant":"rose","review_state":"independently_approved","sha256":{}})
            with self.assertRaises(ValueError):load_private_assistant_bank(name,"/tmp/"+name,{"assistant":name,"review_state":"draft","sha256":{}})
    def test_incomplete_hash_manifest_is_not_review(self):
        for name in DIRECTIONS:
            with self.assertRaises(ValueError):load_private_assistant_bank(name,"/tmp/"+name,{"assistant":name,"review_state":"independently_approved","sha256":{"intro":"a"*64}})
    def test_bank_resolves_only_exact_private_assistant_flavour(self):
        for name in DIRECTIONS:
            path=MagicMock();path.name=name;path.is_symlink.return_value=False;path.is_dir.return_value=True
            path.stat.return_value.st_mode=0o700
            hashes={clip:"a"*64 for clip in BASE}
            with patch("assistant_voice_profiles.Path",return_value=path),patch("assistant_voice_profiles.SpeechBank") as bank:
                load_private_assistant_bank(name,"unused",{"assistant":name,"review_state":"independently_approved","sha256":hashes})
                args=bank.call_args.args
                self.assertEqual(set(args[0]),BASE);self.assertEqual(args[1],hashes)
                self.assertTrue(all(c.args[0].endswith(".wav") for c in path.__truediv__.call_args_list))

    def test_short_draft_openings_keep_ai_disclosure_source_and_permission(self):
        for assistant,direction in DIRECTIONS.items():
            spoken=" ".join(c.spoken for c in direction.opening)
            self.assertIn(direction.name,spoken)
            self.assertIn("هوش مصنوعی",spoken)
            self.assertIn("گرین‌لایف",spoken)
            self.assertIn("فرصت دارید",spoken)
            self.assertTrue(spoken.endswith("؟"))
            lo,hi=estimated_opening_seconds(direction)
            self.assertGreater(lo,5.0)
            self.assertLess(hi,9.9)
            self.assertLessEqual(lo,hi)
            # Actual audio approval and separate consent are not inferred
            # from this text-only estimated speaking budget.
            self.assertIn("ضبط",direction.record_question)
            self.assertIn("هم‌زمان",direction.listen_question)
if __name__=="__main__":unittest.main()
