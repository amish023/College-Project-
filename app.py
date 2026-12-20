"""PERSONALISED LEARNING
AI-Based Personalized Learning System for Student Performance Analysis and Adaptive Study Plan Generation
"""

import io
import os
import json
import secrets
from datetime import date, datetime, timedelta
from flask import (
    Flask, render_template, request, redirect, url_for, session,
    flash, jsonify, abort, send_file, make_response
)
from werkzeug.security import generate_password_hash, check_password_hash
from config import Config
from utils import database as db
from utils.auth import login_required, owns_subject
from utils.mastery import predict_mastery, calculate_priority, explain_priority
from utils.recommendations import build_recommendations
from utils.study_planner import make_weekly_plan
from utils.analytics import generate_weekly_insights
from utils.portfolio_service import (
    AVATAR_UPLOAD_DIR, REPORT_STORAGE_DIR, ANIMATED_AVATARS, AVATAR_MAP,
    check_rate_limit, generate_share_token, hash_token, encrypt_token, decrypt_token, safe_external_url,
    save_avatar_upload, remove_avatar_file, compute_profile_completion,
    get_or_create_profile, compute_student_badges,
    ensure_portfolio_share, regenerate_portfolio_share,
    generate_qr_png_bytes, generate_qr_pdf_bytes
)
from utils.advisor_service import (
    analyze_student_progress, sync_advisor_tasks_progress,
    generate_advisor_tasks_for_student, confirm_add_advisor_task_to_plan
)
from utils.report_pdf import build_report_snapshot, generate_learning_report_pdf
from utils.nova_service import (
    PUBLIC_WELCOME, STUDENT_WELCOME, PUBLIC_SUGGESTIONS, STUDENT_SUGGESTIONS,
    service_metadata, detect_page_context, context_suggestion_for_page,
    load_student_nova_history, clear_student_nova_history, handle_nova_chat
)

app = Flask(__name__)
app.config.from_object(Config)

try:
    db.ensure_portfolio_schema()
except Exception:
    pass

# ---------------------------------------------------------
# CSRF PROTECTION & SECURITY HEADERS
# ---------------------------------------------------------
def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_urlsafe(24)
    return session['_csrf']

app.jinja_env.globals['csrf_token'] = csrf_token
app.jinja_env.globals['avatar_map'] = AVATAR_MAP

@app.before_request
def csrf_guard():
    if request.endpoint != 'static' and session.get('student_id'):
        if not db.fetch_one('SELECT id FROM students WHERE id=%s', (session['student_id'],)):
            session.clear()
    if request.method == 'POST' and request.endpoint not in {'login', 'register', 'lecture_progress'}:
        token = request.form.get('_csrf') or request.headers.get('X-CSRF-Token')
        if not token or token != session.get('_csrf'):
            abort(400, 'Invalid or missing CSRF security token.')

@app.after_request
def security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    return response

# ---------------------------------------------------------
# STUDENT HELPERS & DATA ISOLATION
# ---------------------------------------------------------
def current_student():
    sid = session.get('student_id')
    if not sid:
        return None
    return db.fetch_one('SELECT * FROM students WHERE id=%s', (sid,))

def current_preferences():
    sid = session.get('student_id')
    if not sid:
        return None
    return db.fetch_one('SELECT * FROM student_preferences WHERE student_id=%s', (sid,))

def student_topic_rows(student_id=None):
    sid = student_id or session.get('student_id')
    if not sid:
        return []
    sql = """
        SELECT stp.*, t.id AS topic_id, t.name AS topic_name, m.id AS module_id, m.name AS module_name,
               s.id AS subject_id, s.name AS subject_name, ss.priority AS subject_priority
        FROM student_topic_performance stp
        JOIN topics t ON t.id = stp.topic_id
        JOIN modules m ON m.id = t.module_id
        JOIN subjects s ON s.id = m.subject_id
        JOIN student_subjects ss ON ss.subject_id = s.id AND ss.student_id = stp.student_id
        WHERE stp.student_id = %s AND ss.is_active = 1
        ORDER BY stp.priority_score DESC
    """
    return db.fetch_all(sql, (sid,))

def get_greeting(name):
    hour = datetime.now().hour
    if 5 <= hour < 12:
        greeting = "Good Morning"
    elif 12 <= hour < 17:
        greeting = "Good Afternoon"
    else:
        greeting = "Good Evening"
    return f"{greeting}, {name} 👋"

@app.context_processor
def inject_globals():
    student = current_student()
    greeting = get_greeting(student['full_name'].split()[0]) if student else "Welcome 👋"
    profile_row = None
    if student:
        try:
            profile_row = get_or_create_profile(student['id'])
        except Exception:
            profile_row = None
    return {
        'current_student': student,
        'current_profile': profile_row,
        'avatar_map': AVATAR_MAP,
        'animated_avatars': ANIMATED_AVATARS,
        'student_greeting': greeting,
        'now_year': datetime.now().year
    }

# ---------------------------------------------------------
# ADAPTIVE REGENERATION LOOP
# ---------------------------------------------------------
def regenerate_adaptive_plan(student_id):
    """
    Core adaptive loop:
    Evaluates latest student topic performance, generates tailored AI recommendations,
    and updates the dynamic study plan and to-do tasks.
    """
    pref = db.fetch_one('SELECT * FROM student_preferences WHERE student_id=%s', (student_id,))
    if not pref:
        return
        
    topic_rows = student_topic_rows(student_id)
    if not topic_rows:
        # If student has selected subjects but no topic rows yet, initialize them
        initialize_student_topics(student_id)
        topic_rows = student_topic_rows(student_id)
        
    days_left = (pref['target_date'] - date.today()).days if pref.get('target_date') else None
    recommendations = build_recommendations(topic_rows, pref.get('hours_per_week', 10), days_left)
    
    # Store recommendations in database
    db.execute('DELETE FROM recommendations WHERE student_id=%s', (student_id,))
    for rec in recommendations:
        db.execute(
            """INSERT INTO recommendations (student_id, subject_id, topic_id, priority, priority_score, reason, activity, duration)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (student_id, rec['subject_id'], rec['topic_id'], rec['priority'], rec['priority_score'], rec['reason'], rec['activity'], rec['duration'])
        )
        
    # Mark old AI pending tasks as SUPERSEDED
    db.execute(
        "UPDATE study_tasks SET status='SUPERSEDED' WHERE student_id=%s AND source='AI' AND status='PENDING'",
        (student_id,)
    )
    
    # Generate new schedule
    new_plan_tasks = make_weekly_plan(
        recommendations,
        pref.get('preferred_days'),
        pref.get('session_duration'),
        pref.get('hours_per_week')
    )
    
    for task in new_plan_tasks:
        db.execute(
            """INSERT INTO study_tasks (student_id, subject_id, topic_id, title, description, priority, duration, due_date, status, source)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', 'AI')""",
            (student_id, task['subject_id'], task['topic_id'], task['title'], task['description'], task['priority'], task['duration'], task['due_date'])
        )

def initialize_student_topics(student_id):
    """Initializes baseline performance rows for newly customized subjects."""
    selected_subjects = db.fetch_all(
        'SELECT subject_id, priority FROM student_subjects WHERE student_id=%s AND is_active=1',
        (student_id,)
    )
    for subj in selected_subjects:
        topics = db.fetch_all(
            'SELECT t.id FROM topics t JOIN modules m ON m.id = t.module_id WHERE m.subject_id=%s',
            (subj['subject_id'],)
        )
        for t in topics:
            db.execute(
                """INSERT IGNORE INTO student_topic_performance 
                   (student_id, topic_id, quiz_score, accuracy, attempts, time_spent, previous_score, assignment_score, study_hours, difficulty, lecture_completion, improvement, mastery, priority_score, priority)
                   VALUES (%s, %s, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 'MODERATE', 50.0, %s)""",
                (student_id, t['id'], subj['priority'])
            )

# ---------------------------------------------------------
# AUTHENTICATION & LOGIN FLOW
# ---------------------------------------------------------
@app.route('/')
def index():
    if session.get('student_id'):
        return redirect(url_for('dashboard'))
    return render_template('landing.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('student_id'):
        return redirect(url_for('dashboard'))
        
    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        roll_number = request.form.get('roll_number', '').strip() or None
        
        if len(full_name) < 2:
            flash('Please enter your full name.', 'danger')
        elif not email or '@' not in email:
            flash('Please enter a valid email address.', 'danger')
        elif len(password) < 8:
            flash('Password must be at least 8 characters long.', 'danger')
        elif password != confirm_password:
            flash('Passwords do not match.', 'danger')
        elif db.fetch_one('SELECT id FROM students WHERE email=%s', (email,)):
            flash('An account with this email already exists.', 'danger')
        else:
            hashed = generate_password_hash(password)
            sid = db.execute(
                'INSERT INTO students (full_name, email, password_hash, roll_number) VALUES (%s, %s, %s, %s)',
                (full_name, email, hashed, roll_number)
            )
            session.clear()
            session['student_id'] = sid
            csrf_token()
            flash('Welcome to Personalised Learning! Please choose your semester to get started.', 'success')
            return redirect(url_for('select_semester'))
            
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('student_id'):
        return redirect(url_for('dashboard'))
        
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        
        student = db.fetch_one('SELECT * FROM students WHERE email=%s', (email,))
        if student and check_password_hash(student['password_hash'], password):
            session.clear()
            session['student_id'] = student['id']
            csrf_token()
            
            # Step 1: Check semester
            if student['current_semester'] is None:
                return redirect(url_for('select_semester'))
                
            # Step 2: Check subjects
            has_subjects = db.fetch_one(
                'SELECT 1 FROM student_subjects WHERE student_id=%s AND is_active=1',
                (student['id'],)
            )
            if not has_subjects:
                return redirect(url_for('select_subjects'))
                
            # Step 3: Check preferences
            pref = db.fetch_one('SELECT 1 FROM student_preferences WHERE student_id=%s', (student['id'],))
            if not pref:
                return redirect(url_for('onboarding'))
                
            return redirect(url_for('dashboard'))
            
        flash('Invalid email address or password.', 'danger')
        
    return render_template('login.html')

@app.route('/logout', methods=['GET', 'POST'])
def logout():
    session.clear()
    flash('You have been securely logged out.', 'info')
    return redirect(url_for('login'))

# ---------------------------------------------------------
# ONBOARDING FLOW: SEMESTER & SUBJECT CUSTOMIZATION
# ---------------------------------------------------------
@app.route('/select-semester', methods=['GET', 'POST'])
@login_required
def select_semester():
    student = current_student()
    if request.method == 'POST':
        semester_val = request.form.get('semester')
        
        # Strict backend validation (Section 7)
        if not semester_val or not semester_val.isdigit() or int(semester_val) not in range(1, 9):
            flash('Invalid semester selection. Choose between Semester 1 and 8.', 'danger')
            return redirect(url_for('select_semester'))
            
        sem_num = int(semester_val)
        db.execute('UPDATE students SET current_semester=%s WHERE id=%s', (sem_num, session['student_id']))
        flash(f'Semester {sem_num} selected successfully! Now customize your subjects.', 'success')
        return redirect(url_for('select_subjects'))
        
    semesters = db.fetch_all('SELECT * FROM semesters ORDER BY semester_number')
    return render_template('select_semester.html', semesters=semesters, current_sem=student.get('current_semester'))

@app.route('/select-subjects', methods=['GET', 'POST'])
@login_required
def select_subjects():
    student = current_student()
    sem_num = student.get('current_semester')
    if not sem_num:
        flash('Please choose your semester first.', 'warning')
        return redirect(url_for('select_semester'))
        
    if request.method == 'POST':
        selected_ids = request.form.getlist('subjects')
        if not selected_ids:
            flash('Please select at least one subject to focus on.', 'warning')
            return redirect(url_for('select_subjects'))
            
        # Deactivate previous active subjects for this student
        db.execute('UPDATE student_subjects SET is_active=0 WHERE student_id=%s', (session['student_id'],))
        
        for sub_id in selected_ids:
            priority = request.form.get(f'priority_{sub_id}', 'MEDIUM')
            if priority not in {'HIGH', 'MEDIUM', 'LOW'}:
                priority = 'MEDIUM'
            db.execute(
                """INSERT INTO student_subjects (student_id, subject_id, priority, is_active)
                   VALUES (%s, %s, %s, 1)
                   ON DUPLICATE KEY UPDATE is_active=1, priority=VALUES(priority)""",
                (session['student_id'], int(sub_id), priority)
            )
            
        initialize_student_topics(session['student_id'])
        
        pref = current_preferences()
        if not pref:
            flash('Subjects saved! Now let us customize your study goals and preferences.', 'success')
            return redirect(url_for('onboarding'))
        else:
            regenerate_adaptive_plan(session['student_id'])
            flash('Subjects customized successfully! Your adaptive plan has been refreshed.', 'success')
            return redirect(url_for('dashboard'))
            
    # Fetch semester subjects
    semester_row = db.fetch_one('SELECT id FROM semesters WHERE semester_number=%s', (sem_num,))
    subjects = []
    if semester_row:
        subjects = db.fetch_all(
            """SELECT s.* FROM subjects s
               JOIN semester_subjects ss ON ss.subject_id = s.id
               WHERE ss.semester_id = %s ORDER BY s.name""",
            (semester_row['id'],)
        )
        
    student_sub_rows = db.fetch_all(
        'SELECT subject_id, priority FROM student_subjects WHERE student_id=%s AND is_active=1',
        (session['student_id'],)
    )
    current_selected = {row['subject_id']: row['priority'] for row in student_sub_rows}
    
    return render_template('select_subjects.html', semester_num=sem_num, subjects=subjects, current_selected=current_selected)

@app.route('/onboarding', methods=['GET', 'POST'])
@login_required
def onboarding():
    if request.method == 'POST':
        goal = request.form.get('learning_goal', '').strip()
        target_date_val = request.form.get('target_date', '')
        hours = request.form.get('hours_per_week', 10)
        days = request.form.getlist('preferred_days')
        duration = request.form.get('session_duration', 45)
        learning_style = request.form.get('learning_style', 'Balanced')
        
        if not goal or not target_date_val:
            flash('Please specify both your learning goal and target completion date.', 'danger')
            return redirect(url_for('onboarding'))
            
        try:
            target_date = datetime.strptime(target_date_val, '%Y-%m-%d').date()
            if target_date <= date.today():
                flash('Target date must be in the future.', 'warning')
                return redirect(url_for('onboarding'))
        except ValueError:
            flash('Invalid date format.', 'danger')
            return redirect(url_for('onboarding'))
            
        preferred_days_str = ",".join(days) if days else "Monday,Wednesday,Friday"
        
        db.execute(
            """INSERT INTO student_preferences (student_id, learning_goal, target_date, hours_per_week, preferred_days, session_duration, learning_style)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE 
                 learning_goal=VALUES(learning_goal),
                 target_date=VALUES(target_date),
                 hours_per_week=VALUES(hours_per_week),
                 preferred_days=VALUES(preferred_days),
                 session_duration=VALUES(session_duration),
                 learning_style=VALUES(learning_style)""",
            (session['student_id'], goal, target_date, int(hours), preferred_days_str, int(duration), learning_style)
        )
        
        regenerate_adaptive_plan(session['student_id'])
        flash('Preferences saved! Welcome to your personalized dashboard.', 'success')
        return redirect(url_for('dashboard'))
        
    pref = current_preferences()
    return render_template('onboarding.html', pref=pref)

# ---------------------------------------------------------
# DASHBOARD & PROFILE
# ---------------------------------------------------------
@app.route('/dashboard')
@login_required
def dashboard():
    student = current_student()
    if not student.get('current_semester'):
        return redirect(url_for('select_semester'))
        
    pref = current_preferences()
    if not pref:
        return redirect(url_for('onboarding'))
        
    sid = session['student_id']
    topic_rows = student_topic_rows(sid)
    
    # Days until target
    days_remaining = None
    if pref.get('target_date'):
        days_remaining = max(0, (pref['target_date'] - date.today()).days)
        
    # Aggregate Stats
    attempt_stats = db.fetch_one(
        """SELECT COUNT(*) AS total_attempts,
                  COALESCE(ROUND(AVG(accuracy), 1), 0.0) AS avg_accuracy,
                  COALESCE(ROUND(AVG(score), 1), 0.0) AS avg_score
           FROM assignment_attempts WHERE student_id=%s""",
        (sid,)
    )
    
    lecture_stats = db.fetch_one(
        "SELECT COUNT(*) AS completed_lectures FROM lecture_progress WHERE student_id=%s AND status='COMPLETED'",
        (sid,)
    )
    
    study_hours_data = db.fetch_one(
        "SELECT COALESCE(ROUND(SUM(time_spent_minutes)/60.0, 1), 0.0) AS total_hours FROM assignment_attempts WHERE student_id=%s",
        (sid,)
    )
    
    # Recommendations
    recommendations = db.fetch_all(
        """SELECT r.*, t.name AS topic_name, s.name AS subject_name
           FROM recommendations r
           JOIN topics t ON t.id = r.topic_id
           JOIN subjects s ON s.id = r.subject_id
           WHERE r.student_id=%s ORDER BY r.priority_score DESC LIMIT 4""",
        (sid,)
    )
    
    # Pending tasks for today/upcoming
    today = date.today()
    tasks = db.fetch_all(
        """SELECT * FROM study_tasks 
           WHERE student_id=%s AND status='PENDING' 
           ORDER BY due_date ASC, priority='HIGH' DESC LIMIT 6""",
        (sid,)
    )
    
    # Mastery counts
    strong_topics = [t for t in topic_rows if t.get('mastery') == 'STRONG']
    moderate_topics = [t for t in topic_rows if t.get('mastery') == 'MODERATE']
    weak_topics = [t for t in topic_rows if t.get('mastery') == 'WEAK']
    
    # Chart.js Data
    # 1. Performance trend (last 7 attempts)
    recent_attempts = db.fetch_all(
        """SELECT aa.score, aa.accuracy, DATE_FORMAT(aa.submitted_at, '%%b %%d') AS submit_date
           FROM assignment_attempts aa
           WHERE aa.student_id=%s
           ORDER BY aa.submitted_at ASC LIMIT 7""",
        (sid,)
    )
    
    # 2. Subject Performance
    subject_perf = db.fetch_all(
        """SELECT s.name, COALESCE(ROUND(AVG(stp.accuracy), 1), 0) AS avg_acc
           FROM student_subjects ss
           JOIN subjects s ON s.id = ss.subject_id
           LEFT JOIN modules m ON m.subject_id = s.id
           LEFT JOIN topics t ON t.module_id = m.id
           LEFT JOIN student_topic_performance stp ON stp.topic_id = t.id AND stp.student_id = ss.student_id
           WHERE ss.student_id=%s AND ss.is_active=1
           GROUP BY s.id, s.name""",
        (sid,)
    )
    
    return render_template(
        'dashboard.html',
        student=student,
        pref=pref,
        days_remaining=days_remaining,
        attempt_stats=attempt_stats,
        lecture_stats=lecture_stats,
        study_hours_data=study_hours_data,
        recommendations=recommendations,
        tasks=tasks,
        strong_topics=strong_topics,
        moderate_topics=moderate_topics,
        weak_topics=weak_topics,
        recent_attempts=recent_attempts,
        subject_perf=subject_perf
    )

def _split_tags(raw_text):
    if not raw_text:
        return []
    return [item.strip() for item in str(raw_text).replace('\n', ',').split(',') if item.strip()]


def build_profile_analytics_context(sid):
    student = db.fetch_one('SELECT * FROM students WHERE id=%s', (sid,))
    pref = db.fetch_one('SELECT * FROM student_preferences WHERE student_id=%s', (sid,))
    profile_row = get_or_create_profile(sid)
    student_subjects = db.fetch_all(
        """SELECT s.id, s.name, s.code, ss.priority
           FROM student_subjects ss
           JOIN subjects s ON s.id = ss.subject_id
           WHERE ss.student_id=%s AND ss.is_active=1""",
        (sid,)
    )
    topic_rows = student_topic_rows(sid)
    strong_count = sum(1 for t in topic_rows if t.get('mastery') == 'STRONG')
    moderate_count = sum(1 for t in topic_rows if t.get('mastery') == 'MODERATE')
    weak_count = sum(1 for t in topic_rows if t.get('mastery') == 'WEAK')

    lec_stats = db.fetch_one(
        "SELECT COUNT(*) AS cnt FROM lecture_progress WHERE student_id=%s AND status='COMPLETED'",
        (sid,)
    ) or {'cnt': 0}
    total_lec = db.fetch_one(
        """SELECT COUNT(l.id) AS cnt FROM lectures l
           JOIN modules m ON m.id=l.module_id
           JOIN student_subjects ss ON ss.subject_id=m.subject_id
           WHERE ss.student_id=%s AND ss.is_active=1""",
        (sid,)
    ) or {'cnt': 0}
    attempt_stats = db.fetch_one(
        """SELECT COUNT(*) AS total_attempts, COALESCE(AVG(accuracy), 0) AS avg_accuracy,
                  COALESCE(AVG(score), 0) AS avg_score
           FROM assignment_attempts WHERE student_id=%s""",
        (sid,)
    ) or {'total_attempts': 0, 'avg_accuracy': 0, 'avg_score': 0}
    task_stats = db.fetch_one(
        """SELECT COUNT(*) AS total_tasks,
                  SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed_tasks
           FROM ai_advisor_tasks WHERE student_id=%s""",
        (sid,)
    ) or {'total_tasks': 0, 'completed_tasks': 0}
    study_hours = round(sum(float(t.get('study_hours') or 0) for t in topic_rows), 1)

    subject_perf = []
    for subj in student_subjects:
        s_topics = [t for t in topic_rows if t['subject_id'] == subj['id']]
        avg_sc = round(sum(float(t.get('accuracy') or t.get('assignment_score') or 0) for t in s_topics) / len(s_topics), 1) if s_topics else 0.0
        subject_perf.append({'name': subj['name'], 'score': avg_sc, 'priority': subj['priority']})

    completion_pct, completion_pillars = compute_profile_completion(student, profile_row, pref)
    badges = compute_student_badges(
        sid, profile_row, completion_pct, lec_stats['cnt'], attempt_stats, strong_count
    )
    share_row = ensure_portfolio_share(sid)
    recent_reports = db.fetch_all(
        """SELECT id, title, period_type, period_start, period_end, created_at
           FROM learning_reports WHERE student_id=%s ORDER BY created_at DESC LIMIT 4""",
        (sid,)
    )

    return {
        'student': student,
        'pref': pref,
        'profile': profile_row,
        'subjects': student_subjects,
        'topic_rows': topic_rows,
        'mastery_counts': {'STRONG': strong_count, 'MODERATE': moderate_count, 'WEAK': weak_count},
        'lectures_completed': lec_stats['cnt'],
        'total_lectures': total_lec['cnt'],
        'attempt_stats': attempt_stats,
        'task_stats': task_stats,
        'study_hours': study_hours,
        'subject_perf': subject_perf,
        'completion_pct': completion_pct,
        'completion_pillars': completion_pillars,
        'badges': badges,
        'share': share_row,
        'recent_reports': recent_reports,
        'skills_list': _split_tags(profile_row.get('technical_skills')),
        'languages_list': _split_tags(profile_row.get('programming_languages')),
        'frameworks_list': _split_tags(profile_row.get('frameworks_tools')),
        'interests_list': _split_tags(profile_row.get('areas_of_interest')),
    }


@app.route('/profile')
@login_required
def profile():
    ctx = build_profile_analytics_context(session['student_id'])
    return render_template('profile.html', **ctx)


@app.route('/profile/edit', methods=['GET', 'POST'])
@login_required
def profile_edit():
    sid = session['student_id']
    student = current_student()
    pref = current_preferences()
    profile_row = get_or_create_profile(sid)

    if request.method == 'POST':
        full_name = (request.form.get('full_name') or '').strip()
        if full_name:
            db.execute('UPDATE students SET full_name=%s WHERE id=%s', (full_name[:120], sid))

        display_name = (request.form.get('display_name') or '').strip()[:120] or None
        headline = (request.form.get('headline') or '').strip()[:180] or None
        short_bio = (request.form.get('short_bio') or '').strip()[:2000] or None
        city = (request.form.get('city') or '').strip()[:80] or None
        state = (request.form.get('state') or '').strip()[:80] or None
        college_name = (request.form.get('college_name') or '').strip()[:180] or None
        department = (request.form.get('department') or '').strip()[:140] or None
        degree_course = (request.form.get('degree_course') or '').strip()[:140] or None
        academic_year = (request.form.get('academic_year') or '').strip()[:40] or None

        def _parse_year(val):
            v = (val or '').strip()
            if v.isdigit() and 1990 <= int(v) <= 2045:
                return int(v)
            return None

        enrollment_year = _parse_year(request.form.get('enrollment_year'))
        expected_graduation_year = _parse_year(request.form.get('expected_graduation_year'))

        subjects_of_interest = (request.form.get('subjects_of_interest') or '').strip()[:2000] or None
        technical_skills = (request.form.get('technical_skills') or '').strip()[:2000] or None
        programming_languages = (request.form.get('programming_languages') or '').strip()[:2000] or None
        frameworks_tools = (request.form.get('frameworks_tools') or '').strip()[:2000] or None
        areas_of_interest = (request.form.get('areas_of_interest') or '').strip()[:2000] or None
        career_objective = (request.form.get('career_objective') or '').strip()[:2000] or None
        preferred_job_role = (request.form.get('preferred_job_role') or '').strip()[:140] or None
        certifications = (request.form.get('certifications') or '').strip()[:3000] or None
        projects_achievements = (request.form.get('projects_achievements') or '').strip()[:4000] or None

        github_url = safe_external_url(request.form.get('github_url'))
        linkedin_url = safe_external_url(request.form.get('linkedin_url'))
        portfolio_url = safe_external_url(request.form.get('portfolio_url'))

        db.execute(
            """UPDATE student_profiles SET
                 display_name=%s, headline=%s, short_bio=%s, city=%s, state=%s,
                 college_name=%s, department=%s, degree_course=%s, academic_year=%s,
                 enrollment_year=%s, expected_graduation_year=%s,
                 subjects_of_interest=%s,
                 technical_skills=%s, programming_languages=%s, frameworks_tools=%s,
                 areas_of_interest=%s, career_objective=%s, preferred_job_role=%s,
                 certifications=%s, projects_achievements=%s,
                 github_url=%s, linkedin_url=%s, portfolio_url=%s
               WHERE student_id=%s""",
            (
                display_name, headline, short_bio, city, state,
                college_name, department, degree_course, academic_year,
                enrollment_year, expected_graduation_year,
                subjects_of_interest,
                technical_skills, programming_languages, frameworks_tools,
                areas_of_interest, career_objective, preferred_job_role,
                certifications, projects_achievements,
                github_url, linkedin_url, portfolio_url,
                sid
            )
        )

        # Also update learning preferences if provided cleanly
        goal = (request.form.get('learning_goal') or '').strip()
        target_date_val = (request.form.get('target_date') or '').strip()
        if pref and goal:
            hours = request.form.get('hours_per_week', pref.get('hours_per_week') or 10)
            duration = request.form.get('session_duration', pref.get('session_duration') or 45)
            learning_style = request.form.get('learning_style', pref.get('learning_style') or 'Balanced')
            days = request.form.getlist('preferred_days')
            preferred_days_str = ",".join(days) if days else (pref.get('preferred_days') or "Monday,Wednesday,Friday")
            try:
                parsed_date = datetime.strptime(target_date_val, '%Y-%m-%d').date() if target_date_val else pref.get('target_date')
                db.execute(
                    """UPDATE student_preferences
                       SET learning_goal=%s, target_date=%s, hours_per_week=%s,
                           session_duration=%s, learning_style=%s, preferred_days=%s
                       WHERE student_id=%s""",
                    (goal, parsed_date, int(hours), int(duration), learning_style, preferred_days_str, sid)
                )
            except ValueError:
                pass

        # Recompute and persist completion percentage
        updated_student = current_student()
        updated_profile = get_or_create_profile(sid)
        updated_pref = current_preferences()
        pct, _ = compute_profile_completion(updated_student, updated_profile, updated_pref)
        db.execute('UPDATE student_profiles SET completion_percentage=%s WHERE student_id=%s', (pct, sid))

        flash('Your student portfolio profile has been saved.', 'success')
        return redirect(url_for('profile'))

    completion_pct, completion_pillars = compute_profile_completion(student, profile_row, pref)
    return render_template(
        'profile_edit.html',
        student=student,
        pref=pref,
        profile=profile_row,
        completion_pct=completion_pct,
        completion_pillars=completion_pillars
    )


@app.route('/profile/avatar', methods=['POST'])
@login_required
def profile_avatar():
    sid = session['student_id']
    profile_row = get_or_create_profile(sid)
    action = (request.form.get('action') or '').strip().lower()

    if action == 'upload':
        photo = request.files.get('avatar_file')
        if not photo or not photo.filename:
            flash('Please select a JPEG, PNG, or WebP image file.', 'warning')
            return redirect(url_for('profile'))
        crop_params = {
            'zoom': request.form.get('crop_zoom', 1.0),
            'x': request.form.get('crop_x', 0.0),
            'y': request.form.get('crop_y', 0.0),
        }
        try:
            new_filename = save_avatar_upload(photo, crop_params=crop_params)
            old_filename = profile_row.get('photo_filename')
            db.execute(
                "UPDATE student_profiles SET avatar_mode='PHOTO', photo_filename=%s, photo_crop_json=%s WHERE student_id=%s",
                (new_filename, json.dumps(crop_params), sid)
            )
            if old_filename and old_filename != new_filename:
                remove_avatar_file(old_filename)
            flash('Profile photo uploaded and updated successfully!', 'success')
        except ValueError as err:
            flash(str(err), 'danger')
        return redirect(url_for('profile'))

    if action == 'animated':
        anim_id = (request.form.get('animated_avatar_id') or '').strip()
        if anim_id not in AVATAR_MAP:
            flash('Invalid animated avatar selection.', 'danger')
            return redirect(url_for('profile'))
        db.execute(
            "UPDATE student_profiles SET avatar_mode='ANIMATED', animated_avatar_id=%s WHERE student_id=%s",
            (anim_id, sid)
        )
        flash(f"Switched avatar to {AVATAR_MAP[anim_id]['name']}.", 'success')
        return redirect(url_for('profile'))

    if action == 'initials':
        db.execute("UPDATE student_profiles SET avatar_mode='INITIALS' WHERE student_id=%s", (sid,))
        flash('Switched to your default initials avatar.', 'info')
        return redirect(url_for('profile'))

    if action == 'remove':
        old_filename = profile_row.get('photo_filename')
        db.execute(
            "UPDATE student_profiles SET avatar_mode='INITIALS', photo_filename=NULL, photo_crop_json=NULL WHERE student_id=%s",
            (sid,)
        )
        if old_filename:
            remove_avatar_file(old_filename)
        flash('Uploaded profile photo removed.', 'info')
        return redirect(url_for('profile'))

    flash('Unsupported avatar action.', 'warning')
    return redirect(url_for('profile'))


@app.route('/media/avatar/<path:filename>')
@login_required
def serve_my_avatar(filename):
    """Strictly serves only the authenticated student's own uploaded avatar."""
    sid = session['student_id']
    profile_row = get_or_create_profile(sid)
    safe_name = os.path.basename(filename)
    if not profile_row.get('photo_filename') or profile_row['photo_filename'] != safe_name:
        abort(403)
    file_path = AVATAR_UPLOAD_DIR / safe_name
    if not file_path.exists() or not file_path.is_file():
        abort(404)
    return send_file(io.BytesIO(file_path.read_bytes()), mimetype='image/webp', max_age=3600)


# ---------------------------------------------------------
# DIGITAL PORTFOLIO & QR SHARING
# ---------------------------------------------------------
def _resolve_active_portfolio_share(raw_token):
    if not raw_token or len(raw_token) > 120:
        return None
    share = db.fetch_one(
        'SELECT * FROM portfolio_shares WHERE token_hash=%s',
        (hash_token(raw_token),)
    )
    if not share:
        return None
    if not share.get('is_active') or share.get('revoked_at') is not None:
        return None
    exp = share.get('expires_at')
    if exp and exp < datetime.now():
        return None
    return share


def _build_public_portfolio_payload(share_row, raw_token):
    """Builds strictly sanitized public view data respecting every privacy flag."""
    sid = share_row['student_id']
    full_ctx = build_profile_analytics_context(sid)
    student = full_ctx['student'] or {}
    profile_row = full_ctx['profile'] or {}
    pref = full_ctx['pref'] or {}

    show_profile = bool(share_row.get('show_public_profile'))
    show_college = bool(share_row.get('show_college'))
    show_academic = bool(share_row.get('show_academic'))
    show_skills = bool(share_row.get('show_skills'))
    show_projects = bool(share_row.get('show_projects'))
    show_goals = bool(share_row.get('show_goals'))
    show_progress = bool(share_row.get('show_progress'))
    show_reports = bool(share_row.get('show_reports'))
    show_certificates = bool(share_row.get('show_certificates'))

    approved_reports = []
    if show_reports:
        rows = db.fetch_all(
            """SELECT lr.title, lr.period_type, lr.period_start, lr.period_end,
                      rs.token_encrypted, lr.created_at
               FROM learning_reports lr
               JOIN report_shares rs ON rs.report_id = lr.id
               WHERE lr.student_id=%s AND rs.is_active=1 AND rs.revoked_at IS NULL
                 AND (rs.expires_at IS NULL OR rs.expires_at >= NOW())
               ORDER BY lr.created_at DESC LIMIT 5""",
            (sid,)
        )
        for r in rows:
            tok = decrypt_token(r.get('token_encrypted'))
            if tok:
                try:
                    s_url = url_for('public_shared_report', token=tok, _external=True)
                except Exception:
                    s_url = f"/shared-report/{tok}"
                approved_reports.append({
                    'title': r['title'],
                    'period_type': r['period_type'],
                    'period_start': r['period_start'],
                    'period_end': r['period_end'],
                    'share_url': s_url,
                    'created_at': r['created_at']
                })

    public_profile_proxy = {
        'avatar_mode': profile_row.get('avatar_mode') if show_profile else 'INITIALS',
        'animated_avatar_id': profile_row.get('animated_avatar_id') if show_profile else 'nova-scholar',
        'photo_filename': profile_row.get('photo_filename') if show_profile else None,
    }
    display_name = (profile_row.get('display_name') or student.get('full_name') or 'Student') if show_profile else 'Verified Student Scholar'
    loc_parts = [p for p in [profile_row.get('city'), profile_row.get('state')] if p]
    city_state = ', '.join(loc_parts) if (show_profile and loc_parts) else None

    return {
        'raw_token': raw_token,
        'share': share_row,
        'display_name': display_name,
        'public_profile_proxy': public_profile_proxy,
        'headline': (profile_row.get('headline') if show_profile else None),
        'short_bio': (profile_row.get('short_bio') if show_profile else None),
        'city_state': city_state,
        'show_profile': show_profile,
        'show_college': show_college,
        'show_academic': show_academic,
        'show_skills': show_skills,
        'show_projects': show_projects,
        'show_goals': show_goals,
        'show_progress': show_progress,
        'show_reports': show_reports,
        'show_certificates': show_certificates,
        'academic': {
            'semester': student.get('current_semester'),
            'college_name': profile_row.get('college_name') if show_college else None,
            'department': profile_row.get('department'),
            'degree_course': profile_row.get('degree_course'),
            'academic_year': profile_row.get('academic_year'),
            'learning_goal': pref.get('learning_goal') if show_goals else None,
            'subjects': [s['name'] for s in full_ctx['subjects']]
        } if show_academic else None,
        'skills': {
            'technical': full_ctx['skills_list'],
            'languages': full_ctx['languages_list'],
            'frameworks': full_ctx['frameworks_list'],
            'interests': full_ctx['interests_list'],
            'preferred_role': profile_row.get('preferred_job_role'),
        } if show_skills else None,
        'projects': {
            'projects_achievements': profile_row.get('projects_achievements'),
            'certifications': profile_row.get('certifications') if show_certificates else None,
            'github_url': profile_row.get('github_url'),
            'linkedin_url': profile_row.get('linkedin_url'),
            'portfolio_url': profile_row.get('portfolio_url'),
        } if show_projects else None,
        'progress': {
            'mastery_counts': full_ctx['mastery_counts'],
            'lectures_completed': full_ctx['lectures_completed'],
            'total_lectures': full_ctx['total_lectures'],
            'avg_score': round(float(full_ctx['attempt_stats'].get('avg_score') or 0), 1),
            'avg_accuracy': round(float(full_ctx['attempt_stats'].get('avg_accuracy') or 0), 1),
            'total_attempts': int(full_ctx['attempt_stats'].get('total_attempts') or 0),
            'study_hours': full_ctx['study_hours'],
            'subject_perf': full_ctx['subject_perf'],
            'badges': full_ctx['badges'],
        } if show_progress else None,
        'approved_reports': approved_reports,
    }


@app.route('/portfolio')
@login_required
def portfolio():
    sid = session['student_id']
    ctx = build_profile_analytics_context(sid)
    share_row = ctx['share']
    raw_token = decrypt_token(share_row.get('token_encrypted')) if share_row else None
    if not raw_token:
        raw_token = regenerate_portfolio_share(sid)
        share_row = ensure_portfolio_share(sid)
    public_url = url_for('public_portfolio', token=raw_token, _external=True)
    return render_template(
        'portfolio.html',
        **{**ctx, 'share': share_row, 'raw_token': raw_token, 'public_url': public_url}
    )


@app.route('/portfolio/privacy', methods=['GET', 'POST'])
@login_required
def portfolio_privacy():
    sid = session['student_id']
    share_row = ensure_portfolio_share(sid)

    if request.method == 'POST':
        is_active = 1 if request.form.get('is_active') == '1' else 0
        show_public_profile = 1 if request.form.get('show_public_profile') == '1' else 0
        show_college = 1 if request.form.get('show_college') == '1' else 0
        show_academic = 1 if request.form.get('show_academic') == '1' else 0
        show_skills = 1 if request.form.get('show_skills') == '1' else 0
        show_projects = 1 if request.form.get('show_projects') == '1' else 0
        show_goals = 1 if request.form.get('show_goals') == '1' else 0
        show_progress = 1 if request.form.get('show_progress') == '1' else 0
        show_reports = 1 if request.form.get('show_reports') == '1' else 0
        show_certificates = 1 if request.form.get('show_certificates') == '1' else 0

        exp_raw = (request.form.get('expires_at') or '').strip()
        expires_at = None
        if exp_raw:
            try:
                expires_at = datetime.strptime(exp_raw, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
            except ValueError:
                flash('Invalid expiration date format.', 'danger')
                return redirect(url_for('portfolio_privacy'))

        revoked_sql = "NULL" if is_active else "COALESCE(revoked_at, NOW())"
        db.execute(
            f"""UPDATE portfolio_shares
                SET is_active=%s, show_public_profile=%s, show_college=%s, show_academic=%s,
                    show_skills=%s, show_projects=%s, show_goals=%s, show_progress=%s,
                    show_reports=%s, show_certificates=%s, expires_at=%s, revoked_at={revoked_sql}
                WHERE student_id=%s""",
            (
                is_active, show_public_profile, show_college, show_academic,
                show_skills, show_projects, show_goals, show_progress,
                show_reports, show_certificates, expires_at, sid
            )
        )
        flash('Portfolio sharing & privacy controls updated.', 'success')
        return redirect(url_for('portfolio'))

    return render_template('portfolio_privacy.html', share=share_row)


@app.route('/portfolio/qr/png')
@login_required
def portfolio_qr_png():
    sid = session['student_id']
    share_row = ensure_portfolio_share(sid)
    raw_token = decrypt_token(share_row.get('token_encrypted'))
    if not raw_token:
        raw_token = regenerate_portfolio_share(sid)
    public_url = url_for('public_portfolio', token=raw_token, _external=True)
    png_bytes = generate_qr_png_bytes(public_url)
    resp = make_response(png_bytes)
    resp.headers['Content-Type'] = 'image/png'
    if request.args.get('download') == '1':
        resp.headers['Content-Disposition'] = 'attachment; filename="personalised-learning-portfolio-qr.png"'
    else:
        resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/portfolio/qr/pdf')
@login_required
def portfolio_qr_pdf():
    sid = session['student_id']
    student = current_student()
    profile_row = get_or_create_profile(sid)
    share_row = ensure_portfolio_share(sid)
    raw_token = decrypt_token(share_row.get('token_encrypted'))
    if not raw_token:
        raw_token = regenerate_portfolio_share(sid)
    public_url = url_for('public_portfolio', token=raw_token, _external=True)
    display_name = profile_row.get('display_name') or student['full_name']
    pdf_bytes = generate_qr_pdf_bytes(public_url, display_name, headline=profile_row.get('headline'))
    resp = make_response(pdf_bytes)
    resp.headers['Content-Type'] = 'application/pdf'
    resp.headers['Content-Disposition'] = 'attachment; filename="personalised-learning-portfolio-qr.pdf"'
    return resp


@app.route('/portfolio/regenerate', methods=['POST'])
@login_required
def portfolio_regenerate():
    regenerate_portfolio_share(session['student_id'])
    flash('Generated a new secure QR portfolio link. Previous QR tokens are now invalid.', 'success')
    return redirect(url_for('portfolio'))


@app.route('/portfolio/revoke', methods=['POST'])
@login_required
def portfolio_revoke():
    sid = session['student_id']
    ensure_portfolio_share(sid)
    db.execute(
        'UPDATE portfolio_shares SET is_active=0, revoked_at=NOW() WHERE student_id=%s',
        (sid,)
    )
    flash('Public QR portfolio access has been revoked. Scanning your old QR now shows unavailable.', 'warning')
    return redirect(url_for('portfolio'))


@app.route('/portfolio/<token>')
def public_portfolio(token):
    if not check_rate_limit(f'pub_port:{request.remote_addr}', max_requests=45, window_seconds=60):
        return render_template(
            'public_unavailable.html',
            title='Too Many Requests',
            message='Rate limit exceeded. Please wait a minute before viewing this shared portfolio again.'
        ), 429

    share_row = _resolve_active_portfolio_share(token)
    if not share_row:
        return render_template(
            'public_unavailable.html',
            title='Portfolio Link Unavailable or Revoked',
            message='This digital student portfolio link is invalid, expired, or has been revoked by the student.'
        ), 410

    db.execute(
        'UPDATE portfolio_shares SET view_count = view_count + 1 WHERE id=%s',
        (share_row['id'],)
    )
    payload = _build_public_portfolio_payload(share_row, token)
    return render_template('public_portfolio.html', **payload)


@app.route('/media/portfolio-avatar/<token>')
def public_portfolio_avatar(token):
    if not check_rate_limit(f'pub_port_av:{request.remote_addr}', max_requests=60, window_seconds=60):
        abort(429)
    share_row = _resolve_active_portfolio_share(token)
    if not share_row or not share_row.get('show_public_profile'):
        abort(404)
    profile_row = get_or_create_profile(share_row['student_id'])
    if profile_row.get('avatar_mode') != 'PHOTO' or not profile_row.get('photo_filename'):
        abort(404)
    file_path = AVATAR_UPLOAD_DIR / os.path.basename(profile_row['photo_filename'])
    if not file_path.exists() or not file_path.is_file():
        abort(404)
    return send_file(io.BytesIO(file_path.read_bytes()), mimetype='image/webp', max_age=1800)


# ---------------------------------------------------------
# AI PROGRESS ADVISOR & INTELLIGENT TASK ASSIGNMENT
# ---------------------------------------------------------
@app.route('/ai-advisor')
@login_required
def ai_advisor():
    sid = session['student_id']
    analysis = analyze_student_progress(sid)
    return render_template('ai_advisor.html', analysis=analysis)


@app.route('/ai-tasks')
@login_required
def ai_tasks():
    sid = session['student_id']
    sync_advisor_tasks_progress(sid)
    status_filter = (request.args.get('filter') or 'ALL').upper()
    today = date.today()

    tasks = db.fetch_all(
        """SELECT t.*, s.name AS subject_name, top.name AS topic_name,
                  l.title AS lecture_title, a.title AS assignment_title
           FROM ai_advisor_tasks t
           LEFT JOIN subjects s ON s.id = t.subject_id
           LEFT JOIN topics top ON top.id = t.topic_id
           LEFT JOIN lectures l ON l.id = t.linked_lecture_id
           LEFT JOIN assignments a ON a.id = t.linked_assignment_id
           WHERE t.student_id = %s
           ORDER BY FIELD(t.status, 'IN_PROGRESS', 'ACCEPTED', 'SUGGESTED', 'POSTPONED', 'COMPLETED'),
                    FIELD(t.priority, 'HIGH', 'MEDIUM', 'LOW'),
                    t.due_date ASC""",
        (sid,)
    )

    # Annotate overdue cleanly
    for item in tasks:
        item['is_overdue'] = bool(
            item.get('due_date') and item['due_date'] < today and item['status'] != 'COMPLETED'
        )

    counts = {
        'ALL': len(tasks),
        'PENDING': sum(1 for x in tasks if x['status'] in ('SUGGESTED', 'ACCEPTED', 'IN_PROGRESS')),
        'COMPLETED': sum(1 for x in tasks if x['status'] == 'COMPLETED'),
        'OVERDUE': sum(1 for x in tasks if x['is_overdue']),
        'POSTPONED': sum(1 for x in tasks if x['status'] == 'POSTPONED'),
    }

    if status_filter == 'PENDING':
        filtered = [x for x in tasks if x['status'] in ('SUGGESTED', 'ACCEPTED', 'IN_PROGRESS')]
    elif status_filter == 'COMPLETED':
        filtered = [x for x in tasks if x['status'] == 'COMPLETED']
    elif status_filter == 'OVERDUE':
        filtered = [x for x in tasks if x['is_overdue']]
    elif status_filter == 'POSTPONED':
        filtered = [x for x in tasks if x['status'] == 'POSTPONED']
    else:
        filtered = tasks

    return render_template('ai_tasks.html', tasks=filtered, counts=counts, current_filter=status_filter)


@app.route('/ai-tasks/generate', methods=['POST'])
@login_required
def ai_tasks_generate():
    created = generate_advisor_tasks_for_student(session['student_id'])
    if created > 0:
        flash(f'AI Progress Advisor generated {created} personalized task(s) from your current records.', 'success')
    else:
        flash('All current AI recommendations are already tracked in your active task queue (no duplicates added).', 'info')
    return redirect(url_for('ai_tasks'))


@app.route('/ai-tasks/<int:task_id>/status', methods=['POST'])
@login_required
def ai_task_status(task_id):
    sid = session['student_id']
    new_status = (request.form.get('status') or '').strip().upper()
    allowed = {'ACCEPTED', 'IN_PROGRESS', 'COMPLETED', 'POSTPONED', 'SUGGESTED'}
    if new_status not in allowed:
        flash('Invalid task status action.', 'danger')
        return redirect(url_for('ai_tasks'))

    task = db.fetch_one('SELECT * FROM ai_advisor_tasks WHERE id=%s AND student_id=%s', (task_id, sid))
    if not task:
        abort(404)

    if new_status == 'POSTPONED':
        new_due = max(date.today() + timedelta(days=3), (task.get('due_date') or date.today()) + timedelta(days=3))
        db.execute(
            "UPDATE ai_advisor_tasks SET status='POSTPONED', due_date=%s WHERE id=%s AND student_id=%s",
            (new_due, task_id, sid)
        )
        flash('Task postponed by 3 days.', 'info')
    else:
        db.execute(
            "UPDATE ai_advisor_tasks SET status=%s WHERE id=%s AND student_id=%s",
            (new_status, task_id, sid)
        )
        # Keep linked study_tasks row synced if the student added it to their schedule
        if new_status == 'COMPLETED' and task.get('linked_study_task_id'):
            db.execute(
                "UPDATE study_tasks SET status='COMPLETED', completed_at=NOW() WHERE id=%s AND student_id=%s",
                (task['linked_study_task_id'], sid)
            )
        flash(f'Task status updated to {new_status.replace("_", " ").title()}.', 'success')
    return redirect(url_for('ai_tasks'))


@app.route('/ai-tasks/<int:task_id>/confirm-plan', methods=['POST'])
@login_required
def ai_task_confirm_plan(task_id):
    ok, msg = confirm_add_advisor_task_to_plan(session['student_id'], task_id)
    flash(msg, 'success' if ok else 'info')
    return redirect(url_for('ai_tasks'))


# ---------------------------------------------------------
# PROFESSIONAL PDF LEARNING REPORTS & QR REPORT SHARING
# ---------------------------------------------------------
@app.route('/reports')
@login_required
def reports():
    sid = session['student_id']
    rows = db.fetch_all(
        """SELECT lr.*, rs.is_active AS share_active, rs.revoked_at AS share_revoked_at,
                  rs.expires_at AS share_expires_at, rs.token_encrypted, rs.view_count AS share_views
           FROM learning_reports lr
           LEFT JOIN report_shares rs ON rs.report_id = lr.id
           WHERE lr.student_id = %s
           ORDER BY lr.created_at DESC""",
        (sid,)
    )
    report_items = []
    for r in rows:
        share_url = None
        is_shared = bool(r.get('share_active') and r.get('share_revoked_at') is None)
        if is_shared and r.get('share_expires_at') and r['share_expires_at'] < datetime.now():
            is_shared = False
        if is_shared and r.get('token_encrypted'):
            raw_tok = decrypt_token(r['token_encrypted'])
            if raw_tok:
                share_url = url_for('public_shared_report', token=raw_tok, _external=True)
        try:
            snap = json.loads(r.get('snapshot_json') or '{}')
        except Exception:
            snap = {}
        report_items.append({
            **r,
            'is_shared': is_shared,
            'share_url': share_url,
            'snapshot': snap,
        })
    return render_template('reports.html', reports=report_items, today_iso=date.today().strftime('%Y-%m-%d'))


@app.route('/reports/generate', methods=['POST'])
@login_required
def reports_generate():
    sid = session['student_id']
    period_type = (request.form.get('period_type') or 'WEEKLY').strip().upper()
    if period_type not in {'WEEKLY', 'MONTHLY', 'CUSTOM'}:
        period_type = 'WEEKLY'

    today = date.today()
    if period_type == 'WEEKLY':
        period_end = today
        period_start = today - timedelta(days=6)
        default_title = f"Weekly Learning Progress Report ({period_start.strftime('%d %b')} - {period_end.strftime('%d %b %Y')})"
    elif period_type == 'MONTHLY':
        period_end = today
        period_start = today - timedelta(days=29)
        default_title = f"Monthly Learning Progress Report ({period_start.strftime('%d %b')} - {period_end.strftime('%d %b %Y')})"
    else:
        start_raw = (request.form.get('period_start') or '').strip()
        end_raw = (request.form.get('period_end') or '').strip()
        try:
            period_start = datetime.strptime(start_raw, '%Y-%m-%d').date()
            period_end = datetime.strptime(end_raw, '%Y-%m-%d').date()
            if period_start > period_end:
                flash('Start date must be before or equal to end date.', 'danger')
                return redirect(url_for('reports'))
        except ValueError:
            flash('Please provide valid start and end dates for a custom report.', 'danger')
            return redirect(url_for('reports'))
        default_title = f"Custom Learning Progress Report ({period_start.strftime('%d %b')} - {period_end.strftime('%d %b %Y')})"

    custom_title = (request.form.get('title') or '').strip()[:255]
    title = custom_title or default_title

    snapshot = build_report_snapshot(sid, period_type, period_start, period_end)
    pdf_filename = generate_learning_report_pdf(snapshot, title)

    new_id = db.execute(
        """INSERT INTO learning_reports (student_id, period_type, title, period_start, period_end, pdf_filename, snapshot_json)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (sid, period_type, title, period_start, period_end, pdf_filename, json.dumps(snapshot, default=str))
    )
    flash('Professional PDF Learning Report generated and stored privately!', 'success')
    return redirect(url_for('report_preview', report_id=new_id))


@app.route('/reports/<int:report_id>/preview')
@login_required
def report_preview(report_id):
    sid = session['student_id']
    row = db.fetch_one('SELECT * FROM learning_reports WHERE id=%s AND student_id=%s', (report_id, sid))
    if not row:
        abort(404)
    snap = json.loads(row['snapshot_json'])
    share = db.fetch_one('SELECT * FROM report_shares WHERE report_id=%s AND student_id=%s', (report_id, sid))
    share_url = None
    is_shared = bool(share and share.get('is_active') and share.get('revoked_at') is None)
    if is_shared and share.get('expires_at') and share['expires_at'] < datetime.now():
        is_shared = False
    if is_shared and share.get('token_encrypted'):
        tok = decrypt_token(share['token_encrypted'])
        if tok:
            share_url = url_for('public_shared_report', token=tok, _external=True)
    return render_template(
        'report_preview.html',
        report=row,
        snap=snap,
        share=share,
        is_shared=is_shared,
        share_url=share_url
    )


@app.route('/reports/<int:report_id>/download')
@login_required
def report_download(report_id):
    sid = session['student_id']
    row = db.fetch_one('SELECT * FROM learning_reports WHERE id=%s AND student_id=%s', (report_id, sid))
    if not row:
        abort(404)
    pdf_path = REPORT_STORAGE_DIR / os.path.basename(row['pdf_filename'])
    if not pdf_path.exists() or not pdf_path.is_file():
        abort(404)
    safe_dl_name = f"personalised-learning-report-{report_id}.pdf"
    return send_file(
        io.BytesIO(pdf_path.read_bytes()),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=safe_dl_name
    )


@app.route('/reports/<int:report_id>/share', methods=['POST'])
@login_required
def report_share(report_id):
    sid = session['student_id']
    row = db.fetch_one('SELECT * FROM learning_reports WHERE id=%s AND student_id=%s', (report_id, sid))
    if not row:
        abort(404)

    exp_raw = (request.form.get('expires_at') or '').strip()
    expires_at = None
    if exp_raw:
        try:
            expires_at = datetime.strptime(exp_raw, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
        except ValueError:
            flash('Invalid expiry date format.', 'danger')
            return redirect(url_for('report_preview', report_id=report_id))

    raw_tok = generate_share_token()
    existing = db.fetch_one('SELECT id FROM report_shares WHERE report_id=%s AND student_id=%s', (report_id, sid))
    if existing:
        db.execute(
            """UPDATE report_shares
               SET token_hash=%s, token_encrypted=%s, is_active=1, revoked_at=NULL, expires_at=%s
               WHERE report_id=%s AND student_id=%s""",
            (hash_token(raw_tok), encrypt_token(raw_tok), expires_at, report_id, sid)
        )
    else:
        db.execute(
            """INSERT INTO report_shares (report_id, student_id, token_hash, token_encrypted, is_active, expires_at)
               VALUES (%s, %s, %s, %s, 1, %s)""",
            (report_id, sid, hash_token(raw_tok), encrypt_token(raw_tok), expires_at)
        )
    flash('Secure report sharing link & QR code generated.', 'success')
    return redirect(url_for('report_preview', report_id=report_id))


@app.route('/reports/<int:report_id>/revoke', methods=['POST'])
@login_required
def report_revoke(report_id):
    sid = session['student_id']
    db.execute(
        'UPDATE report_shares SET is_active=0, revoked_at=NOW() WHERE report_id=%s AND student_id=%s',
        (report_id, sid)
    )
    flash('Public QR sharing for this report has been revoked. The report is private again.', 'warning')
    return redirect(url_for('report_preview', report_id=report_id))


@app.route('/reports/<int:report_id>/qr/png')
@login_required
def report_qr_png(report_id):
    sid = session['student_id']
    share = db.fetch_one(
        'SELECT * FROM report_shares WHERE report_id=%s AND student_id=%s AND is_active=1 AND revoked_at IS NULL',
        (report_id, sid)
    )
    if not share:
        abort(404)
    raw_tok = decrypt_token(share.get('token_encrypted'))
    if not raw_tok:
        abort(404)
    share_url = url_for('public_shared_report', token=raw_tok, _external=True)
    png_bytes = generate_qr_png_bytes(share_url)
    resp = make_response(png_bytes)
    resp.headers['Content-Type'] = 'image/png'
    if request.args.get('download') == '1':
        resp.headers['Content-Disposition'] = f'attachment; filename="learning-report-{report_id}-qr.png"'
    else:
        resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/shared-report/<token>')
def public_shared_report(token):
    if not check_rate_limit(f'pub_rep:{request.remote_addr}', max_requests=45, window_seconds=60):
        return render_template(
            'public_unavailable.html',
            title='Too Many Requests',
            message='Rate limit exceeded. Please wait before viewing this shared report again.'
        ), 429

    if not token or len(token) > 120:
        return render_template(
            'public_unavailable.html',
            title='Report Link Unavailable',
            message='This learning report sharing link is invalid.'
        ), 410

    share = db.fetch_one(
        """SELECT rs.*, lr.title, lr.period_type, lr.period_start, lr.period_end, lr.snapshot_json, lr.created_at
           FROM report_shares rs
           JOIN learning_reports lr ON lr.id = rs.report_id
           WHERE rs.token_hash = %s""",
        (hash_token(token),)
    )
    if not share or not share.get('is_active') or share.get('revoked_at') is not None:
        return render_template(
            'public_unavailable.html',
            title='Report Link Unavailable or Revoked',
            message='This learning report link has been revoked or is private.'
        ), 410
    if share.get('expires_at') and share['expires_at'] < datetime.now():
        return render_template(
            'public_unavailable.html',
            title='Report Link Expired',
            message='This temporary learning report share link has expired.'
        ), 410

    db.execute('UPDATE report_shares SET view_count = view_count + 1 WHERE id=%s', (share['id'],))
    snap = json.loads(share['snapshot_json'])
    return render_template('public_report.html', report=share, snap=snap, share=share)


@app.route('/profile/update', methods=['POST'])
@login_required
def profile_update():
    goal = request.form.get('learning_goal', '').strip()
    target_date_val = request.form.get('target_date', '')
    hours = request.form.get('hours_per_week', 10)
    duration = request.form.get('session_duration', 45)
    learning_style = request.form.get('learning_style', 'Balanced')
    days = request.form.getlist('preferred_days')
    
    if goal and target_date_val:
        try:
            target_date = datetime.strptime(target_date_val, '%Y-%m-%d').date()
            preferred_days_str = ",".join(days) if days else "Monday,Wednesday,Friday"
            db.execute(
                """UPDATE student_preferences 
                   SET learning_goal=%s, target_date=%s, hours_per_week=%s, session_duration=%s, learning_style=%s, preferred_days=%s
                   WHERE student_id=%s""",
                (goal, target_date, int(hours), int(duration), learning_style, preferred_days_str, session['student_id'])
            )
            regenerate_adaptive_plan(session['student_id'])
            flash('Profile updated successfully!', 'success')
        except ValueError:
            flash('Invalid date format.', 'danger')
    return redirect(url_for('profile'))

@app.route('/change-semester', methods=['GET', 'POST'])
@login_required
def change_semester():
    """
    Section 46: Changing semester updates semester and prompts subject customization
    while strictly PRESERVING previous historical performance.
    """
    if request.method == 'POST':
        semester_val = request.form.get('semester')
        if not semester_val or not semester_val.isdigit() or int(semester_val) not in range(1, 9):
            flash('Please choose a valid semester (1–8).', 'danger')
            return redirect(url_for('change_semester'))
            
        sem_num = int(semester_val)
        db.execute('UPDATE students SET current_semester=%s WHERE id=%s', (sem_num, session['student_id']))
        # Archive previous active subjects (preserve history)
        db.execute('UPDATE student_subjects SET is_active=0 WHERE student_id=%s', (session['student_id'],))
        flash(f'Switched to Semester {sem_num}. Please select your subjects for this semester.', 'success')
        return redirect(url_for('select_subjects'))
        
    student = current_student()
    semesters = db.fetch_all('SELECT * FROM semesters ORDER BY semester_number')
    return render_template('change_semester.html', semesters=semesters, current_sem=student.get('current_semester'))

# ---------------------------------------------------------
# SUBJECTS & MODULES
# ---------------------------------------------------------
@app.route('/subjects')
@login_required
def subjects():
    student = current_student()
    sid = session['student_id']
    items = db.fetch_all(
        """SELECT s.*, ss.priority,
                  COUNT(DISTINCT m.id) AS total_modules,
                  ROUND(COALESCE(AVG(lp.progress_percentage), 0.0), 1) AS progress
           FROM student_subjects ss
           JOIN subjects s ON s.id = ss.subject_id
           LEFT JOIN modules m ON m.subject_id = s.id
           LEFT JOIN lectures l ON l.module_id = m.id
           LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = ss.student_id
           WHERE ss.student_id=%s AND ss.is_active=1
           GROUP BY s.id, ss.priority
           ORDER BY ss.priority='HIGH' DESC, s.name ASC""",
        (sid,)
    )
    return render_template('subjects.html', subjects=items, current_sem=student.get('current_semester'))

@app.route('/subjects/<int:subject_id>')
@login_required
def subject_detail(subject_id):
    sid = session['student_id']
    subject = db.fetch_one('SELECT * FROM subjects WHERE id=%s', (subject_id,))
    if not subject:
        abort(404)
        
    modules = db.fetch_all(
        'SELECT * FROM modules WHERE subject_id=%s ORDER BY sequence_no ASC',
        (subject_id,)
    )
    
    for m in modules:
        # Fetch bifurcated topic lectures with student watch progress
        m['topics'] = db.fetch_all("""
            SELECT t.id AS topic_id, t.name AS topic_name, t.difficulty,
                   l.id AS lecture_id, l.title AS lecture_title, l.youtube_video_id, l.duration_seconds,
                   COALESCE(lp.status, 'NOT_STARTED') AS watch_status,
                   COALESCE(lp.progress_percentage, 0.0) AS watch_progress
            FROM topics t
            LEFT JOIN lectures l ON l.topic_id = t.id
            LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = %s
            WHERE t.module_id = %s
            ORDER BY t.id ASC
        """, (sid, m['id']))
        
        # Check module assignment
        asg = db.fetch_one('SELECT * FROM assignments WHERE module_id=%s', (m['id'],))
        m['assignment'] = asg
        m['assignment_id'] = asg['id'] if asg else None
        
        # Check if assignment is unlocked (any lecture completed in module)
        has_completed_lec = any(top['watch_status'] == 'COMPLETED' for top in m['topics'])
        if not has_completed_lec:
            master_comp = db.fetch_one("""
                SELECT 1 FROM lecture_progress lp
                JOIN lectures l ON l.id = lp.lecture_id
                WHERE lp.student_id=%s AND l.module_id=%s AND lp.status='COMPLETED'
                LIMIT 1
            """, (sid, m['id']))
            has_completed_lec = bool(master_comp)
        m['assignment_unlocked'] = has_completed_lec
        
        if m['topics']:
            comp_count = sum(1 for top in m['topics'] if top['watch_status'] == 'COMPLETED')
            avg_pct = sum(float(top['watch_progress']) for top in m['topics']) / len(m['topics'])
            m['completed_topics'] = comp_count
            m['total_topics'] = len(m['topics'])
            m['watch_progress'] = round(avg_pct, 1)
            m['lecture_status'] = 'COMPLETED' if comp_count == len(m['topics']) else ('IN_PROGRESS' if comp_count > 0 or avg_pct > 0 else 'NOT_STARTED')
            # Use first topic lecture ID as quick entry if module clicked
            m['first_lecture_id'] = m['topics'][0]['lecture_id'] if m['topics'] else None
        else:
            m['completed_topics'] = 0
            m['total_topics'] = 0
            m['watch_progress'] = 0.0
            m['lecture_status'] = 'NOT_STARTED'
            m['first_lecture_id'] = None

    is_enrolled = owns_subject(subject_id, sid, db)
    return render_template('subject_detail.html', subject=subject, modules=modules, is_enrolled=is_enrolled)

@app.route('/subjects/add', methods=['POST'])
@login_required
def add_subject():
    sub_id = request.form.get('subject_id')
    priority = request.form.get('priority', 'MEDIUM')
    if sub_id and sub_id.isdigit():
        db.execute(
            """INSERT INTO student_subjects (student_id, subject_id, priority, is_active)
               VALUES (%s, %s, %s, 1)
               ON DUPLICATE KEY UPDATE is_active=1, priority=VALUES(priority)""",
            (session['student_id'], int(sub_id), priority)
        )
        initialize_student_topics(session['student_id'])
        regenerate_adaptive_plan(session['student_id'])
        flash('Subject added to your active curriculum.', 'success')
    return redirect(url_for('subjects'))

@app.route('/subjects/remove/<int:subject_id>', methods=['POST'])
@login_required
def remove_subject(subject_id):
    db.execute(
        'UPDATE student_subjects SET is_active=0 WHERE student_id=%s AND subject_id=%s',
        (session['student_id'], subject_id)
    )
    regenerate_adaptive_plan(session['student_id'])
    flash('Subject removed from active list.', 'info')
    return redirect(url_for('subjects'))

@app.route('/modules/<int:module_id>')
@login_required
def module(module_id):
    sid = session['student_id']
    mod = db.fetch_one("""
        SELECT m.*, s.name AS subject_name, s.id AS subject_id
        FROM modules m
        JOIN subjects s ON s.id = m.subject_id
        WHERE m.id = %s
    """, (module_id,))
    if not mod:
        abort(404)
        
    topic_lectures = db.fetch_all("""
        SELECT t.id AS topic_id, t.name AS topic_name, t.difficulty,
               l.id AS lecture_id, l.title AS lecture_title, l.youtube_video_id, l.duration_seconds,
               COALESCE(lp.status, 'NOT_STARTED') AS watch_status,
               COALESCE(lp.progress_percentage, 0.0) AS watch_progress
        FROM topics t
        LEFT JOIN lectures l ON l.topic_id = t.id
        LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = %s
        WHERE t.module_id = %s
        ORDER BY t.id ASC
    """, (sid, module_id))
    
    asg = db.fetch_one('SELECT * FROM assignments WHERE module_id=%s', (module_id,))
    has_completed_lec = any(tl['watch_status'] == 'COMPLETED' for tl in topic_lectures)
    if not has_completed_lec:
        master_comp = db.fetch_one("""
            SELECT 1 FROM lecture_progress lp
            JOIN lectures l ON l.id = lp.lecture_id
            WHERE lp.student_id=%s AND l.module_id=%s AND lp.status='COMPLETED'
            LIMIT 1
        """, (sid, module_id))
        has_completed_lec = bool(master_comp)
        
    total_topics = len(topic_lectures)
    comp_topics = sum(1 for tl in topic_lectures if tl['watch_status'] == 'COMPLETED')
    overall_progress = round(sum(float(tl['watch_progress']) for tl in topic_lectures) / total_topics, 1) if total_topics else 0.0
    
    return render_template(
        'module.html',
        module=mod,
        topic_lectures=topic_lectures,
        assignment=asg,
        assignment_unlocked=has_completed_lec,
        total_topics=total_topics,
        comp_topics=comp_topics,
        overall_progress=overall_progress
    )

# ---------------------------------------------------------
# LECTURES & WATCH PROGRESS TRACKING
# ---------------------------------------------------------
@app.route('/lecture/<int:lecture_id>')
@login_required
def lecture(lecture_id):
    sid = session['student_id']
    row = db.fetch_one("""
        SELECT l.*, m.id AS module_id, m.name AS module_name, m.sequence_no AS module_seq,
               s.id AS subject_id, s.name AS subject_name,
               t.id AS topic_id, COALESCE(t.name, l.title) AS topic_name,
               COALESCE(lp.status, 'NOT_STARTED') AS watch_status,
               COALESCE(lp.progress_percentage, 0.0) AS watch_progress,
               COALESCE(lp.watched_seconds, 0.0) AS watched_seconds
        FROM lectures l
        JOIN modules m ON m.id = l.module_id
        JOIN subjects s ON s.id = m.subject_id
        LEFT JOIN topics t ON t.id = l.topic_id
        LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = %s
        WHERE l.id = %s
    """, (sid, lecture_id))
    if not row:
        abort(404)
        
    transcript = db.fetch_one('SELECT * FROM transcripts WHERE lecture_id=%s', (lecture_id,))
    notes = db.fetch_one('SELECT * FROM lecture_notes WHERE lecture_id=%s', (lecture_id,))
    assignment = db.fetch_one('SELECT * FROM assignments WHERE module_id=%s', (row['module_id'],))
    
    sibling_lectures = db.fetch_all("""
        SELECT l.id, l.title, t.name AS topic_name,
               COALESCE(lp.status, 'NOT_STARTED') AS watch_status
        FROM lectures l
        JOIN topics t ON t.id = l.topic_id
        LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = %s
        WHERE l.module_id = %s
        ORDER BY t.id ASC
    """, (sid, row['module_id']))
    
    prev_lec = None
    next_lec = None
    for idx, sl in enumerate(sibling_lectures):
        if sl['id'] == lecture_id:
            if idx > 0:
                prev_lec = sibling_lectures[idx - 1]
            if idx < len(sibling_lectures) - 1:
                next_lec = sibling_lectures[idx + 1]
            break
            
    # Check if assignment unlocked (completed this lecture or any in module)
    assignment_unlocked = (row['watch_status'] == 'COMPLETED')
    if not assignment_unlocked:
        comp_check = db.fetch_one("""
            SELECT 1 FROM lecture_progress lp
            JOIN lectures l ON l.id = lp.lecture_id
            WHERE lp.student_id=%s AND l.module_id=%s AND lp.status='COMPLETED'
            LIMIT 1
        """, (sid, row['module_id']))
        assignment_unlocked = bool(comp_check)
    
    return render_template(
        'lecture.html',
        lecture=row,
        transcript=transcript,
        notes=notes,
        assignment=assignment,
        assignment_unlocked=assignment_unlocked,
        prev_lecture=prev_lec,
        next_lecture=next_lec,
        sibling_lectures=sibling_lectures
    )

@app.route('/lecture/<int:lecture_id>/progress', methods=['POST'])
@login_required
def lecture_progress(lecture_id):
    """
    Live watch tracking endpoint invoked by YouTube IFrame API.
    Section 19: Tracks started_at, last_watched_at, watched_seconds, progress_percentage, completion_status.
    """
    sid = session['student_id']
    data = request.get_json(silent=True) or {}
    watched = max(0.0, float(data.get('watched_seconds', 0.0)))
    duration = float(data.get('duration_seconds', 600.0))
    
    pct = min(100.0, round((watched / duration) * 100.0, 1)) if duration > 0 else 0.0
    status = 'COMPLETED' if pct >= 90.0 else ('IN_PROGRESS' if watched > 0 else 'NOT_STARTED')
    
    db.execute(
        """INSERT INTO lecture_progress (student_id, lecture_id, started_at, last_watched_at, watched_seconds, progress_percentage, status)
           VALUES (%s, %s, NOW(), NOW(), %s, %s, %s)
           ON DUPLICATE KEY UPDATE 
             last_watched_at = NOW(),
             watched_seconds = GREATEST(watched_seconds, VALUES(watched_seconds)),
             progress_percentage = GREATEST(progress_percentage, VALUES(progress_percentage)),
             status = IF(status='COMPLETED', 'COMPLETED', VALUES(status))""",
        (sid, lecture_id, watched, pct, status)
    )
    
    # Update topic performance lecture completion
    lecture_row = db.fetch_one('SELECT module_id, topic_id FROM lectures WHERE id=%s', (lecture_id,))
    if lecture_row and lecture_row['topic_id']:
        db.execute(
            """UPDATE student_topic_performance 
               SET lecture_completion=GREATEST(lecture_completion, %s)
               WHERE student_id=%s AND topic_id=%s""",
            (pct, sid, lecture_row['topic_id'])
        )
    elif lecture_row:
        topic_row = db.fetch_one('SELECT id FROM topics WHERE module_id=%s', (lecture_row['module_id'],))
        if topic_row:
            db.execute(
                """UPDATE student_topic_performance 
                   SET lecture_completion=GREATEST(lecture_completion, %s)
                   WHERE student_id=%s AND topic_id=%s""",
                (pct, sid, topic_row['id'])
            )
            
    return jsonify({'success': True, 'progress': pct, 'status': status})

@app.route('/lecture/<int:lecture_id>/complete', methods=['POST'])
@login_required
def complete_lecture(lecture_id):
    """
    Section 19 & 20: Completion is enforced on server:
    Cannot complete unless recorded watch percentage >= 90%.
    """
    sid = session['student_id']
    prog = db.fetch_one(
        'SELECT progress_percentage FROM lecture_progress WHERE student_id=%s AND lecture_id=%s',
        (sid, lecture_id)
    )
    if not prog or prog['progress_percentage'] < 90.0:
        return jsonify({
            'success': False,
            'error': 'You must watch at least 90% of the lecture video before marking it as complete.'
        }), 403
        
    db.execute(
        """UPDATE lecture_progress 
           SET status='COMPLETED', progress_percentage=100.0, completed_at=NOW() 
           WHERE student_id=%s AND lecture_id=%s""",
        (sid, lecture_id)
    )
    
    # Update topic performance
    lecture_row = db.fetch_one('SELECT module_id, topic_id FROM lectures WHERE id=%s', (lecture_id,))
    if lecture_row and lecture_row['topic_id']:
        db.execute(
            """UPDATE student_topic_performance 
               SET lecture_completion=100.0 
               WHERE student_id=%s AND topic_id=%s""",
            (sid, lecture_row['topic_id'])
        )
    elif lecture_row:
        topic_row = db.fetch_one('SELECT id FROM topics WHERE module_id=%s', (lecture_row['module_id'],))
        if topic_row:
            db.execute(
                """UPDATE student_topic_performance 
                   SET lecture_completion=100.0 
                   WHERE student_id=%s AND topic_id=%s""",
                (sid, topic_row['id'])
            )
            
    return jsonify({'success': True, 'status': 'COMPLETED'})

@app.route('/lecture/<int:lecture_id>/transcript')
@login_required
def lecture_transcript(lecture_id):
    transcript = db.fetch_one('SELECT * FROM transcripts WHERE lecture_id=%s', (lecture_id,))
    return jsonify(transcript or {'transcript_text': 'No transcript available.'})

@app.route('/lecture/<int:lecture_id>/notes')
@login_required
def lecture_notes_json(lecture_id):
    notes = db.fetch_one('SELECT * FROM lecture_notes WHERE lecture_id=%s', (lecture_id,))
    return jsonify(notes or {})

# ---------------------------------------------------------
# ASSIGNMENTS (STRICT BACKEND LOCKING + ADAPTIVE EVALUATION)
# ---------------------------------------------------------
def get_verified_assignment(assignment_id, student_id):
    """
    Critical business rule (Section 20):
    Assignment is LOCKED if lecture is NOT_STARTED or IN_PROGRESS.
    Unlocked ONLY if at least one lecture in the module is COMPLETED.
    """
    assignment = db.fetch_one(
        """SELECT a.*, m.name AS module_name, m.subject_id, s.name AS subject_name,
                  (SELECT t.id FROM topics t WHERE t.module_id=m.id ORDER BY t.id ASC LIMIT 1) AS topic_id,
                  (SELECT t.name FROM topics t WHERE t.module_id=m.id ORDER BY t.id ASC LIMIT 1) AS topic_name
           FROM assignments a
           JOIN modules m ON m.id = a.module_id
           JOIN subjects s ON s.id = m.subject_id
           WHERE a.id = %s""",
        (assignment_id,)
    )
    if not assignment:
        abort(404, 'Assignment not found.')
        
    # Backend lock check: checks if student completed ANY lecture for this module
    progress = db.fetch_one(
        """SELECT 1 FROM lecture_progress lp
           JOIN lectures l ON l.id = lp.lecture_id
           WHERE lp.student_id=%s AND l.module_id=%s AND lp.status='COMPLETED'
           LIMIT 1""",
        (student_id, assignment['module_id'])
    )
    if not progress:
        abort(403, 'Assignment is locked! You must complete at least one topic lecture in this module first.')
        
    return assignment

@app.route('/assignment/<int:assignment_id>')
@login_required
def assignment(assignment_id):
    sid = session['student_id']
    assignment_data = get_verified_assignment(assignment_id, sid)
    
    # Adaptive question selection considering student topic performance (Section 23)
    perf = db.fetch_one(
        'SELECT mastery FROM student_topic_performance WHERE student_id=%s AND topic_id=%s',
        (sid, assignment_data['topic_id'])
    )
    mastery_state = perf['mastery'] if perf else 'MODERATE'
    
    questions = db.fetch_all(
        'SELECT id, assignment_id, question_text, option_a, option_b, option_c, option_d, difficulty, concept FROM assignment_questions WHERE assignment_id=%s ORDER BY id ASC',
        (assignment_id,)
    )
    
    return render_template(
        'assignment.html',
        assignment=assignment_data,
        questions=questions,
        mastery=mastery_state
    )

@app.route('/assignment/<int:assignment_id>/submit', methods=['POST'])
@login_required
def submit_assignment(assignment_id):
    sid = session['student_id']
    assignment_data = get_verified_assignment(assignment_id, sid)
    
    questions = db.fetch_all(
        'SELECT * FROM assignment_questions WHERE assignment_id=%s',
        (assignment_id,)
    )
    if not questions:
        flash('No questions found in this assignment.', 'danger')
        return redirect(url_for('dashboard'))
        
    correct_count = 0
    submitted_answers = {}
    
    for q in questions:
        selected = request.form.get(f'q_{q["id"]}')
        is_corr = (selected == q['correct_option'])
        if is_corr:
            correct_count += 1
        submitted_answers[q['id']] = {
            'selected': selected,
            'is_correct': is_corr,
            'correct_option': q['correct_option'],
            'explanation': f"Concept: {q['concept']} ({q['difficulty']})"
        }
        
    total_questions = len(questions)
    incorrect_count = total_questions - correct_count
    accuracy = round((correct_count / total_questions) * 100.0, 2) if total_questions > 0 else 0.0
    score = accuracy
    time_spent = max(1, int(request.form.get('time_spent_minutes', 5)))
    
    # 1. Store attempt (NEVER overwrite historical performance - Section 25)
    attempt_id = db.execute(
        """INSERT INTO assignment_attempts 
           (student_id, assignment_id, score, accuracy, correct_answers, incorrect_answers, time_spent_minutes)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (sid, assignment_id, score, accuracy, correct_count, incorrect_count, time_spent)
    )
    
    # 2. Store individual answers
    for q_id, ans in submitted_answers.items():
        db.execute(
            """INSERT INTO assignment_answers (attempt_id, question_id, selected_option, is_correct)
               VALUES (%s, %s, %s, %s)""",
            (attempt_id, q_id, ans['selected'], ans['is_correct'])
        )
        
    # 3. Retrieve historical topic metrics for ML feature engineering
    topic_id = assignment_data['topic_id']
    prev_perf = db.fetch_one(
        'SELECT * FROM student_topic_performance WHERE student_id=%s AND topic_id=%s',
        (sid, topic_id)
    )
    
    past_attempts = int(prev_perf['attempts']) + 1 if prev_perf else 1
    previous_score = float(prev_perf['assignment_score']) if prev_perf and prev_perf['assignment_score'] > 0 else score
    improvement = round(score - previous_score, 2)
    tot_time = float(prev_perf['time_spent'] if prev_perf else 0.0) + time_spent
    study_hours = round(tot_time / 60.0, 2)
    
    # Compile the exact 10 features for ML model (Section 26)
    metrics = {
        'quiz_score': score,
        'accuracy': accuracy,
        'attempts': past_attempts,
        'time_spent': time_spent,
        'previous_score': previous_score,
        'assignment_score': score,
        'study_hours': study_hours,
        'difficulty': 2,
        'lecture_completion': 100.0,
        'improvement': improvement
    }
    
    # Real ML prediction (Section 27)
    predicted_mastery = predict_mastery(metrics)
    priority_score, priority_level = calculate_priority(metrics)
    
    # 4. Upsert student_topic_performance
    db.execute(
        """INSERT INTO student_topic_performance 
           (student_id, topic_id, quiz_score, accuracy, attempts, time_spent, previous_score, assignment_score, study_hours, difficulty, lecture_completion, improvement, mastery, priority_score, priority)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 2, 100.0, %s, %s, %s, %s)
           ON DUPLICATE KEY UPDATE 
             quiz_score = VALUES(quiz_score),
             accuracy = ROUND((accuracy * (attempts) + VALUES(accuracy)) / (attempts + 1), 2),
             attempts = attempts + 1,
             time_spent = time_spent + VALUES(time_spent),
             previous_score = assignment_score,
             assignment_score = VALUES(assignment_score),
             study_hours = study_hours + VALUES(study_hours),
             improvement = VALUES(improvement),
             mastery = VALUES(mastery),
             priority_score = VALUES(priority_score),
             priority = VALUES(priority)""",
        (sid, topic_id, score, accuracy, past_attempts, time_spent, previous_score, score, study_hours, improvement, predicted_mastery, priority_score, priority_level)
    )
    
    # 5. Core Adaptive Loop: Update recommendations & regenerate future study plan (Section 34)
    regenerate_adaptive_plan(sid)
    
    flash(f'Assignment submitted! Your score: {score:.1f}%. Topic Mastery evaluated as: {predicted_mastery}.', 'success')
    return redirect(url_for('assignment_result', attempt_id=attempt_id))

@app.route('/assignment-result/<int:attempt_id>')
@login_required
def assignment_result(attempt_id):
    sid = session['student_id']
    attempt = db.fetch_one(
        """SELECT aa.*, a.title AS assignment_title, m.name AS module_name, s.name AS subject_name,
                  t.name AS topic_name, stp.mastery, stp.priority
           FROM assignment_attempts aa
           JOIN assignments a ON a.id = aa.assignment_id
           JOIN modules m ON m.id = a.module_id
           JOIN subjects s ON s.id = m.subject_id
           JOIN topics t ON t.module_id = m.id
           LEFT JOIN student_topic_performance stp ON stp.student_id = aa.student_id AND stp.topic_id = t.id
           WHERE aa.id=%s AND aa.student_id=%s""",
        (attempt_id, sid)
    )
    if not attempt:
        abort(404)
        
    answers = db.fetch_all(
        """SELECT ans.*, q.question_text, q.option_a, q.option_b, q.option_c, q.option_d, q.correct_option, q.difficulty, q.concept
           FROM assignment_answers ans
           JOIN assignment_questions q ON q.id = ans.question_id
           WHERE ans.attempt_id=%s ORDER BY q.id ASC""",
        (attempt_id,)
    )
    
    return render_template('assignment_result.html', attempt=attempt, answers=answers)

# ---------------------------------------------------------
# PERFORMANCE & EXPLAINABLE AI RECOMMENDATIONS
# ---------------------------------------------------------
@app.route('/performance')
@login_required
def performance():
    sid = session['student_id']
    rows = student_topic_rows(sid)
    
    overall = db.fetch_one(
        """SELECT COUNT(*) AS total_attempts,
                  COALESCE(ROUND(AVG(accuracy), 1), 0.0) AS avg_accuracy,
                  COALESCE(ROUND(AVG(score), 1), 0.0) AS avg_score,
                  COALESCE(ROUND(SUM(time_spent_minutes)/60.0, 1), 0.0) AS total_study_hours
           FROM assignment_attempts WHERE student_id=%s""",
        (sid,)
    )
    
    attempts_history = db.fetch_all(
        """SELECT aa.*, a.title AS assignment_title, m.name AS module_name, s.name AS subject_name
           FROM assignment_attempts aa
           JOIN assignments a ON a.id = aa.assignment_id
           JOIN modules m ON m.id = a.module_id
           JOIN subjects s ON s.id = m.subject_id
           WHERE aa.student_id=%s
           ORDER BY aa.submitted_at DESC LIMIT 15""",
        (sid,)
    )
    
    return render_template(
        'performance.html',
        rows=rows,
        overall=overall,
        attempts=attempts_history
    )

@app.route('/weak-topics')
@login_required
def weak_topics():
    sid = session['student_id']
    rows = [r for r in student_topic_rows(sid) if r.get('mastery') == 'WEAK' or r.get('priority') == 'HIGH']
    return jsonify(rows)

@app.route('/recommendations')
@login_required
def recommendations():
    sid = session['student_id']
    pref = current_preferences()
    rows = student_topic_rows(sid)
    days_left = (pref['target_date'] - date.today()).days if pref and pref.get('target_date') else None
    
    recs = build_recommendations(rows, pref.get('hours_per_week', 10) if pref else 10, days_left)
    return render_template('recommendations.html', recommendations=recs, pref=pref)

# ---------------------------------------------------------
# ADAPTIVE STUDY PLAN & TO-DO LIST
# ---------------------------------------------------------
@app.route('/study-plan')
@login_required
def study_plan():
    sid = session['student_id']
    today = date.today()
    
    tasks = db.fetch_all(
        """SELECT st.*, s.name AS subject_name, t.name AS topic_name
           FROM study_tasks st
           LEFT JOIN subjects s ON s.id = st.subject_id
           LEFT JOIN topics t ON t.id = st.topic_id
           WHERE st.student_id=%s AND st.status IN ('PENDING', 'COMPLETED')
           ORDER BY st.due_date ASC, st.priority='HIGH' DESC""",
        (sid,)
    )
    
    today_tasks = [t for t in tasks if t['due_date'] == today]
    this_week_tasks = [t for t in tasks if today < t['due_date'] <= today + timedelta(days=7)]
    upcoming_tasks = [t for t in tasks if t['due_date'] > today + timedelta(days=7)]
    
    pref = current_preferences()
    return render_template(
        'study_plan.html',
        today_tasks=today_tasks,
        this_week_tasks=this_week_tasks,
        upcoming_tasks=upcoming_tasks,
        pref=pref
    )

@app.route('/study-plan/generate', methods=['POST'])
@login_required
def generate_study_plan():
    regenerate_adaptive_plan(session['student_id'])
    flash('Adaptive study plan regenerated with latest ML mastery and priority evidence.', 'success')
    return redirect(url_for('study_plan'))

@app.route('/todo', methods=['GET', 'POST'])
@login_required
def todo():
    sid = session['student_id']
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        priority = request.form.get('priority', 'MEDIUM')
        duration = request.form.get('duration', 30)
        due_date_val = request.form.get('due_date') or str(date.today())
        
        if title:
            db.execute(
                """INSERT INTO study_tasks (student_id, title, description, priority, duration, due_date, status, source)
                   VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', 'MANUAL')""",
                (sid, title, description, priority, int(duration), due_date_val)
            )
            flash('Task added to your To-Do list.', 'success')
        return redirect(url_for('todo'))
        
    tasks = db.fetch_all(
        'SELECT * FROM study_tasks WHERE student_id=%s AND status IN (\'PENDING\', \'COMPLETED\') ORDER BY due_date ASC, priority=\'HIGH\' DESC',
        (sid,)
    )
    return render_template('todo.html', tasks=tasks, today=date.today())

@app.route('/todo/add', methods=['POST'])
@login_required
def add_todo():
    return todo()

@app.route('/todo/<int:task_id>/complete', methods=['POST'])
@login_required
def complete_todo(task_id):
    db.execute(
        "UPDATE study_tasks SET status='COMPLETED', completed_at=NOW() WHERE id=%s AND student_id=%s",
        (task_id, session['student_id'])
    )
    flash('Task marked as completed! Keep up the momentum.', 'success')
    return redirect(request.referrer or url_for('todo'))

@app.route('/todo/<int:task_id>/delete', methods=['POST'])
@login_required
def delete_todo(task_id):
    db.execute(
        'DELETE FROM study_tasks WHERE id=%s AND student_id=%s',
        (task_id, session['student_id'])
    )
    flash('Task removed.', 'info')
    return redirect(request.referrer or url_for('todo'))

# ---------------------------------------------------------
# WEEKLY REPORT
# ---------------------------------------------------------
@app.route('/weekly-report')
@login_required
def weekly_report():
    sid = session['student_id']
    report = db.fetch_one(
        'SELECT * FROM weekly_reports WHERE student_id=%s ORDER BY week_start DESC LIMIT 1',
        (sid,)
    )
    past_reports = db.fetch_all(
        'SELECT * FROM weekly_reports WHERE student_id=%s ORDER BY week_start DESC LIMIT 5',
        (sid,)
    )
    return render_template('weekly_report.html', report=report, past_reports=past_reports)

@app.route('/weekly-report/generate', methods=['POST'])
@login_required
def generate_weekly_report():
    sid = session['student_id']
    today = date.today()
    start_of_week = today - timedelta(days=today.weekday())
    end_of_week = start_of_week + timedelta(days=6)
    
    # Calculate stats for the week
    week_attempts = db.fetch_one(
        """SELECT COUNT(*) AS assignments_completed,
                  COALESCE(ROUND(AVG(accuracy), 1), 0.0) AS average_accuracy,
                  COALESCE(ROUND(AVG(score), 1), 0.0) AS overall_score,
                  COALESCE(ROUND(SUM(time_spent_minutes)/60.0, 1), 0.0) AS study_hours
           FROM assignment_attempts
           WHERE student_id=%s AND DATE(submitted_at) BETWEEN %s AND %s""",
        (sid, start_of_week, end_of_week)
    )
    
    lectures_completed_row = db.fetch_one(
        """SELECT COUNT(*) AS total
           FROM lecture_progress
           WHERE student_id=%s AND status='COMPLETED' AND DATE(completed_at) BETWEEN %s AND %s""",
        (sid, start_of_week, end_of_week)
    )
    
    stats = {
        'assignments_completed': week_attempts['assignments_completed'] or 0,
        'average_accuracy': week_attempts['average_accuracy'] or 0.0,
        'overall_score': week_attempts['overall_score'] or 0.0,
        'study_hours': week_attempts['study_hours'] or 0.0,
        'lectures_completed': lectures_completed_row['total'] or 0
    }
    
    # Topic mastery categorization
    topic_rows = student_topic_rows(sid)
    strong = [r['topic_name'] for r in topic_rows if r.get('mastery') == 'STRONG']
    weak = [r['topic_name'] for r in topic_rows if r.get('mastery') == 'WEAK']
    
    previous_report = db.fetch_one(
        'SELECT * FROM weekly_reports WHERE student_id=%s AND week_start < %s ORDER BY week_start DESC LIMIT 1',
        (sid, start_of_week)
    )
    
    insights = generate_weekly_insights(stats, strong, weak, previous_report)
    next_focus = weak[0] if weak else ("Consistent revision" if strong else "Lecture study")
    
    db.execute(
        """INSERT INTO weekly_reports 
           (student_id, week_start, week_end, overall_score, study_hours, lectures_completed, assignments_completed, average_accuracy, topics_mastered, weak_topics, insights, next_focus)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON DUPLICATE KEY UPDATE
             overall_score = VALUES(overall_score),
             study_hours = VALUES(study_hours),
             lectures_completed = VALUES(lectures_completed),
             assignments_completed = VALUES(assignments_completed),
             average_accuracy = VALUES(average_accuracy),
             topics_mastered = VALUES(topics_mastered),
             weak_topics = VALUES(weak_topics),
             insights = VALUES(insights),
             next_focus = VALUES(next_focus)""",
        (sid, start_of_week, end_of_week, stats['overall_score'], stats['study_hours'], stats['lectures_completed'], stats['assignments_completed'], stats['average_accuracy'], ", ".join(strong[:5]), ", ".join(weak[:5]), insights, next_focus)
    )
    
    flash('Weekly performance report generated with customized insights!', 'success')
    return redirect(url_for('weekly_report'))


# ---------------------------------------------------------
# NOVA — PERSISTENT FLOATING AI CHATBOT API
# ---------------------------------------------------------
@app.route('/api/nova/init')
def nova_init():
    sid = session.get('student_id')
    page_path = request.args.get('path', '/')
    page_ctx = detect_page_context(page_path)
    meta = service_metadata()

    if sid and db.fetch_one('SELECT id FROM students WHERE id=%s', (sid,)):
        suggestions = list(STUDENT_SUGGESTIONS)
        ctx_prompt = context_suggestion_for_page(page_ctx, True)
        if ctx_prompt and ctx_prompt not in suggestions:
            suggestions.insert(0, ctx_prompt)
        history = load_student_nova_history(sid, limit=40)
        return jsonify({
            'ok': True,
            'mode': 'STUDENT_AUTHENTICATED',
            'page_context': page_ctx,
            'welcome_message': STUDENT_WELCOME,
            'suggestions': suggestions[:5],
            'history': history,
            'meta': meta,
        })

    suggestions = list(PUBLIC_SUGGESTIONS)
    ctx_prompt = context_suggestion_for_page(page_ctx, False)
    if ctx_prompt and ctx_prompt not in suggestions:
        suggestions.insert(0, ctx_prompt)
    return jsonify({
        'ok': True,
        'mode': 'PUBLIC_VISITOR',
        'page_context': page_ctx,
        'welcome_message': PUBLIC_WELCOME,
        'suggestions': suggestions[:5],
        'history': [],
        'meta': meta,
    })


@app.route('/api/nova/chat', methods=['POST'])
def nova_chat():
    sid = session.get('student_id')
    rl_key = f"nova_chat:{request.remote_addr}:{sid or 'anon'}"
    if not check_rate_limit(rl_key, max_requests=25, window_seconds=60):
        return jsonify({
            'ok': False,
            'error': 'You are sending messages too quickly. Please wait a minute before trying again.'
        }), 429

    payload = request.get_json(silent=True) or {}
    raw_message = payload.get('message', '')
    page_path = payload.get('path', '/')

    try:
        res = handle_nova_chat(sid, raw_message, page_path=page_path)
        return jsonify(res)
    except ValueError as err:
        return jsonify({'ok': False, 'error': str(err)}), 400
    except Exception:
        return jsonify({
            'ok': False,
            'error': 'NOVA encountered a temporary internal issue. Please try again.'
        }), 500


@app.route('/api/nova/clear', methods=['POST'])
def nova_clear():
    sid = session.get('student_id')
    if sid:
        clear_student_nova_history(sid)
    return jsonify({'ok': True})


# ---------------------------------------------------------
# ERROR HANDLERS
# ---------------------------------------------------------
@app.errorhandler(400)
def bad_request(e):
    return render_template('errors/error.html', code=400, title='Bad Request', message=str(e)), 400

@app.errorhandler(403)
def forbidden(e):
    return render_template('errors/error.html', code=403, title='Locked / Forbidden', message=str(e)), 403

@app.errorhandler(404)
def not_found(e):
    return render_template('errors/error.html', code=404, title='Page Not Found', message='The requested resource was not found on this server.'), 404

@app.errorhandler(500)
def internal_server_error(e):
    return render_template('errors/error.html', code=500, title='Server Error', message='An unexpected internal error occurred. Please try again.'), 500

# ---------------------------------------------------------
# RUN ENTRY POINT
# ---------------------------------------------------------
if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
