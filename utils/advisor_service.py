"""AI Progress Advisor & Intelligent Personalized Task Engine.
Combines real database records, scikit-learn mastery predictions (ml/predict.py),
and interpretable rule-based explanations (utils/mastery.py). Never invents data.
"""
from datetime import date, timedelta
from utils import database as db
from utils.mastery import calculate_priority, explain_priority, predict_mastery
from utils.recommendations import build_recommendations


def _clamp_target_date(desired_days, deadline_date):
    target = date.today() + timedelta(days=desired_days)
    if deadline_date and isinstance(deadline_date, date) and deadline_date >= date.today():
        if target > deadline_date:
            return deadline_date
    return target


def analyze_student_progress(student_id):
    """
    Analyzes all real stored academic & learning data for one student and returns:
    - 8 structured explanatory summaries
    - Ranked 9-field AI recommendation cards
    - Honest data-availability indicator
    """
    pref = db.fetch_one('SELECT * FROM student_preferences WHERE student_id=%s', (student_id,)) or {}
    goal = pref.get('learning_goal') or 'Strengthen semester core subjects'
    deadline = pref.get('target_date')
    hours_per_week = int(pref.get('hours_per_week') or 10)
    session_duration = int(pref.get('session_duration') or 45)
    days_remaining = (deadline - date.today()).days if isinstance(deadline, date) else None

    topic_rows = db.fetch_all(
        """SELECT stp.*, t.id AS topic_id, t.name AS topic_name, m.id AS module_id, m.name AS module_name,
                  s.id AS subject_id, s.name AS subject_name, ss.priority AS subject_priority
           FROM student_topic_performance stp
           JOIN topics t ON t.id = stp.topic_id
           JOIN modules m ON m.id = t.module_id
           JOIN subjects s ON s.id = m.subject_id
           JOIN student_subjects ss ON ss.subject_id = s.id AND ss.student_id = stp.student_id
           WHERE stp.student_id = %s AND ss.is_active = 1
           ORDER BY stp.priority_score DESC""",
        (student_id,)
    )

    attempts = db.fetch_all(
        """SELECT aa.id, aa.assignment_id, aa.score, aa.accuracy, aa.time_spent_minutes, aa.submitted_at,
                  a.module_id, m.subject_id, s.name AS subject_name
           FROM assignment_attempts aa
           JOIN assignments a ON a.id = aa.assignment_id
           JOIN modules m ON m.id = a.module_id
           JOIN subjects s ON s.id = m.subject_id
           WHERE aa.student_id = %s
           ORDER BY aa.submitted_at ASC""",
        (student_id,)
    )

    lectures = db.fetch_all(
        """SELECT l.id AS lecture_id, l.title AS lecture_title, l.module_id, l.topic_id,
                  m.subject_id, s.name AS subject_name, t.name AS topic_name,
                  ss.priority AS subject_priority,
                  COALESCE(lp.status, 'NOT_STARTED') AS watch_status,
                  COALESCE(lp.progress_percentage, 0) AS progress_pct
           FROM lectures l
           JOIN modules m ON m.id = l.module_id
           JOIN subjects s ON s.id = m.subject_id
           JOIN student_subjects ss ON ss.subject_id = s.id AND ss.student_id = %s AND ss.is_active = 1
           LEFT JOIN topics t ON t.id = l.topic_id
           LEFT JOIN lecture_progress lp ON lp.lecture_id = l.id AND lp.student_id = %s
           ORDER BY ss.priority='HIGH' DESC, m.sequence_no ASC, l.id ASC""",
        (student_id, student_id)
    )

    assignments_by_module = {}
    for a in db.fetch_all('SELECT id, module_id, title FROM assignments'):
        assignments_by_module.setdefault(a['module_id'], a)

    lectures_by_topic = {}
    lectures_by_module = {}
    for l in lectures:
        if l.get('topic_id') and l['topic_id'] not in lectures_by_topic:
            lectures_by_topic[l['topic_id']] = l
        if l['module_id'] not in lectures_by_module:
            lectures_by_module[l['module_id']] = l

    study_task_stats = db.fetch_one(
        """SELECT COUNT(*) AS total_tasks,
                  SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed_tasks
           FROM study_tasks WHERE student_id=%s AND status IN ('PENDING','COMPLETED')""",
        (student_id,)
    ) or {'total_tasks': 0, 'completed_tasks': 0}

    completed_lec_count = sum(1 for l in lectures if l['watch_status'] == 'COMPLETED')
    total_lec_count = len(lectures)
    lec_completion_rate = round((completed_lec_count / total_lec_count) * 100.0, 1) if total_lec_count else 0.0

    total_study_hours = round(sum(float(r.get('study_hours') or 0) for r in topic_rows), 1)
    total_attempts = len(attempts)
    avg_accuracy = round(sum(float(a['accuracy']) for a in attempts) / total_attempts, 1) if total_attempts else None
    avg_score = round(sum(float(a['score']) for a in attempts) / total_attempts, 1) if total_attempts else None

    # 5. Trend calculation (chronological comparison)
    if total_attempts >= 4:
        mid = total_attempts // 2
        early_avg = sum(float(a['accuracy']) for a in attempts[:mid]) / mid
        recent_avg = sum(float(a['accuracy']) for a in attempts[mid:]) / (total_attempts - mid)
        delta = round(recent_avg - early_avg, 1)
        if delta >= 4.0:
            trend_status = 'IMPROVING'
            trend_text = f"Performance is improving (+{delta}% recent vs earlier attempt accuracy)."
        elif delta <= -4.0:
            trend_status = 'DECLINING'
            trend_text = f"Performance declined by {abs(delta)}% across recent attempts compared to earlier ones."
        else:
            trend_status = 'STEADY'
            trend_text = f"Performance is steady ({delta:+.1f}% change across {total_attempts} recorded attempts)."
    elif total_attempts >= 2:
        delta = round(float(attempts[-1]['accuracy']) - float(attempts[0]['accuracy']), 1)
        trend_status = 'IMPROVING' if delta > 2 else ('DECLINING' if delta < -2 else 'STEADY')
        trend_text = f"Latest accuracy shifted {delta:+.1f}% compared to your first attempt ({round(float(attempts[0]['accuracy']),1)}% -> {round(float(attempts[-1]['accuracy']),1)}%)."
    elif total_attempts == 1:
        trend_status = 'BASELINE'
        trend_text = f"One assessment logged ({round(float(attempts[0]['accuracy']),1)}% accuracy). Complete a second assessment to measure progression."
    else:
        trend_status = 'INSUFFICIENT_DATA'
        trend_text = "No assignment attempts logged yet. Complete a lecture and submit an assignment to establish your baseline trend."

    # Refresh ML mastery + compute subject summaries from real topic metrics
    evaluated_topics = []
    subject_buckets = {}
    for row in topic_rows:
        bucket = subject_buckets.setdefault(row['subject_id'], {
            'subject_id': row['subject_id'],
            'subject_name': row['subject_name'],
            'priority': row['subject_priority'],
            'accuracies': [],
            'scores': [],
            'attempts': 0,
            'weak_count': 0,
            'strong_count': 0,
            'incomplete_lectures': 0
        })
        att_cnt = int(row.get('attempts') or 0)
        bucket['attempts'] += att_cnt
        if att_cnt > 0:
            ml_label = predict_mastery(row)
            prio_score, prio_level = calculate_priority(row)
            bucket['accuracies'].append(float(row.get('accuracy') or 0))
            bucket['scores'].append(float(row.get('assignment_score') or row.get('quiz_score') or 0))
            if ml_label == 'WEAK':
                bucket['weak_count'] += 1
            elif ml_label == 'STRONG':
                bucket['strong_count'] += 1
        else:
            ml_label = row.get('mastery') or 'MODERATE'
            prio_score = float(row.get('priority_score') or 50.0)
            prio_level = row.get('priority') or row.get('subject_priority') or 'MEDIUM'

        evaluated_topics.append({
            **row,
            'ml_mastery': ml_label,
            'calc_priority_score': prio_score,
            'calc_priority': prio_level
        })

    for l in lectures:
        if l['watch_status'] != 'COMPLETED' and l['subject_id'] in subject_buckets:
            subject_buckets[l['subject_id']]['incomplete_lectures'] += 1

    # 1. Strong areas & 3. Weak topics
    strong_areas = [t for t in evaluated_topics if int(t.get('attempts') or 0) > 0 and t['ml_mastery'] == 'STRONG']
    weak_topics = [t for t in evaluated_topics if int(t.get('attempts') or 0) > 0 and (t['ml_mastery'] == 'WEAK' or float(t.get('accuracy') or 0) < 60.0)]
    moderate_topics = [t for t in evaluated_topics if int(t.get('attempts') or 0) > 0 and t not in strong_areas and t not in weak_topics]

    # 2. Subjects requiring attention
    subjects_needing_attention = []
    for sb in subject_buckets.values():
        avg_s_acc = round(sum(sb['accuracies']) / len(sb['accuracies']), 1) if sb['accuracies'] else None
        if (avg_s_acc is not None and avg_s_acc < 70.0) or sb['weak_count'] > 0 or sb['incomplete_lectures'] > 0:
            subjects_needing_attention.append({
                'subject_id': sb['subject_id'],
                'subject_name': sb['subject_name'],
                'priority': sb['priority'],
                'avg_accuracy': avg_s_acc,
                'weak_count': sb['weak_count'],
                'incomplete_lectures': sb['incomplete_lectures'],
            })
    subjects_needing_attention.sort(
        key=lambda s: (s['weak_count'] * 25 + (100 - (s['avg_accuracy'] if s['avg_accuracy'] is not None else 55)) + s['incomplete_lectures'] * 5),
        reverse=True
    )

    # Build Structured 9-Field Recommendation Cards
    cards = []
    seen_topic_ids = set()

    # Priority A: Attempted weak or moderate topics sorted by priority_score
    attempted_focus = sorted(
        [t for t in evaluated_topics if int(t.get('attempts') or 0) > 0 and t['ml_mastery'] in ('WEAK', 'MODERATE')],
        key=lambda x: x['calc_priority_score'],
        reverse=True
    )
    for t in attempted_focus[:6]:
        seen_topic_ids.add(t['topic_id'])
        exp = explain_priority(t)
        acc = round(float(t.get('accuracy') or 0), 1)
        prev = round(float(t.get('previous_score') or 0), 1)
        sc = round(float(t.get('assignment_score') or t.get('quiz_score') or 0), 1)
        imp = round(float(t.get('improvement') or 0), 1)
        time_m = round(float(t.get('time_spent') or 0), 1)
        att = int(t.get('attempts') or 1)
        lec_pct = round(float(t.get('lecture_completion') or 0), 1)

        lec_res = lectures_by_topic.get(t['topic_id']) or lectures_by_module.get(t['module_id'])
        asgn_res = assignments_by_module.get(t['module_id'])

        prio = 'HIGH' if (t['ml_mastery'] == 'WEAK' or acc < 60.0) else ('MEDIUM' if t['calc_priority'] != 'LOW' else 'LOW')
        duration = max(30, min(90, session_duration if prio != 'HIGH' else max(session_duration, 45)))
        due = _clamp_target_date(2 if prio == 'HIGH' else 5, deadline)

        problem_desc = (
            f"ML mastery predicts {t['ml_mastery']} ({acc}% accuracy, {sc}% score across {att} attempt(s))."
        )
        if lec_pct < 90.0:
            problem_desc += f" Associated lecture completion is only {lec_pct}%."

        cards.append({
            'title': f"Strengthen {t['topic_name']} ({t['subject_name']})",
            'observation': f"Accuracy is {acc}% (previous score {prev}%, improvement {imp:+.1f}%, solving time {time_m} min).",
            'problem': problem_desc,
            'reason': exp['summary_reason'],
            'action': exp['recommended_action'],
            'expected_outcome': f"Improve {t['topic_name']} accuracy above 75% and advance mastery toward STRONG before upcoming assessments.",
            'priority': prio,
            'duration': duration,
            'target_date': due,
            'subject_id': t['subject_id'],
            'subject_name': t['subject_name'],
            'topic_id': t['topic_id'],
            'topic_name': t['topic_name'],
            'module_id': t['module_id'],
            'linked_lecture_id': lec_res['lecture_id'] if lec_res else None,
            'linked_lecture_title': lec_res['lecture_title'] if lec_res else None,
            'linked_assignment_id': asgn_res['id'] if asgn_res else None,
            'ml_mastery': t['ml_mastery'],
            'source_note': 'Measured performance + Scikit-learn mastery prediction'
        })

    # Priority B: Incomplete lectures in active high/medium subjects (if fewer than 6 cards)
    for l in lectures:
        if len(cards) >= 6:
            break
        if l['watch_status'] != 'COMPLETED' and l.get('topic_id') not in seen_topic_ids:
            if l.get('topic_id'):
                seen_topic_ids.add(l['topic_id'])
            asgn_res = assignments_by_module.get(l['module_id'])
            prio = 'HIGH' if l['subject_priority'] == 'HIGH' else 'MEDIUM'
            due = _clamp_target_date(3 if prio == 'HIGH' else 6, deadline)
            cards.append({
                'title': f"Complete Lecture & Unlock Assessment: {l['lecture_title']}",
                'observation': f"Watch progress for '{l['lecture_title']}' ({l['subject_name']}) is {round(float(l['progress_pct'] or 0), 1)}% ({l['watch_status']}).",
                'problem': "Module assignment remains locked until lecture completion reaches 90%+, leaving this topic unassessed.",
                'reason': f"{l['subject_name']} is marked {l['subject_priority']} priority in your study profile.",
                'action': "Watch the full video lecture, review the AI Summary & Revision Notes, then attempt the unlocked assessment.",
                'expected_outcome': f"Unlock the {l['subject_name']} module assignment and capture baseline ML mastery metrics.",
                'priority': prio,
                'duration': session_duration,
                'target_date': due,
                'subject_id': l['subject_id'],
                'subject_name': l['subject_name'],
                'topic_id': l.get('topic_id'),
                'topic_name': l.get('topic_name') or l['lecture_title'],
                'module_id': l['module_id'],
                'linked_lecture_id': l['lecture_id'],
                'linked_lecture_title': l['lecture_title'],
                'linked_assignment_id': asgn_res['id'] if asgn_res else None,
                'ml_mastery': 'UNASSESSED',
                'source_note': 'Lecture progress tracking + Subject priority rules'
            })

    # Plan completion rate
    plan_total = int(study_task_stats.get('total_tasks') or 0)
    plan_done = int(study_task_stats.get('completed_tasks') or 0)
    plan_rate = round((plan_done / plan_total) * 100.0, 1) if plan_total else 0.0

    # 7. What next & 8. Goal alignment explanations
    next_steps = []
    if cards:
        next_steps.append(f"Start with your top {cards[0]['priority']} priority focus: {cards[0]['title']} ({cards[0]['duration']} min).")
    if total_attempts == 0 and total_lec_count > 0:
        next_steps.append("Finish at least one core lecture to unlock its adaptive MCQ assignment so the ML model can calibrate your topic mastery.")
    elif weak_topics:
        next_steps.append(f"Dedicate extra weekly blocks from your {hours_per_week}h/week schedule to {len(weak_topics)} weak topic(s) before attempting new modules.")
    elif strong_areas:
        next_steps.append(f"Maintain {len(strong_areas)} strong topic(s) with brief spaced retrieval while progressing remaining semester lectures.")

    goal_alignment = (
        f"Your target '{goal}' "
        + (f"({days_remaining} day(s) remaining until {deadline.strftime('%d %b %Y')}) " if days_remaining is not None else "")
        + f"relies on closing {len(weak_topics)} weak topic(s) and advancing lecture completion ({lec_completion_rate}%) within your {hours_per_week}h/week capacity."
    )

    return {
        'has_data': bool(topic_rows or attempts or lectures),
        'has_assessments': total_attempts > 0,
        'summary_metrics': {
            'total_attempts': total_attempts,
            'avg_accuracy': avg_accuracy,
            'avg_score': avg_score,
            'study_hours': total_study_hours,
            'lectures_completed': completed_lec_count,
            'total_lectures': total_lec_count,
            'lecture_completion_rate': lec_completion_rate,
            'plan_completed': plan_done,
            'plan_total': plan_total,
            'plan_completion_rate': plan_rate,
            'hours_per_week': hours_per_week,
            'goal': goal,
            'deadline': deadline,
            'days_remaining': days_remaining,
        },
        'strong_areas': strong_areas,
        'moderate_topics': moderate_topics,
        'weak_topics': weak_topics,
        'subjects_needing_attention': subjects_needing_attention,
        'trend_status': trend_status,
        'trend_text': trend_text,
        'next_steps': next_steps,
        'goal_alignment': goal_alignment,
        'recommendation_cards': cards,
        'ai_engine_label': 'Scikit-learn Mastery Classifier + Rule-Based Explainable AI'
    }


def sync_advisor_tasks_progress(student_id):
    """Synchronizes AI task completion automatically when linked lectures or assessments are completed."""
    open_tasks = db.fetch_all(
        """SELECT * FROM ai_advisor_tasks
           WHERE student_id=%s AND status IN ('SUGGESTED','ACCEPTED','IN_PROGRESS')""",
        (student_id,)
    )
    for t in open_tasks:
        should_complete = False
        # Completed linked lecture AND either no linked assignment or linked topic improved
        if t.get('linked_lecture_id') and 'Complete Lecture' in (t.get('title') or ''):
            lp = db.fetch_one(
                "SELECT status FROM lecture_progress WHERE student_id=%s AND lecture_id=%s",
                (student_id, t['linked_lecture_id'])
            )
            if lp and lp.get('status') == 'COMPLETED':
                should_complete = True
        elif t.get('topic_id'):
            stp = db.fetch_one(
                "SELECT mastery, accuracy, updated_at FROM student_topic_performance WHERE student_id=%s AND topic_id=%s",
                (student_id, t['topic_id'])
            )
            if stp and stp.get('mastery') == 'STRONG' and float(stp.get('accuracy') or 0) >= 80.0:
                if t.get('created_at') and stp.get('updated_at') and stp['updated_at'] > t['created_at']:
                    should_complete = True

        if should_complete:
            db.execute("UPDATE ai_advisor_tasks SET status='COMPLETED' WHERE id=%s AND student_id=%s", (t['id'], student_id))


def generate_advisor_tasks_for_student(student_id):
    """Generates deduplicated personalized improvement tasks from current AI Progress Advisor analysis."""
    sync_advisor_tasks_progress(student_id)
    analysis = analyze_student_progress(student_id)
    existing = db.fetch_all(
        """SELECT topic_id, linked_lecture_id, title, status
           FROM ai_advisor_tasks
           WHERE student_id=%s AND status IN ('SUGGESTED','ACCEPTED','IN_PROGRESS','POSTPONED')""",
        (student_id,)
    )
    existing_keys = set()
    for row in existing:
        existing_keys.add((row.get('topic_id'), row.get('title')))

    created_count = 0
    today = date.today()
    for card in analysis['recommendation_cards']:
        key = (card.get('topic_id'), card['title'])
        if key in existing_keys:
            continue
        db.execute(
            """INSERT INTO ai_advisor_tasks
               (student_id, subject_id, topic_id, title, observation, reason, description,
                expected_outcome, priority, estimated_duration, assigned_date, due_date,
                status, linked_lecture_id, linked_assignment_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'SUGGESTED', %s, %s)""",
            (
                student_id,
                card.get('subject_id'),
                card.get('topic_id'),
                card['title'][:255],
                card.get('observation'),
                card['reason'],
                card.get('action'),
                (card.get('expected_outcome') or '')[:255],
                card['priority'],
                card['duration'],
                today,
                card['target_date'],
                card.get('linked_lecture_id'),
                card.get('linked_assignment_id'),
            )
        )
        existing_keys.add(key)
        created_count += 1
    return created_count


def confirm_add_advisor_task_to_plan(student_id, advisor_task_id):
    """Adds an accepted AI advisor task to study_tasks ONLY after explicit student confirmation, preventing duplicates."""
    task = db.fetch_one(
        "SELECT * FROM ai_advisor_tasks WHERE id=%s AND student_id=%s",
        (advisor_task_id, student_id)
    )
    if not task:
        return False, 'Task not found.'
    if task.get('linked_study_task_id'):
        existing_st = db.fetch_one(
            "SELECT id FROM study_tasks WHERE id=%s AND student_id=%s",
            (task['linked_study_task_id'], student_id)
        )
        if existing_st:
            return False, 'This task is already linked in your active Study Plan.'

    # Insert into study_tasks without modifying or wiping existing study_tasks
    new_study_task_id = db.execute(
        """INSERT INTO study_tasks
           (student_id, subject_id, topic_id, title, description, priority, duration, due_date, status, source)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', 'AI')""",
        (
            student_id,
            task.get('subject_id'),
            task.get('topic_id'),
            task['title'],
            task.get('description') or task.get('reason'),
            task['priority'],
            task['estimated_duration'],
            task['due_date'],
        )
    )
    new_status = 'ACCEPTED' if task['status'] == 'SUGGESTED' else task['status']
    db.execute(
        "UPDATE ai_advisor_tasks SET linked_study_task_id=%s, status=%s WHERE id=%s AND student_id=%s",
        (new_study_task_id, new_status, advisor_task_id, student_id)
    )
    return True, 'Task added to your active Study Plan schedule.'
