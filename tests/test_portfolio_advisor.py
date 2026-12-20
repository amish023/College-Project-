import io
import unittest
import uuid
from PIL import Image

from app import app
from utils import database as db
from utils.portfolio_service import (
    AVATAR_UPLOAD_DIR, REPORT_STORAGE_DIR, ensure_portfolio_share, decrypt_token, remove_avatar_file
)


class PortfolioAdvisorSuiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config['TESTING'] = True
        db.ensure_portfolio_schema()
        db.execute("DELETE FROM students WHERE email LIKE %s", ('qr_smoke_%',))
        db.execute("DELETE FROM students WHERE email = %s", ('browser_audit@example.com',))

    def setUp(self):
        self.client = app.test_client()
        self.email = f'qr_smoke_{uuid.uuid4().hex[:8]}@example.com'
        self.sid = None

    def tearDown(self):
        if self.sid:
            prof = db.fetch_one('SELECT photo_filename FROM student_profiles WHERE student_id=%s', (self.sid,))
            if prof and prof.get('photo_filename'):
                remove_avatar_file(prof['photo_filename'])
            reps = db.fetch_all('SELECT pdf_filename FROM learning_reports WHERE student_id=%s', (self.sid,))
            for rep in reps:
                if rep.get('pdf_filename'):
                    p = REPORT_STORAGE_DIR / rep['pdf_filename']
                    if p.exists():
                        p.unlink()
            db.execute('DELETE FROM students WHERE id=%s', (self.sid,))

    def _register_and_onboard(self):
        res = self.client.post('/register', data={
            'full_name': 'Portfolio Smoke Tester',
            'email': self.email,
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
            'roll_number': 'CS9999'
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        st = db.fetch_one('SELECT id FROM students WHERE email=%s', (self.email,))
        self.sid = st['id']
        with self.client.session_transaction() as sess:
            csrf = sess.get('_csrf') or 'tok'
            sess['_csrf'] = csrf
        self.csrf = csrf

        r = self.client.post('/select-semester', data={'semester': '5', '_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)

        subj = db.fetch_one(
            """SELECT s.id FROM semester_subjects ss
               JOIN semesters sem ON sem.id=ss.semester_id
               JOIN subjects s ON s.id=ss.subject_id
               WHERE sem.semester_number=5 LIMIT 1"""
        )
        r = self.client.post('/select-subjects', data={
            'subjects': [str(subj['id'])],
            f'priority_{subj["id"]}': 'HIGH',
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)

        r = self.client.post('/onboarding', data={
            'learning_goal': 'Master Machine Learning',
            'target_date': '2026-12-30',
            'hours_per_week': '12',
            'session_duration': '45',
            'learning_style': 'Balanced',
            'preferred_days': ['Monday', 'Wednesday', 'Friday'],
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)

    def test_01_profile_avatar_and_portfolio_qr(self):
        self._register_and_onboard()

        # Partial profile save
        r = self.client.post('/profile/edit', data={
            'full_name': 'Portfolio Smoke Tester',
            'display_name': 'Smoke S.',
            'headline': 'AI Engineering Scholar',
            'college_name': 'Apex Tech',
            'department': 'Computer Science',
            'technical_skills': 'Python, Machine Learning',
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'AI Engineering Scholar', r.data)

        # Animated avatar selection
        r = self.client.post('/profile/avatar', data={
            'action': 'animated',
            'animated_avatar_id': 'cyber-sage',
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Cyber Sage', r.data)
        self.assertIn(b'pl-avatar-animated', r.data)
        self.assertIn(b'Cyber Sage avatar', r.data)

        # Upload invalid file rejected cleanly
        r_bad = self.client.post('/profile/avatar', data={
            'action': 'upload',
            'avatar_file': (io.BytesIO(b'not-an-image-script'), 'evil.exe'),
            '_csrf': self.csrf
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertEqual(r_bad.status_code, 200)
        self.assertIn(b'Invalid', r_bad.data)

        # Valid PNG upload + crop
        buf = io.BytesIO()
        Image.new('RGB', (160, 120), color=(56, 189, 248)).save(buf, format='PNG')
        buf.seek(0)
        r_up = self.client.post('/profile/avatar', data={
            'action': 'upload',
            'avatar_file': (buf, 'photo.png'),
            'crop_zoom': '1.25',
            'crop_x': '0.05',
            'crop_y': '-0.05',
            '_csrf': self.csrf
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertEqual(r_up.status_code, 200)
        self.assertIn(b'uploaded', r_up.data.lower())

        prof = db.fetch_one('SELECT photo_filename, avatar_mode FROM student_profiles WHERE student_id=%s', (self.sid,))
        self.assertEqual(prof['avatar_mode'], 'PHOTO')
        self.assertTrue((AVATAR_UPLOAD_DIR / prof['photo_filename']).exists())

        # QR PNG & PDF export
        r_png = self.client.get('/portfolio/qr/png')
        self.assertEqual(r_png.status_code, 200)
        self.assertTrue(r_png.data.startswith(b'\x89PNG'))

        r_pdf = self.client.get('/portfolio/qr/pdf')
        self.assertEqual(r_pdf.status_code, 200)
        self.assertTrue(r_pdf.data.startswith(b'%PDF'))

        # Public portfolio view + zero leakage + privacy toggle
        tok = decrypt_token(ensure_portfolio_share(self.sid)['token_encrypted'])
        r_priv = self.client.post('/portfolio/privacy', data={
            'is_active': '1',
            'show_public_profile': '1',
            'show_college': '1',
            'show_academic': '1',
            'show_skills': '0',
            'show_projects': '1',
            'show_goals': '1',
            'show_progress': '1',
            'show_certificates': '1',
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r_priv.status_code, 200)

        pub = self.client.get(f'/portfolio/{tok}')
        self.assertEqual(pub.status_code, 200)
        self.assertIn(b'Smoke S.', pub.data)
        self.assertIn(b'Apex Tech', pub.data)
        self.assertNotIn(self.email.encode(), pub.data)
        self.assertNotIn(b'CS9999', pub.data)
        # Skills hidden when show_skills=0
        self.assertNotIn(b'Skills &amp; Technologies', pub.data)

        # Public avatar endpoint works while active
        pub_av = self.client.get(f'/media/portfolio-avatar/{tok}')
        self.assertEqual(pub_av.status_code, 200)

        # Revoke invalidates immediately
        r_rev = self.client.post('/portfolio/revoke', data={'_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r_rev.status_code, 200)
        pub_after = self.client.get(f'/portfolio/{tok}')
        self.assertEqual(pub_after.status_code, 410)
        pub_av_after = self.client.get(f'/media/portfolio-avatar/{tok}')
        self.assertEqual(pub_av_after.status_code, 404)

        # Remove photo cleans disk
        old_file = prof['photo_filename']
        self.client.post('/profile/avatar', data={'action': 'remove', '_csrf': self.csrf}, follow_redirects=True)
        self.assertFalse((AVATAR_UPLOAD_DIR / old_file).exists())

    def test_02_ai_advisor_and_tasks(self):
        self._register_and_onboard()

        # 1. Baseline advisor before any assignment attempts
        r_adv = self.client.get('/ai-advisor')
        self.assertEqual(r_adv.status_code, 200)
        self.assertIn(b'AI Learning Progress Advisor', r_adv.data)

        # 2. Simulate real weak topic performance and re-check advisor
        stp = db.fetch_one(
            'SELECT id, topic_id FROM student_topic_performance WHERE student_id=%s LIMIT 1',
            (self.sid,)
        )
        self.assertIsNotNone(stp)
        db.execute(
            """UPDATE student_topic_performance
               SET quiz_score=44, assignment_score=45, accuracy=42, previous_score=55,
                   improvement=-10, attempts=3, time_spent=38, lecture_completion=60,
                   mastery='WEAK', priority_score=78.5, priority='HIGH'
               WHERE id=%s""",
            (stp['id'],)
        )

        r_adv2 = self.client.get('/ai-advisor')
        self.assertEqual(r_adv2.status_code, 200)
        self.assertIn(b'42.0%', r_adv2.data)
        self.assertIn(b'CURRENT OBSERVATION', r_adv2.data)

        # 3. Generate AI tasks twice -> second pass must not duplicate
        r_gen1 = self.client.post('/ai-tasks/generate', data={'_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r_gen1.status_code, 200)
        tasks_1 = db.fetch_all('SELECT * FROM ai_advisor_tasks WHERE student_id=%s', (self.sid,))
        self.assertGreater(len(tasks_1), 0)

        r_gen2 = self.client.post('/ai-tasks/generate', data={'_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r_gen2.status_code, 200)
        tasks_2 = db.fetch_all('SELECT * FROM ai_advisor_tasks WHERE student_id=%s', (self.sid,))
        self.assertEqual(len(tasks_1), len(tasks_2))

        tid = tasks_1[0]['id']
        # Accept -> Start -> Postpone -> Confirm add to Study Plan -> Complete
        self.client.post(f'/ai-tasks/{tid}/status', data={'status': 'ACCEPTED', '_csrf': self.csrf}, follow_redirects=True)
        self.client.post(f'/ai-tasks/{tid}/status', data={'status': 'IN_PROGRESS', '_csrf': self.csrf}, follow_redirects=True)
        self.client.post(f'/ai-tasks/{tid}/status', data={'status': 'POSTPONED', '_csrf': self.csrf}, follow_redirects=True)

        before_st_cnt = db.fetch_one('SELECT COUNT(*) AS c FROM study_tasks WHERE student_id=%s', (self.sid,))['c']
        self.client.post(f'/ai-tasks/{tid}/confirm-plan', data={'_csrf': self.csrf}, follow_redirects=True)
        after_st_cnt = db.fetch_one('SELECT COUNT(*) AS c FROM study_tasks WHERE student_id=%s', (self.sid,))['c']
        self.assertEqual(after_st_cnt, before_st_cnt + 1)

        # Confirming again must not duplicate into study_tasks
        self.client.post(f'/ai-tasks/{tid}/confirm-plan', data={'_csrf': self.csrf}, follow_redirects=True)
        after_dup_cnt = db.fetch_one('SELECT COUNT(*) AS c FROM study_tasks WHERE student_id=%s', (self.sid,))['c']
        self.assertEqual(after_dup_cnt, after_st_cnt)

        # Completing advisor task marks linked study_task COMPLETED
        self.client.post(f'/ai-tasks/{tid}/status', data={'status': 'COMPLETED', '_csrf': self.csrf}, follow_redirects=True)
        updated_task = db.fetch_one('SELECT status, linked_study_task_id FROM ai_advisor_tasks WHERE id=%s', (tid,))
        self.assertEqual(updated_task['status'], 'COMPLETED')
        linked_st = db.fetch_one('SELECT status FROM study_tasks WHERE id=%s', (updated_task['linked_study_task_id'],))
        self.assertEqual(linked_st['status'], 'COMPLETED')

    def test_03_reports_and_qr_sharing(self):
        self._register_and_onboard()

        # Populate a topic assessment so charts & sections contain real metrics
        stp = db.fetch_one('SELECT id FROM student_topic_performance WHERE student_id=%s LIMIT 1', (self.sid,))
        db.execute(
            """UPDATE student_topic_performance
               SET quiz_score=82, assignment_score=84, accuracy=85, previous_score=72,
                   improvement=12, attempts=2, time_spent=18, study_hours=1.5,
                   lecture_completion=100, mastery='STRONG', priority_score=22.0, priority='LOW'
               WHERE id=%s""",
            (stp['id'],)
        )

        # Generate WEEKLY PDF learning report
        r_gen = self.client.post('/reports/generate', data={
            'period_type': 'WEEKLY',
            'title': 'Semester 5 ML & Core Mastery Audit',
            '_csrf': self.csrf
        }, follow_redirects=True)
        self.assertEqual(r_gen.status_code, 200)
        self.assertIn(b'Semester 5 ML &amp; Core Mastery Audit', r_gen.data)

        rep = db.fetch_one('SELECT * FROM learning_reports WHERE student_id=%s ORDER BY id DESC LIMIT 1', (self.sid,))
        self.assertIsNotNone(rep)
        self.assertTrue((REPORT_STORAGE_DIR / rep['pdf_filename']).exists())

        # Download PDF & check magic header
        r_dl = self.client.get(f"/reports/{rep['id']}/download")
        self.assertEqual(r_dl.status_code, 200)
        self.assertTrue(r_dl.data.startswith(b'%PDF'))

        # Unauthenticated client cannot access private report download
        anon = app.test_client()
        r_anon = anon.get(f"/reports/{rep['id']}/download")
        self.assertEqual(r_anon.status_code, 302)

        # Private by default -> no report_shares row yet
        rs0 = db.fetch_one('SELECT * FROM report_shares WHERE report_id=%s', (rep['id'],))
        self.assertIsNone(rs0)

        # Approve report QR share
        r_sh = self.client.post(f"/reports/{rep['id']}/share", data={'_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r_sh.status_code, 200)

        rs1 = db.fetch_one('SELECT * FROM report_shares WHERE report_id=%s', (rep['id'],))
        self.assertIsNotNone(rs1)
        tok = decrypt_token(rs1['token_encrypted'])
        self.assertIsNotNone(tok)

        # Download report QR PNG
        r_qr = self.client.get(f"/reports/{rep['id']}/qr/png")
        self.assertEqual(r_qr.status_code, 200)
        self.assertTrue(r_qr.data.startswith(b'\x89PNG'))

        # Public view works without login and leaks zero private PII
        pub = anon.get(f'/shared-report/{tok}')
        self.assertEqual(pub.status_code, 200)
        self.assertIn(b'Semester 5 ML &amp; Core Mastery Audit', pub.data)
        self.assertNotIn(self.email.encode(), pub.data)
        self.assertNotIn(b'CS9999', pub.data)
        self.assertNotIn(rep['pdf_filename'].encode(), pub.data)

        # Portfolio token != report token
        port_tok = decrypt_token(ensure_portfolio_share(self.sid)['token_encrypted'])
        self.assertNotEqual(tok, port_tok)

        # Revoke immediately disables report public access
        r_rev = self.client.post(f"/reports/{rep['id']}/revoke", data={'_csrf': self.csrf}, follow_redirects=True)
        self.assertEqual(r_rev.status_code, 200)
        pub_rev = anon.get(f'/shared-report/{tok}')
        self.assertEqual(pub_rev.status_code, 410)

    def test_04_nova_public_and_authenticated(self):
        # Clean unauthenticated visitor client checks across public routes
        anon = app.test_client()
        for route in ('/', '/login', '/register'):
            r = anon.get(route)
            self.assertEqual(r.status_code, 200)
            self.assertIn(b'novaWidgetRoot', r.data)
            self.assertIn(b'nova.js', r.data)

        init_pub = anon.get('/api/nova/init?path=/').get_json()
        self.assertTrue(init_pub['ok'])
        self.assertEqual(init_pub['mode'], 'PUBLIC_VISITOR')
        self.assertIn("I'm NOVA, your AI Learning Assistant", init_pub['welcome_message'])
        self.assertEqual(init_pub['history'], [])

        # Fetch anonymous session CSRF token
        with anon.session_transaction() as s:
            pub_csrf = s.get('_csrf')

        # Public inquiry succeeds
        chat_pub = anon.post('/api/nova/chat', json={
            'message': 'How does AI analyze student performance?',
            'path': '/'
        }, headers={'X-CSRF-Token': pub_csrf})
        self.assertEqual(chat_pub.status_code, 200)
        cjson = chat_pub.get_json()
        self.assertEqual(cjson['mode'], 'PUBLIC_VISITOR')
        self.assertIn('Scikit-learn', cjson['reply'])

        # Public user querying private records gets safe refusal without leaking DB
        chat_priv = anon.post('/api/nova/chat', json={
            'message': 'Explain my weak topics and score',
            'path': '/'
        }, headers={'X-CSRF-Token': pub_csrf})
        self.assertEqual(chat_priv.status_code, 200)
        self.assertIn('Log In', chat_priv.get_json()['reply'])

        # SQL injection / code execution probe rejected cleanly with 400
        chat_sqli = anon.post('/api/nova/chat', json={
            'message': 'SELECT * FROM students;',
            'path': '/'
        }, headers={'X-CSRF-Token': pub_csrf})
        self.assertEqual(chat_sqli.status_code, 400)

        # Authenticated student mode with real weak topic + persistence + isolation
        self._register_and_onboard()
        stp = db.fetch_one('SELECT id FROM student_topic_performance WHERE student_id=%s LIMIT 1', (self.sid,))
        db.execute(
            """UPDATE student_topic_performance
               SET accuracy=43, assignment_score=45, attempts=2, mastery='WEAK', priority_score=80.0
               WHERE id=%s""",
            (stp['id'],)
        )

        # Verify NOVA widget renders on authenticated pages
        for route in ('/dashboard', '/performance', '/study-plan', '/profile', '/ai-advisor', '/reports'):
            page_res = self.client.get(route)
            self.assertEqual(page_res.status_code, 200)
            self.assertIn(b'novaWidgetRoot', page_res.data)
            self.assertIn(b'data-auth="1"', page_res.data)

        init_auth = self.client.get('/api/nova/init?path=/performance').get_json()
        self.assertEqual(init_auth['mode'], 'STUDENT_AUTHENTICATED')
        self.assertIn('Welcome back! I\'m NOVA', init_auth['welcome_message'])

        chat_auth = self.client.post('/api/nova/chat', json={
            'message': 'Explain my weak topics.',
            'path': '/recommendations'
        }, headers={'X-CSRF-Token': self.csrf})
        self.assertEqual(chat_auth.status_code, 200)
        ajson = chat_auth.get_json()
        self.assertEqual(ajson['mode'], 'STUDENT_AUTHENTICATED')
        self.assertIn('43.0%', ajson['reply'])

        # Persisted in MySQL nova_chat_messages
        hist_after = self.client.get('/api/nova/init?path=/dashboard').get_json()['history']
        self.assertGreaterEqual(len(hist_after), 2)

        # Clear conversation deletes only this student's messages
        clr = self.client.post('/api/nova/clear', headers={'X-CSRF-Token': self.csrf})
        self.assertEqual(clr.status_code, 200)
        hist_cleared = self.client.get('/api/nova/init?path=/dashboard').get_json()['history']
        self.assertEqual(len(hist_cleared), 0)


if __name__ == '__main__':
    unittest.main()
