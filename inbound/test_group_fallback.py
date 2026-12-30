import unittest
from .group_fallback import apply_group_fallback, current_fallback, fallback_options, validate_owner_extensions, row_work_mode, remote_mode_after, revision_matches, inbound_work_mode_allowed


class GroupFallbackTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(name='QC', extension='125', employee=4, enabled=False, backup=False),
                     dict(name='QC', extension='130', employee=4, enabled=False, backup=False),
                     dict(name='Flower', extension='104', employee=None, enabled=False, backup=False)]

    def test_one_explicit_choice_no_activation(self):
        out = apply_group_fallback(self.rows, self.rows, '130', {4})
        self.assertEqual([x['backup'] for x in out], [False, True, False])
        self.assertTrue(all(not x['enabled'] for x in out))
        self.assertTrue(all(not x['backup'] for x in self.rows))
        self.assertEqual(fallback_options(self.rows, {4}), [('125', 'QC · 125'), ('130', 'QC · 130')])

    def test_blank_or_missing_and_row_tamper(self):
        tampered = [dict(x, backup=True) for x in self.rows]
        self.assertTrue(all(not x['backup'] for x in apply_group_fallback(self.rows, tampered, '', {4})))
        with self.assertRaises(ValueError):
            apply_group_fallback(self.rows, tampered, None, {4})

    def test_new_unknown_or_reassigned_fails(self):
        for selected in ('104', '177', 'oops'):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                apply_group_fallback(self.rows, self.rows, selected, {4})
        new = [dict(x, employee=9) if x['extension'] == '130' else x for x in self.rows]
        with self.assertRaises(ValueError):
            apply_group_fallback(self.rows, new, '130', {4,9})

    def test_duplicate_and_enabled_new_fails(self):
        with self.assertRaises(ValueError):
            apply_group_fallback(self.rows, self.rows+[self.rows[1]], '130', {4})
        enabled = [dict(x, enabled=True) if x['extension'] == '130' else x for x in self.rows]
        with self.assertRaises(ValueError):
            apply_group_fallback(self.rows, enabled, '130', {4})

    def test_preserve_existing_and_reject_silent_active_reclassification(self):
        prev = apply_group_fallback(self.rows, self.rows, '130', {4})
        self.assertEqual(current_fallback(prev), '130')
        self.assertEqual(apply_group_fallback(prev, prev, '130', {4}), prev)
        live = [dict(x, enabled=True) if x['backup'] else x for x in prev]
        for selected in ('', '125'):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                apply_group_fallback(live, live, selected, {4})
        self.assertEqual(apply_group_fallback(live, live, '130', {4}), live)
        self.assertTrue(all(not x['backup'] for x in apply_group_fallback(prev, prev, '', {4})))


class OwnerExtensionMetadataTests(unittest.TestCase):
    def test_owner_metadata_is_independent_and_no_route_fields(self):
        values = ['193', '194', '195']
        out = validate_owner_extensions(values, ['104', '125'])
        self.assertEqual(out, values)
        self.assertIsNot(out, values)

    def test_duplicate_or_call_center_collision_denied(self):
        for values in (['193', '193'], ['104'], ['bad'], ['193'] * 21):
            with self.subTest(values=values), self.assertRaises(ValueError):
                validate_owner_extensions(values, ['104', '125'])


class WorkModeMetadataTests(unittest.TestCase):
    def test_only_exact_verified_remote_derived(self):
        self.assertEqual(row_work_mode({'site':'دورکار'}), 'remote')
        for site in ('نیاوران','پونک','نامشخص',''):
            self.assertEqual(row_work_mode({'site':site}), 'unknown')

    def test_explicit_mode_preserved_and_invalid_unknown(self):
        for mode in ('unknown','onsite','remote'):
            self.assertEqual(row_work_mode({'site':'دورکار','work_mode':mode}), mode)
        self.assertEqual(row_work_mode({'site':'دورکار','work_mode':'unexpected'}),'unknown')


class CheckboxAndRevisionTests(unittest.TestCase):
    def test_unchecked_never_assumes_onsite(self):
        self.assertEqual(remote_mode_after({}, False), 'unknown')
        self.assertEqual(remote_mode_after({'site':'دورکار'}, False), 'unknown')
        self.assertEqual(remote_mode_after({'work_mode':'unknown'}, False), 'unknown')
        self.assertEqual(remote_mode_after({'work_mode':'onsite'}, False), 'onsite')
        self.assertEqual(remote_mode_after({'site':'پونک'}, True), 'remote')

    def test_pre_read_locked_submitted_revision_all_exact(self):
        self.assertTrue(revision_matches(3, 3, '3'))
        for case in ((3,4,'4'),(3,4,'3'),(3,3,'4'),(3,3,'03'),(3,3,None)):
            with self.subTest(case=case):
                self.assertFalse(revision_matches(*case))


class InboundWorkModeGuardTests(unittest.TestCase):
    def test_remote_default_excluded_no_override(self):
        for row in ({'work_mode':'remote','enabled':True}, {'site':'دورکار','enabled':True}, {'work_mode':'remote','override':True,'enabled':True}):
            self.assertFalse(inbound_work_mode_allowed(row))
        self.assertTrue(inbound_work_mode_allowed({'work_mode':'unknown'}))
        self.assertTrue(inbound_work_mode_allowed({'work_mode':'onsite'}))
