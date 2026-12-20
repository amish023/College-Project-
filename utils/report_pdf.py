"""Professional Multi-Page PDF Learning Report Generator & Snapshot Builder.
Uses ReportLab + Matplotlib (Agg) styled in Option C Navy / Electric Blue / Violet.
Strictly separates Measured Performance, ML Predictions, and AI Recommendations.
"""
import io
import json
import os
import uuid
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as RLImage, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
)

from utils import database as db
from utils.advisor_service import analyze_student_progress
from utils.portfolio_service import (
    AVATAR_UPLOAD_DIR, REPORT_STORAGE_DIR, compute_student_badges, get_or_create_profile
)


NAVY = colors.HexColor('#080D1B')
SLATE_NAVY = colors.HexColor('#0D1528')
CARD_BG = colors.HexColor('#121E35')
ELECTRIC_BLUE = colors.HexColor('#38BDF8')
VIOLET = colors.HexColor('#8B5CF6')
SUCCESS_GREEN = colors.HexColor('#10B981')
WARNING_AMBER = colors.HexColor('#F59E0B')
DANGER_RED = colors.HexColor('#EF4444')
TEXT_DARK = colors.HexColor('#0F172A')
TEXT_MUTED = colors.HexColor('#475569')
BORDER_LIGHT = colors.HexColor('#CBD5E1')
SURFACE_ALT = colors.HexColor('#F1F5F9')


def build_report_snapshot(student_id, period_type, period_start, period_end):
    """Collects verified DB records + ML mastery + AI Advisor data for one report period."""
    student = db.fetch_one(
        'SELECT id, full_name, current_semester FROM students WHERE id=%s', (student_id,)
    )
    pref = db.fetch_one('SELECT * FROM student_preferences WHERE student_id=%s', (student_id,)) or {}
    profile = get_or_create_profile(student_id)
    advisor = analyze_student_progress(student_id)

    # Attempts inside the selected date window
    period_attempts = db.fetch_all(
        """SELECT aa.score, aa.accuracy, aa.correct_answers, aa.incorrect_answers,
                  aa.time_spent_minutes, aa.submitted_at, a.title AS assignment_title,
                  s.name AS subject_name
           FROM assignment_attempts aa
           JOIN assignments a ON a.id = aa.assignment_id
           JOIN modules m ON m.id = a.module_id
           JOIN subjects s ON s.id = m.subject_id
           WHERE aa.student_id = %s AND DATE(aa.submitted_at) BETWEEN %s AND %s
           ORDER BY aa.submitted_at ASC""",
        (student_id, period_start, period_end)
    )

    period_lectures = db.fetch_one(
        """SELECT COUNT(*) AS cnt FROM lecture_progress
           WHERE student_id=%s AND status='COMPLETED'
             AND completed_at IS NOT NULL AND DATE(completed_at) BETWEEN %s AND %s""",
        (student_id, period_start, period_end)
    ) or {'cnt': 0}

    prior_attempts = db.fetch_one(
        """SELECT COUNT(*) AS cnt, AVG(score) AS avg_score, AVG(accuracy) AS avg_acc
           FROM assignment_attempts
           WHERE student_id=%s AND DATE(submitted_at) < %s""",
        (student_id, period_start)
    ) or {'cnt': 0, 'avg_score': None, 'avg_acc': None}

    active_subjects = db.fetch_all(
        """SELECT s.id, s.name, ss.priority
           FROM student_subjects ss
           JOIN subjects s ON s.id = ss.subject_id
           WHERE ss.student_id=%s AND ss.is_active=1""",
        (student_id,)
    )

    topic_rows = db.fetch_all(
        """SELECT stp.*, t.name AS topic_name, s.id AS subject_id, s.name AS subject_name
           FROM student_topic_performance stp
           JOIN topics t ON t.id = stp.topic_id
           JOIN modules m ON m.id = t.module_id
           JOIN subjects s ON s.id = m.subject_id
           JOIN student_subjects ss ON ss.subject_id = s.id AND ss.student_id = stp.student_id
           WHERE stp.student_id=%s AND ss.is_active=1
           ORDER BY stp.priority_score DESC""",
        (student_id,)
    )

    # Period-specific aggregates (keep honest None when 0 attempts)
    p_count = len(period_attempts)
    p_avg_score = round(sum(float(a['score']) for a in period_attempts) / p_count, 1) if p_count else None
    p_avg_acc = round(sum(float(a['accuracy']) for a in period_attempts) / p_count, 1) if p_count else None
    p_study_hrs = round(sum(float(a['time_spent_minutes'] or 0) for a in period_attempts) / 60.0, 2)

    # Subject breakdown from assessed topics
    subject_breakdown = []
    for subj in active_subjects:
        s_topics = [t for t in topic_rows if t['subject_id'] == subj['id'] and int(t.get('attempts') or 0) > 0]
        if s_topics:
            avg_s = round(sum(float(t.get('assignment_score') or t.get('quiz_score') or 0) for t in s_topics) / len(s_topics), 1)
            avg_a = round(sum(float(t.get('accuracy') or 0) for t in s_topics) / len(s_topics), 1)
        else:
            avg_s = None
            avg_a = None
        subject_breakdown.append({
            'name': subj['name'],
            'priority': subj['priority'],
            'assessed_topics': len(s_topics),
            'avg_score': avg_s,
            'avg_accuracy': avg_a
        })

    strong_list = [
        {'topic': t['topic_name'], 'subject': t['subject_name'], 'accuracy': round(float(t.get('accuracy') or 0), 1)}
        for t in advisor['strong_areas']
    ]
    moderate_list = [
        {'topic': t['topic_name'], 'subject': t['subject_name'], 'accuracy': round(float(t.get('accuracy') or 0), 1)}
        for t in advisor['moderate_topics']
    ]
    weak_list = [
        {'topic': t['topic_name'], 'subject': t['subject_name'], 'accuracy': round(float(t.get('accuracy') or 0), 1)}
        for t in advisor['weak_topics']
    ]

    # Action plan from advisor + pending study tasks
    action_plan = [
        {
            'title': c['title'],
            'subject': c['subject_name'],
            'topic': c['topic_name'],
            'reason': c['reason'],
            'priority': c['priority'],
            'duration': c['duration'],
            'target_date': c['target_date'].strftime('%Y-%m-%d') if hasattr(c['target_date'], 'strftime') else str(c['target_date'])
        }
        for c in advisor['recommendation_cards'][:6]
    ]

    # Previous vs current comparison
    prev_acc = round(float(prior_attempts['avg_acc']), 1) if prior_attempts.get('avg_acc') is not None else None
    curr_acc = p_avg_acc if p_avg_acc is not None else advisor['summary_metrics']['avg_accuracy']
    delta_acc = round(curr_acc - prev_acc, 1) if (curr_acc is not None and prev_acc is not None) else None

    display_name = profile.get('display_name') or student['full_name']

    snapshot = {
        'generated_at': datetime.now().strftime('%d %b %Y, %I:%M %p'),
        'period_type': period_type,
        'period_start': period_start.strftime('%Y-%m-%d'),
        'period_end': period_end.strftime('%Y-%m-%d'),
        'student_overview': {
            'display_name': display_name,
            'headline': profile.get('headline') or 'Student Scholar',
            'college_name': profile.get('college_name') or 'Not specified',
            'department': profile.get('department') or 'Not specified',
            'degree_course': profile.get('degree_course') or 'Not specified',
            'semester': student.get('current_semester'),
            'learning_goal': pref.get('learning_goal') or 'Not set',
            'target_date': pref['target_date'].strftime('%Y-%m-%d') if pref.get('target_date') else 'Not set',
            'hours_per_week': int(pref.get('hours_per_week') or 10),
            'learning_style': pref.get('learning_style') or 'Balanced',
            'avatar_mode': profile.get('avatar_mode') or 'INITIALS',
            'photo_filename': profile.get('photo_filename'),
        },
        'performance_analysis': {
            'period_attempts_count': p_count,
            'period_avg_score': p_avg_score,
            'period_avg_accuracy': p_avg_acc,
            'overall_attempts_count': advisor['summary_metrics']['total_attempts'],
            'overall_avg_score': advisor['summary_metrics']['avg_score'],
            'overall_avg_accuracy': advisor['summary_metrics']['avg_accuracy'],
            'subject_breakdown': subject_breakdown,
            'recent_attempts': [
                {
                    'date': a['submitted_at'].strftime('%d %b') if a.get('submitted_at') else '',
                    'subject': a['subject_name'],
                    'assignment': a['assignment_title'],
                    'score': round(float(a['score']), 1),
                    'accuracy': round(float(a['accuracy']), 1),
                }
                for a in period_attempts[-8:]
            ],
        },
        'topic_mastery': {
            'strong': strong_list,
            'moderate': moderate_list,
            'weak': weak_list,
            'counts': {
                'STRONG': len(strong_list),
                'MODERATE': len(moderate_list),
                'WEAK': len(weak_list),
            }
        },
        'learning_activity': {
            'period_lectures_completed': period_lectures['cnt'],
            'total_lectures_completed': advisor['summary_metrics']['lectures_completed'],
            'total_active_lectures': advisor['summary_metrics']['total_lectures'],
            'lecture_completion_rate': advisor['summary_metrics']['lecture_completion_rate'],
            'period_study_hours': p_study_hrs,
            'cumulative_study_hours': advisor['summary_metrics']['study_hours'],
            'plan_completed': advisor['summary_metrics']['plan_completed'],
            'plan_total': advisor['summary_metrics']['plan_total'],
            'plan_completion_rate': advisor['summary_metrics']['plan_completion_rate'],
        },
        'ai_progress_analysis': {
            'engine_label': advisor['ai_engine_label'],
            'trend_status': advisor['trend_status'],
            'trend_text': advisor['trend_text'],
            'goal_alignment': advisor['goal_alignment'],
            'next_steps': advisor['next_steps'],
            'subjects_needing_attention': advisor['subjects_needing_attention'][:5],
        },
        'recommended_action_plan': action_plan,
        'progress_summary': {
            'previous_accuracy': prev_acc,
            'current_accuracy': curr_acc,
            'delta_accuracy': delta_acc,
            'active_subjects': [s['name'] for s in active_subjects],
        }
    }
    return snapshot


def _chart_mastery_png(counts):
    labels = ['Strong', 'Moderate', 'Weak']
    values = [counts.get('STRONG', 0), counts.get('MODERATE', 0), counts.get('WEAK', 0)]
    if sum(values) == 0:
        return None
    fig, ax = plt.subplots(figsize=(4.4, 2.7), dpi=160)
    fig.patch.set_facecolor('#0D1528')
    ax.set_facecolor('#0D1528')
    palette = ['#10B981', '#F59E0B', '#EF4444']
    bars = ax.bar(labels, values, color=palette, width=0.52)
    ax.set_title('ML Topic Mastery Distribution', color='#F8FAFC', fontsize=10.5, fontweight='bold', pad=10)
    ax.tick_params(colors='#CBD5E1', labelsize=9)
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    ax.spines['left'].set_color('#253653')
    ax.spines['bottom'].set_color('#253653')
    for b in bars:
        h = b.get_height()
        ax.text(b.get_x() + b.get_width() / 2.0, h + 0.1, f'{int(h)}', ha='center', va='bottom', color='#F8FAFC', fontsize=9, fontweight='bold')
    ax.set_ylim(0, max(values) + 1.2)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf


def _chart_subject_png(subject_breakdown):
    assessed = [s for s in subject_breakdown if s.get('avg_accuracy') is not None]
    if not assessed:
        return None
    names = [s['name'][:22] for s in assessed]
    accs = [s['avg_accuracy'] for s in assessed]
    fig, ax = plt.subplots(figsize=(4.8, 2.7), dpi=160)
    fig.patch.set_facecolor('#0D1528')
    ax.set_facecolor('#0D1528')
    bars = ax.barh(names, accs, color='#38BDF8', height=0.55)
    ax.set_xlim(0, 105)
    ax.set_title('Subject Average Accuracy (%)', color='#F8FAFC', fontsize=10.5, fontweight='bold', pad=10)
    ax.tick_params(colors='#CBD5E1', labelsize=8.5)
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    ax.spines['left'].set_color('#253653')
    ax.spines['bottom'].set_color('#253653')
    for b in bars:
        w = b.get_width()
        ax.text(min(101, w + 1.8), b.get_y() + b.get_height() / 2.0, f'{w:.0f}%', va='center', color='#F8FAFC', fontsize=8.5, fontweight='bold')
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf


def _esc(val):
    return escape(str(val or ''))


def generate_learning_report_pdf(snapshot, title):
    """Generates a multi-page ReportLab PDF report saved cleanly under instance/reports/."""
    REPORT_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"report_{uuid.uuid4().hex}.pdf"
    dest_path = REPORT_STORAGE_DIR / filename

    ov = snapshot['student_overview']
    perf = snapshot['performance_analysis']
    tm = snapshot['topic_mastery']
    act = snapshot['learning_activity']
    ai = snapshot['ai_progress_analysis']
    plan = snapshot['recommended_action_plan']
    ps = snapshot['progress_summary']

    styles = getSampleStyleSheet()
    h1_style = ParagraphStyle('PLH1', parent=styles['Heading1'], fontName='Helvetica-Bold', fontSize=15, textColor=NAVY, spaceBefore=10, spaceAfter=6)
    h2_style = ParagraphStyle('PLH2', parent=styles['Heading2'], fontName='Helvetica-Bold', fontSize=11.5, textColor=colors.HexColor('#1E3A8A'), spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle('PLBody', parent=styles['Normal'], fontName='Helvetica', fontSize=9.5, leading=13.5, textColor=TEXT_DARK)
    muted_style = ParagraphStyle('PLMuted', parent=styles['Normal'], fontName='Helvetica', fontSize=8.5, leading=12, textColor=TEXT_MUTED)
    cover_tag = ParagraphStyle('CoverTag', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=10, textColor=ELECTRIC_BLUE, spaceAfter=6)
    cover_title = ParagraphStyle('CoverTitle', parent=styles['Title'], fontName='Helvetica-Bold', fontSize=24, leading=30, textColor=colors.white, alignment=0, spaceAfter=10)
    cover_sub = ParagraphStyle('CoverSub', parent=styles['Normal'], fontName='Helvetica', fontSize=12, leading=16, textColor=colors.HexColor('#CBD5E1'), spaceAfter=16)

    def _draw_cover(canvas_obj, doc_obj):
        canvas_obj.saveState()
        w, h = A4
        canvas_obj.setFillColor(NAVY)
        canvas_obj.rect(0, 0, w, h, fill=1, stroke=0)
        # Futuristic top & side accent stripes
        canvas_obj.setFillColor(ELECTRIC_BLUE)
        canvas_obj.rect(0, h - 10, w, 10, fill=1, stroke=0)
        canvas_obj.setFillColor(VIOLET)
        canvas_obj.rect(0, 0, 8, h, fill=1, stroke=0)
        # Footer watermark on cover
        canvas_obj.setFillColor(colors.HexColor('#94A3B8'))
        canvas_obj.setFont('Helvetica', 8.5)
        canvas_obj.drawString(24 * mm, 18 * mm, f"Generated on {snapshot['generated_at']}  |  Personalised Learning AI Report")
        canvas_obj.restoreState()

    def _draw_inner_page(canvas_obj, doc_obj):
        canvas_obj.saveState()
        w, h = A4
        # Top subtle header bar
        canvas_obj.setFillColor(NAVY)
        canvas_obj.rect(0, h - 16 * mm, w, 16 * mm, fill=1, stroke=0)
        canvas_obj.setFillColor(ELECTRIC_BLUE)
        canvas_obj.setFont('Helvetica-Bold', 9)
        canvas_obj.drawString(18 * mm, h - 10 * mm, 'PERSONALISED LEARNING')
        canvas_obj.setFillColor(colors.HexColor('#E2E8F0'))
        canvas_obj.setFont('Helvetica', 8.5)
        canvas_obj.drawRightString(w - 18 * mm, h - 10 * mm, f"{ov['display_name']}  |  {snapshot['period_start']} to {snapshot['period_end']}")
        # Footer with page number
        canvas_obj.setStrokeColor(BORDER_LIGHT)
        canvas_obj.setLineWidth(0.5)
        canvas_obj.line(18 * mm, 15 * mm, w - 18 * mm, 15 * mm)
        canvas_obj.setFillColor(TEXT_MUTED)
        canvas_obj.setFont('Helvetica', 8)
        canvas_obj.drawString(18 * mm, 10 * mm, f"Generated {snapshot['generated_at']}  •  Measured Metrics, ML Mastery & Rule-Based AI Analysis")
        canvas_obj.drawRightString(w - 18 * mm, 10 * mm, f"Page {doc_obj.page}")
        canvas_obj.restoreState()

    story = []

    # ---- COVER PAGE ----
    story.append(Spacer(1, 18 * mm))
    story.append(Paragraph('PERSONALISED LEARNING PLATFORM', cover_tag))
    story.append(Paragraph(_esc(title), cover_title))
    story.append(Paragraph(
        f"Formal Academic Performance, ML Mastery Prediction &amp; Adaptive Progress Report ({_esc(snapshot['period_type'])})",
        cover_sub
    ))

    # Optional uploaded avatar photo on cover page
    photo_name = ov.get('photo_filename')
    if ov.get('avatar_mode') == 'PHOTO' and photo_name:
        photo_path = AVATAR_UPLOAD_DIR / os.path.basename(photo_name)
        if photo_path.exists():
            try:
                story.append(RLImage(str(photo_path), width=26 * mm, height=26 * mm))
                story.append(Spacer(1, 5 * mm))
            except Exception:
                pass

    cover_info = [
        ['Student Name', ov['display_name']],
        ['Academic Program', f"{ov['degree_course']} — {ov['department']}"],
        ['Institution', ov['college_name']],
        ['Current Semester', f"Semester {ov['semester'] or '—'}"],
        ['Reporting Period', f"{snapshot['period_start']} to {snapshot['period_end']} ({snapshot['period_type']})"],
        ['Generated Date', snapshot['generated_at']],
    ]
    ctbl = Table(cover_info, colWidths=[50 * mm, 110 * mm])
    ctbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), CARD_BG),
        ('TEXTCOLOR', (0, 0), (0, -1), ELECTRIC_BLUE),
        ('TEXTCOLOR', (1, 0), (1, -1), colors.white),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#253653')),
        ('BOX', (0, 0), (-1, -1), 1, ELECTRIC_BLUE),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
    ]))
    story.append(ctbl)
    story.append(Spacer(1, 14 * mm))

    method_note = Paragraph(
        "<b>Data Integrity Note:</b> Every score, accuracy figure, and completion count in this report is computed from "
        "recorded student database activity. Topic mastery classifications are produced by the trained Scikit-learn model, "
        "and study recommendations are generated by the interpretable AI Progress Advisor.",
        ParagraphStyle('CoverNote', parent=styles['Normal'], fontName='Helvetica', fontSize=9, leading=13, textColor=colors.HexColor('#E2E8F0'))
    )
    ntbl = Table([[method_note]], colWidths=[160 * mm])
    ntbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), SLATE_NAVY),
        ('BOX', (0, 0), (-1, -1), 0.8, VIOLET),
        ('PADDING', (0, 0), (-1, -1), 10),
    ]))
    story.append(ntbl)
    story.append(PageBreak())

    # ---- SECTION 1: STUDENT OVERVIEW ----
    story.append(Paragraph('1. Student Overview &amp; Learning Target', h1_style))
    ov_rows = [
        ['Field', 'Recorded Detail'],
        ['Student & Headline', f"{ov['display_name']} — {ov['headline']}"],
        ['Semester & Department', f"Semester {ov['semester'] or '—'} | {ov['department']}"],
        ['Learning Goal', ov['learning_goal']],
        ['Target Date & Style', f"Due {ov['target_date']} | {ov['hours_per_week']} hrs/week ({ov['learning_style']})"],
    ]
    t1 = Table(ov_rows, colWidths=[52 * mm, 120 * mm])
    t1.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), NAVY),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND', (0, 1), (-1, -1), SURFACE_ALT),
        ('TEXTCOLOR', (0, 1), (-1, -1), TEXT_DARK),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(t1)
    story.append(Spacer(1, 6 * mm))

    # ---- SECTION 2: PERFORMANCE ANALYSIS ----
    story.append(Paragraph('2. Measured Performance Analysis', h1_style))
    p_acc_str = f"{perf['period_avg_accuracy']}%" if perf['period_avg_accuracy'] is not None else 'No attempts in period'
    p_sc_str = f"{perf['period_avg_score']}%" if perf['period_avg_score'] is not None else 'No attempts in period'
    o_acc_str = f"{perf['overall_avg_accuracy']}%" if perf['overall_avg_accuracy'] is not None else 'Unavailable'
    o_sc_str = f"{perf['overall_avg_score']}%" if perf['overall_avg_score'] is not None else 'Unavailable'

    kpi_rows = [
        ['Period Attempts', 'Period Avg Score', 'Period Avg Accuracy', 'Cumulative Accuracy', 'Cumulative Score'],
        [str(perf['period_attempts_count']), p_sc_str, p_acc_str, o_acc_str, o_sc_str]
    ]
    t2 = Table(kpi_rows, colWidths=[30 * mm, 34 * mm, 38 * mm, 36 * mm, 34 * mm])
    t2.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), SLATE_NAVY),
        ('TEXTCOLOR', (0, 0), (-1, 0), ELECTRIC_BLUE),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
        ('PADDING', (0, 0), (-1, -1), 7),
    ]))
    story.append(t2)
    story.append(Spacer(1, 4 * mm))

    if perf['subject_breakdown']:
        subj_rows = [['Subject', 'Priority', 'Assessed Topics', 'Avg Score', 'Avg Accuracy']]
        for s in perf['subject_breakdown']:
            subj_rows.append([
                s['name'],
                s['priority'],
                str(s['assessed_topics']),
                f"{s['avg_score']}%" if s['avg_score'] is not None else 'Not assessed',
                f"{s['avg_accuracy']}%" if s['avg_accuracy'] is not None else 'Not assessed',
            ])
        ts = Table(subj_rows, colWidths=[62 * mm, 24 * mm, 28 * mm, 28 * mm, 30 * mm])
        ts.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), NAVY),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('GRID', (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, SURFACE_ALT]),
            ('PADDING', (0, 0), (-1, -1), 5),
        ]))
        story.append(ts)

    # Embedded Matplotlib Charts (real stored metrics only)
    chart_m = _chart_mastery_png(tm['counts'])
    chart_s = _chart_subject_png(perf['subject_breakdown'])
    if chart_m or chart_s:
        story.append(Spacer(1, 5 * mm))
        chart_cells = []
        if chart_m:
            chart_cells.append(RLImage(chart_m, width=82 * mm, height=50 * mm))
        if chart_s:
            chart_cells.append(RLImage(chart_s, width=86 * mm, height=50 * mm))
        ct = Table([chart_cells], colWidths=[85 * mm] * len(chart_cells))
        story.append(ct)

    story.append(Spacer(1, 5 * mm))

    # ---- SECTION 3: TOPIC MASTERY (ML PREDICTIONS) ----
    story.append(Paragraph('3. Topic Mastery Distribution (ML Predictions)', h1_style))
    story.append(Paragraph(
        f"Strong Topics ({tm['counts']['STRONG']}): " +
        (_esc(', '.join(f"{x['topic']} ({x['accuracy']}%)" for x in tm['strong'][:8])) or 'None assessed yet'),
        body_style
    ))
    story.append(Paragraph(
        f"Moderate Topics ({tm['counts']['MODERATE']}): " +
        (_esc(', '.join(f"{x['topic']} ({x['accuracy']}%)" for x in tm['moderate'][:8])) or 'None'),
        body_style
    ))
    story.append(Paragraph(
        f"Weak Topics Requiring Focus ({tm['counts']['WEAK']}): " +
        (_esc(', '.join(f"{x['topic']} ({x['accuracy']}%)" for x in tm['weak'][:8])) or 'None flagged'),
        body_style
    ))
    story.append(Spacer(1, 5 * mm))

    # ---- SECTION 4: LEARNING ACTIVITY ----
    story.append(Paragraph('4. Learning Activity Summary', h1_style))
    act_rows = [
        ['Activity Metric', 'Period / Cumulative Value'],
        ['Lectures Completed (Selected Period)', str(act['period_lectures_completed'])],
        ['Lectures Completed (Active Subjects Total)', f"{act['total_lectures_completed']} / {act['total_active_lectures']} ({act['lecture_completion_rate']}%)"],
        ['Study Hours Logged (Period / Cumulative)', f"{act['period_study_hours']}h / {act['cumulative_study_hours']}h"],
        ['Study Plan Completion Rate', f"{act['plan_completed']} / {act['plan_total']} tasks ({act['plan_completion_rate']}%)"],
    ]
    t4 = Table(act_rows, colWidths=[86 * mm, 86 * mm])
    t4.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), NAVY),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, SURFACE_ALT]),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(t4)
    story.append(Spacer(1, 5 * mm))

    # ---- SECTION 5: AI PROGRESS ANALYSIS ----
    story.append(Paragraph('5. AI Progress Analysis &amp; Explanations', h1_style))
    story.append(Paragraph(f"<b>Engine:</b> {_esc(ai['engine_label'])}", muted_style))
    story.append(Paragraph(f"<b>Performance Trend ({_esc(ai['trend_status'])}):</b> {_esc(ai['trend_text'])}", body_style))
    story.append(Paragraph(f"<b>Goal Alignment:</b> {_esc(ai['goal_alignment'])}", body_style))
    if ai['next_steps']:
        story.append(Paragraph('<b>Prioritized Guidance:</b>', h2_style))
        for st in ai['next_steps']:
            story.append(Paragraph(f"&bull; {_esc(st)}", body_style))
    story.append(Spacer(1, 5 * mm))

    # ---- SECTION 6: RECOMMENDED ACTION PLAN ----
    story.append(Paragraph('6. Recommended Personalized Action Plan', h1_style))
    if plan:
        plan_rows = [['Task', 'Subject / Topic', 'Priority', 'Duration', 'Target Date']]
        for p in plan:
            plan_rows.append([
                Paragraph(_esc(p['title']), muted_style),
                Paragraph(_esc(f"{p['subject']} -> {p['topic']}"), muted_style),
                p['priority'],
                f"{p['duration']} min",
                p['target_date'],
            ])
        t6 = Table(plan_rows, colWidths=[56 * mm, 46 * mm, 20 * mm, 22 * mm, 28 * mm])
        t6.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), NAVY),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, SURFACE_ALT]),
            ('PADDING', (0, 0), (-1, -1), 5),
        ]))
        story.append(t6)
    else:
        story.append(Paragraph('No pending remedial action items required based on current records.', body_style))
    story.append(Spacer(1, 5 * mm))

    # ---- SECTION 7: PROGRESS SUMMARY ----
    story.append(Paragraph('7. Overall Progress Summary', h1_style))
    prev_s = f"{ps['previous_accuracy']}%" if ps['previous_accuracy'] is not None else 'No prior baseline'
    curr_s = f"{ps['current_accuracy']}%" if ps['current_accuracy'] is not None else 'Unavailable'
    delta_s = f"{ps['delta_accuracy']:+.1f}%" if ps['delta_accuracy'] is not None else 'N/A'
    story.append(Paragraph(
        f"<b>Previous Baseline Accuracy:</b> {prev_s} &nbsp;|&nbsp; "
        f"<b>Current Measured Accuracy:</b> {curr_s} &nbsp;|&nbsp; "
        f"<b>Net Shift:</b> {delta_s}",
        body_style
    ))
    story.append(Paragraph(
        f"<b>Active Subjects Covered:</b> {_esc(', '.join(ps['active_subjects']) or 'None selected')}",
        body_style
    ))

    doc = SimpleDocTemplate(
        str(dest_path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=22 * mm,
        bottomMargin=20 * mm,
        title=title
    )
    doc.build(story, onFirstPage=_draw_cover, onLaterPages=_draw_inner_page)
    return filename
