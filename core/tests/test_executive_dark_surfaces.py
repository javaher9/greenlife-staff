"""The executive variant must not change operational or patient workspaces."""
import re
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser, User
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings

from core.models import EmployeeProfile


@override_settings(EXECUTIVE_USERNAMES={'qa_owner'})
class ExecutiveDarkSurfaceScopeTests(TestCase):
    def render_body(self, user, route='notifications', template='core/base.html'):
        request = RequestFactory().get('/notifications/')
        request.user = user
        request.session = {}
        request.resolver_match = SimpleNamespace(url_name=route)
        html = render_to_string(template, {}, request=request)
        return re.search(r'<body[^>]*class="([^"]*)"', html).group(1).split()

    def user(self, role, username=None):
        user = User.objects.create_user(username=username or 'qa_' + role)
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': role})
        user.refresh_from_db()
        return user

    def test_admin_and_established_executive_receive_variant(self):
        for user in (self.user('admin'), self.user('employee', 'qa_owner')):
            for template in ('core/base.html', 'core/instagram_manual_lead.html'):
                with self.subTest(user=user.username, template=template):
                    body = self.render_body(user, template=template)
                    self.assertIn('gl-executive-dark-surfaces', body)
                    self.assertIn('gl-premium-dark', body)

    def test_other_roles_and_guest_do_not_receive_variant(self):
        roles = [role for role, _ in EmployeeProfile.ROLE_CHOICES if role != 'admin']
        for user in [AnonymousUser()] + [self.user(role) for role in roles]:
            for template in ('core/base.html', 'core/instagram_manual_lead.html'):
                with self.subTest(user=str(user), template=template):
                    self.assertNotIn('gl-executive-dark-surfaces', self.render_body(user, template=template))

    def test_all_patient_360_entry_points_remain_light_for_admin(self):
        admin = self.user('admin')
        for route in ('patient_360', 'patient_360_from_appointment', 'patient_360_from_lead'):
            with self.subTest(route=route):
                body = self.render_body(admin, route)
                self.assertIn('gl-patient360-workspace', body)
                self.assertNotIn('gl-premium-dark', body)
