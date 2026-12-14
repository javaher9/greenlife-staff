from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core.farsicom_device import apply, parse, preview
from core.models import Branch, DeviceCabin, DeviceSessionBooking, DeviceTypeSchedule, PatientProfile, PhysicalDevice


class FarsicomDeviceTests(TestCase):
    def setUp(self):
        self.actor=User.objects.create_superuser('device-import',password='test-pass')
        self.p=PatientProfile.objects.create(full_name='Sample',phone='09120003000',crm_id='101')
        self.b=Branch.objects.create(name='نیاوران')
        kind=DeviceTypeSchedule.objects.create(code='UNIT',name='Unit',treatment_minutes=60,preparation_minutes=20)
        cabin=DeviceCabin.objects.create(branch=self.b,name='Unit')
        PhysicalDevice.objects.create(branch=self.b,name='RS 1',device_type=kind,cabin=cabin,
                                      work_start='08:45',last_start='17:30')

    def test_rounding_far_slot_and_replay(self):
        rows=parse('11|101|RS 1|2025-12-01 16:30|2025-12-01 17:30|انجام||sample\n'
                   '12|101|RS 1|2025-12-02 17:45|2025-12-02 18:45|انجام||sample')
        ready,_=preview(rows,self.b)
        self.assertIn('16:45',ready[0]['start'])
        self.assertIn('۳۰ دقیقه',ready[1]['result'])
        applied=apply(rows,ready,self.actor)
        saved=DeviceSessionBooking.objects.get(pk=applied[0]['booking'])
        self.assertEqual(saved.patient,self.p)
        self.assertIsNone(saved.appointment_id)
        self.assertIsNone(saved.plan_item_id)
        self.assertEqual(saved.status,'completed')
        reviewed,_=preview(rows,self.b)
        self.assertEqual(reviewed[0]['result'],'از قبل وارد شده')
        self.client.force_login(self.actor)
        self.assertContains(self.client.get(reverse('patient_360',args=[self.p.pk])),'RS 1')

    def test_reject_stale_preview(self):
        rows=parse('11|101|RS 1|2025-12-01 16:30|2025-12-01 17:30|انجام||sample')
        ready,_=preview(rows,self.b)
        self.p.crm_id='102'
        self.p.save()
        with self.assertRaises(ValueError):
            apply(rows,ready,self.actor)
        self.assertFalse(DeviceSessionBooking.objects.exists())
