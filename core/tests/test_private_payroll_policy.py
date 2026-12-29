from datetime import date
import json
from django.test import SimpleTestCase,override_settings
from core.private_payroll_policy import policy_for,survey_toman,injection_toman

class PrivateClinicalPayrollPolicyTests(SimpleTestCase):
    def test_missing_policy_is_unconfigured(self):
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=''):
            self.assertIsNone(policy_for(date(2026,1,1)))
            self.assertIsNone(survey_toman(date(2026,1,1),1))
            self.assertIsNone(injection_toman(date(2026,1,1),'Synthetic'))
    def test_effective_dated_and_allowlist(self):
        # Entirely artificial rates and protocol names for unit testing.
        policy=[{'effective_from':'2025-01-01','approved':True,'injection_toman':731,'injection_eligible_protocols':['Synthetic A'],
                 'survey_toman':{'1':-9,'2':-4,'3':0,'4':4,'5':9}},
                {'effective_from':'2026-01-01','approved':True,'injection_toman':927,'injection_eligible_protocols':['Synthetic B'],
                 'survey_toman':{'1':-8,'2':-3,'3':0,'4':3,'5':8}}]
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=json.dumps(policy)):
            self.assertEqual(injection_toman(date(2025,2,1),'Synthetic A'),731)
            self.assertIsNone(injection_toman(date(2026,2,1),'Synthetic A'))
            self.assertEqual(injection_toman(date(2026,2,1),'Synthetic B'),927)
            self.assertEqual(survey_toman(date(2026,2,1),1),-8)
            self.assertIsNone(survey_toman(date(2024,2,1),1))
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=json.dumps(policy+[policy[0]])):
            self.assertIsNone(policy_for(date(2026,2,1)))
        policy[1]['approved']=False
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=json.dumps(policy)):
            self.assertIsNone(injection_toman(date(2026,2,1),'Synthetic B'))
