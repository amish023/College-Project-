"""NOVA — Persistent Context-Aware AI Learning Assistant Service.
Enforces strict public/private student isolation, rate limiting, input validation,
and honest built-in Knowledge Base + Scikit-learn/Advisor grounding.
"""
import os
import re
from datetime import date

from utils import database as db
from utils.advisor_service import analyze_student_progress


PUBLIC_WELCOME = (
    "Hi! I'm NOVA, your AI Learning Assistant. I can help you explore this platform "
    "and understand how personalized learning works."
)

STUDENT_WELCOME = "Welcome back! I'm NOVA. How can I support your learning today?"

PUBLIC_SUGGESTIONS = [
    "What is this project?",
    "What are its main features?",
    "How does AI analyze student performance?",
    "What is adaptive learning?",
    "How can I create an account?",
]

STUDENT_SUGGESTIONS = [
    "Explain my weak topics.",
    "What should I study today?",
    "Explain my performance.",
    "Help me understand an academic topic.",
    "What improvements should I focus on?",
]

SQL_OR_CODE_PROBE_RE = re.compile(
    r"(\bSELECT\b.+\bFROM\b|\bDROP\s+TABLE\b|\bUNION\s+SELECT\b|\bDELETE\s+FROM\b|\bINSERT\s+INTO\b|;\s*--|<script\b|__import__\(|os\.system\(|eval\()",
    re.IGNORECASE,
)


def service_metadata():
    """Honest disclosure of active AI engine without pretending external API connectivity."""
    external_configured = bool(os.environ.get('GEMINI_API_KEY') or os.environ.get('OPENAI_API_KEY'))
    return {
        'online': True,
        'external_ai_configured': external_configured,
        'engine_label': 'Built-in Knowledge Base + ML Engine' if not external_configured else 'Hybrid External AI + ML Engine',
    }


def detect_page_context(page_path):
    p = (page_path or '/').lower()
    if p.startswith('/dashboard'):
        return 'dashboard'
    if p.startswith('/performance'):
        return 'performance'
    if p.startswith('/recommendations') or p.startswith('/weak-topics') or p.startswith('/ai-advisor'):
        return 'weak_topics'
    if p.startswith('/study-plan') or p.startswith('/todo') or p.startswith('/ai-tasks'):
        return 'study_plan'
    if p.startswith('/assignment'):
        return 'assignments'
    if p.startswith('/reports') or p.startswith('/weekly-report'):
        return 'reports'
    if p.startswith('/portfolio') or p.startswith('/profile'):
        return 'portfolio_profile'
    if p.startswith('/lecture') or p.startswith('/module') or p.startswith('/subjects'):
        return 'lectures_subjects'
    if p.startswith('/login') or p.startswith('/register'):
        return 'auth'
    if p.startswith('/shared-report'):
        return 'public_report'
    return 'landing'


def context_suggestion_for_page(page_ctx, is_authenticated):
    if not is_authenticated:
        if page_ctx == 'auth':
            return "How do I create an account or log in?"
        return None
    mapping = {
        'dashboard': "Explain my dashboard progress.",
        'performance': "Explain my performance charts and scores.",
        'weak_topics': "Explain my weak topics and why they need attention.",
        'study_plan': "What should I study today from my plan?",
        'assignments': "Help me understand how to prepare for my assignment.",
        'reports': "Explain the findings in my learning reports.",
        'portfolio_profile': "How can I complete my profile and QR portfolio?",
        'lectures_subjects': "How do lectures unlock assignments?",
    }
    return mapping.get(page_ctx)


def sanitize_user_message(raw_text):
    text = (raw_text or '').strip()
    if not text:
        raise ValueError("Please enter a question for NOVA.")
    if len(text) > 1000:
        raise ValueError("Message is too long (maximum 1,000 characters).")
    if SQL_OR_CODE_PROBE_RE.search(text):
        raise ValueError(
            "For security reasons, raw code or database queries cannot be executed here. "
            "Ask me about platform features, study concepts, or your authorized learning progress!"
        )
    return text


def load_student_nova_history(student_id, limit=40):
    rows = list(db.fetch_all(
        """SELECT id, role, message_text, page_context,
                  DATE_FORMAT(created_at, '%%H:%%i') AS time_label
           FROM nova_chat_messages
           WHERE student_id = %s
           ORDER BY id DESC LIMIT %s""",
        (student_id, int(limit))
    ) or ())
    rows.reverse()
    return [
        {
            'id': r['id'],
            'role': r['role'],
            'text': r['message_text'],
            'page_context': r.get('page_context'),
            'time': r.get('time_label') or '',
        }
        for r in rows
    ]


def save_student_nova_turn(student_id, user_msg, assistant_msg, page_ctx):
    db.execute(
        "INSERT INTO nova_chat_messages (student_id, role, message_text, page_context) VALUES (%s, 'user', %s, %s)",
        (student_id, user_msg, page_ctx[:80])
    )
    db.execute(
        "INSERT INTO nova_chat_messages (student_id, role, message_text, page_context) VALUES (%s, 'assistant', %s, %s)",
        (student_id, assistant_msg, page_ctx[:80])
    )


def clear_student_nova_history(student_id):
    db.execute("DELETE FROM nova_chat_messages WHERE student_id=%s", (student_id,))


def _public_visitor_reply(msg, page_ctx):
    q = msg.lower()

    # Strict privacy boundary for public users
    if any(k in q for k in ('my weak', 'my score', 'my performance', 'my topic', 'my plan', 'my report', 'my profile', 'student id', 'show student')):
        return (
            "Private academic records, scores, and personalized study plans are strictly protected. "
            "Please **Log In** or **Create an Account** to let NOVA analyze your own authorized learning data.",
            ["How can I create an account?", "What is this project?", "What are its main features?"]
        )

    if any(k in q for k in ('what is this project', 'about this', 'introduce', 'personalised learning', 'personalized learning', 'platform do')):
        return (
            "**Personalised Learning** is an AI-Based Personalized Learning System for Student Performance Analysis and Adaptive Study Plan Generation.\n\n"
            "Instead of treating every learner the same, it guides each student through semester selection, subject prioritization, video lecture tracking, "
            "lecture-unlocked MCQ assessments, Scikit-learn topic mastery prediction (**Strong / Moderate / Weak**), explainable weak-topic detection, "
            "and an adaptive weekly study plan.",
            ["What are its main features?", "How does AI analyze student performance?", "How can I create an account?"]
        )

    if any(k in q for k in ('feature', 'what can', 'modules', 'capabilities', 'qr', 'portfolio', 'report')):
        return (
            "Key capabilities of **Personalised Learning**:\n"
            "• **Semester & Subject Personalization:** Customize subjects across Semesters 1–8 with HIGH/MEDIUM/LOW priorities.\n"
            "• **Lecture Watch Tracking & Locking:** Track real video progress; assignments unlock only after lecture completion.\n"
            "• **ML Topic Mastery & Explainable AI:** Scikit-learn predicts Weak, Moderate, or Strong mastery with transparent reasoning.\n"
            "• **AI Progress Advisor & Tasks:** Personalized improvement recommendations and confirmable tasks.\n"
            "• **Adaptive Study Plan & To-Do List:** Rebalances automatically after every assignment attempt.\n"
            "• **QR Digital Portfolio & PDF Reports:** Privacy-controlled QR sharing and multi-page downloadable reports.",
            ["How does AI analyze student performance?", "What is adaptive learning?", "How can I create an account?"]
        )

    if any(k in q for k in ('how does ai', 'machine learning', 'ml', 'analyze', 'predict', 'mastery', 'algorithm')):
        return (
            "Our ML pipeline uses a trained **Scikit-learn classifier** (evaluated across Decision Tree, Random Forest, and Logistic Regression) "
            "using features like quiz score, accuracy, assignment attempts, solving time, previous score, study hours, difficulty, lecture completion, and improvement.\n\n"
            "It predicts each topic as **WEAK (0)**, **MODERATE (1)**, or **STRONG (2)** and pairs that prediction with weighted Explainable AI priority scoring so students see *why* a topic needs attention.",
            ["What is adaptive learning?", "What are its main features?", "How can I create an account?"]
        )

    if any(k in q for k in ('adaptive learning', 'study plan', 'adaptive plan')):
        return (
            "**Adaptive Learning** means your study schedule evolves continuously with your results:\n\n"
            "1. Complete a topic lecture (assignments stay locked until 90%+ watched).\n"
            "2. Attempt an MCQ assessment tuned to your history.\n"
            "3. ML updates your Topic Mastery & Priority Score.\n"
            "4. Weak topics automatically receive higher priority and dedicated study blocks in next week's plan, while mastered topics shift to lighter revision.",
            ["How does AI analyze student performance?", "How can I create an account?"]
        )

    if any(k in q for k in ('create', 'register', 'sign up', 'account', 'login', 'start', 'get started')):
        return (
            "Creating an account takes less than a minute:\n"
            "1. Click **Get Started** or open **/register**.\n"
            "2. Enter your Full Name, Email, Password (min 6 chars), and optional Roll Number.\n"
            "3. Log in to choose your Semester (1–8), pick your focus subjects with priorities, set your weekly study target, and generate your initial AI study plan!",
            ["What is this project?", "What is adaptive learning?"]
        )

    if any(k in q for k in ('page', 'here', 'where am i')) or page_ctx in ('auth', 'public_report'):
        if page_ctx == 'auth':
            return (
                "You are on the **Authentication** screen. Log in with your existing student credentials or switch to **Create Account** to set up your semester and personalized AI study plan.",
                ["How can I create an account?", "What is this project?"]
            )
        return (
            "You are exploring **Personalised Learning** in **Public Visitor Mode**. Feel free to ask about the platform's ML architecture, adaptive study loop, features, or how to create your student account!",
            PUBLIC_SUGGESTIONS[:3]
        )

    # Academic concept query even in public mode (safe general knowledge)
    academic = _academic_topic_explainer(msg)
    if academic:
        return academic, ["What is this project?", "How can I create an account?"]

    return (
        "I'm **NOVA**, your AI Learning Assistant in **Public Visitor Mode** (*Built-in Platform Knowledge Base*).\n\n"
        "Ask me about:\n"
        "• How this AI personalized learning system works\n"
        "• Machine learning topic mastery prediction\n"
        "• Adaptive study plans, QR portfolios & PDF reports\n"
        "• How to create a student account",
        PUBLIC_SUGGESTIONS[:4]
    )


def _academic_topic_explainer(msg):
    q = msg.lower()
    topics = [
        (('linked list', 'linked lists'),
         "**Linked Lists** store elements in non-contiguous nodes where each node holds `data` and a `next` pointer.\n"
         "• *Pros:* O(1) insertion/deletion at a known pointer, dynamic size.\n"
         "• *Cons:* O(n) sequential lookup (no random indexing) and extra pointer memory.\n"
         "• *Study tip:* Trace pointer updates step-by-step on paper for insertion at head, middle, and reversal."),
        (('stack', 'queue', 'stacks', 'queues'),
         "**Stacks & Queues** are linear ADTs with restricted access:\n"
         "• **Stack (LIFO):** `push`, `pop`, `peek` at one end (`top`) — used in function call frames, undo history, expression evaluation.\n"
         "• **Queue (FIFO):** `enqueue` at `rear`, `dequeue` at `front` — used in CPU scheduling, BFS graph traversal, buffering."),
        (('neural network', 'backpropagation', 'deep learning', 'perceptron'),
         "**Neural Networks** learn layered representations using weights, biases, and non-linear activations (ReLU, Sigmoid, Softmax).\n"
         "• **Forward pass:** Computes predictions from inputs layer-by-layer.\n"
         "• **Loss function:** Measures prediction error (MSE or Cross-Entropy).\n"
         "• **Backpropagation + Gradient Descent:** Applies the chain rule backwards to update weights (`w := w - lr * dL/dw`) and minimize loss."),
        (('machine learning', 'supervised', 'unsupervised', 'random forest', 'decision tree', 'logistic regression'),
         "**Machine Learning Core Paradigms:**\n"
         "• **Supervised Learning:** Learns from labeled `(X, y)` pairs (e.g., Logistic Regression, Decision Trees, Random Forests predicting mastery classes).\n"
         "• **Unsupervised Learning:** Discovers structure in unlabeled data (e.g., K-Means clustering, PCA).\n"
         "• **Evaluation:** Always split Train/Test cleanly and inspect Accuracy, Precision, Recall, F1, and Confusion Matrix."),
        (('transaction', 'acid', 'dbms', 'concurrency', 'normalization', 'normal form'),
         "**DBMS Transactions & ACID Properties:**\n"
         "• **Atomicity:** All operations in a transaction succeed together or roll back completely.\n"
         "• **Consistency:** Moves database from one valid constraint-preserving state to another.\n"
         "• **Isolation:** Concurrent transactions do not corrupt intermediate reads (Two-Phase Locking / isolation levels).\n"
         "• **Durability:** Committed changes survive crashes via Write-Ahead Logging (WAL)."),
        (('deadlock', 'operating system', 'cpu scheduling', 'paging', 'virtual memory'),
         "**Operating Systems Key Concepts:**\n"
         "• **Deadlock Conditions (Coffman):** Mutual Exclusion, Hold & Wait, No Preemption, and Circular Wait — break any one to prevent deadlock.\n"
         "• **CPU Scheduling:** FCFS, SJF, Round Robin (time-quantum), Priority Scheduling.\n"
         "• **Paging:** Maps fixed-size virtual pages to physical frames via Page Tables to eliminate external fragmentation."),
        (('dynamic programming', 'dp', 'memoization', 'knapsack', 'algorithm', 'sorting', 'searching'),
         "**Algorithm Design Essentials:**\n"
         "• **Dynamic Programming:** Applies when a problem has *Optimal Substructure* and *Overlapping Subproblems* (solve top-down with memoization or bottom-up with DP table).\n"
         "• **Divide & Conquer:** Merge Sort & Quick Sort (`O(n log n)` average) vs Binary Search (`O(log n)` on sorted arrays)."),
        (('a* search', 'heuristic', 'search algorithm', 'bfs', 'dfs', 'artificial intelligence'),
         "**AI State-Space Search:**\n"
         "• **BFS:** Shortest unweighted path, `O(V + E)` space.\n"
         "• **DFS:** Low memory, explores depth-first.\n"
         "• **A* Search:** Evaluates `f(n) = g(n) + h(n)` (actual cost + admissible heuristic estimate) to find optimal paths efficiently."),
        (('tcp', 'udp', 'osi', 'computer networks', 'http', 'dns'),
         "**Computer Networks Core:**\n"
         "• **TCP:** Connection-oriented (3-way handshake), reliable ordered byte stream with flow & congestion control.\n"
         "• **UDP:** Connectionless, low-overhead datagrams suited for live streaming or DNS.\n"
         "• **OSI vs TCP/IP:** Physical/Data Link -> Network (IP) -> Transport (TCP/UDP) -> Application (HTTP, DNS)."),
    ]
    for keywords, explanation in topics:
        if any(k in q for k in keywords):
            return explanation
    return None


def _student_authenticated_reply(student_id, student, msg, page_ctx):
    q = msg.lower()
    analysis = analyze_student_progress(student_id)
    sm = analysis['summary_metrics']
    first_name = (student.get('full_name') or 'Student').split()[0]

    # 1. Explicit page-context help or explanation
    if any(k in q for k in ('this page', 'what is here', 'explain chart', 'charts', 'current page', 'how to use')) or (
        page_ctx == 'dashboard' and 'dashboard' in q
    ):
        ctx_notes = {
            'dashboard': (
                f"On your **Dashboard**, your overall metrics show **{sm['lectures_completed']}/{sm['total_lectures']} lectures** completed, "
                f"**{sm['plan_completed']}/{sm['plan_total']} study tasks** finished, and "
                + (f"**{sm['avg_accuracy']}% average accuracy** across {sm['total_attempts']} attempt(s)." if sm['avg_accuracy'] is not None else "no assignment attempts yet.")
                + "\n\nUse the **Today's Recommendation** card to jump straight to your highest-priority topic."
            ),
            'performance': (
                f"On **Performance Analysis**, the charts pull from your real `assignment_attempts` and `student_topic_performance` rows:\n"
                f"• **Topic Mastery counts:** {len(analysis['strong_areas'])} Strong, {len(analysis['moderate_topics'])} Moderate, {len(analysis['weak_topics'])} Weak.\n"
                f"• **Measured Trend:** {analysis['trend_text']}"
            ),
            'weak_topics': (
                "On **AI Progress Advisor / Recommendations**, each card pairs Scikit-learn mastery predictions with Explainable AI priority factors "
                "(accuracy deficit, repeated mistakes, solving time, prior delta, and incomplete lectures)."
            ),
            'study_plan': (
                f"Your **Adaptive Study Plan** allocates study sessions based on your **{sm['hours_per_week']} hrs/week** target toward `{sm['goal']}`. "
                "When you finish an assignment, weak topics automatically get more focus blocks."
            ),
            'assignments': (
                "Module **Assignments** unlock once a module's lecture reaches 90%+ watched. Questions adapt to your mastery & past mistakes. "
                "Ask me to explain any concept you are revising (I won't give direct MCQ answers, but I'll clarify the theory!)."
            ),
            'reports': (
                "In **My Learning Reports**, you can generate multi-page PDF summaries for Weekly, Monthly, or Custom date ranges. "
                "Reports stay private by default until you generate a separate revocable QR link."
            ),
            'portfolio_profile': (
                "In **My Profile & Digital Portfolio**, only explicitly approved sections appear when your QR code is scanned. "
                "Your email, roll number, password, and raw DB IDs are always hidden from public QR endpoints."
            ),
            'lectures_subjects': (
                "Watch lectures carefully on this page to reach **COMPLETED (90%+)** status — that automatically unlocks the module's adaptive assignment "
                "and feeds your ML Topic Mastery profile."
            ),
        }
        return (
            ctx_notes.get(page_ctx, f"You're viewing your personalized portal, {first_name}. Ask about your weak topics, study schedule, or performance!"),
            ["Explain my weak topics.", "What should I study today?", "Explain my performance."]
        )

    # 2. Weak topics & improvements
    if any(k in q for k in ('weak topic', 'weakness', 'need attention', 'improve', 'improvement', 'focus on', 'prioritize', 'why')):
        weak = analysis['weak_topics']
        mod = analysis['moderate_topics']
        cards = analysis['recommendation_cards']
        if weak:
            lines = [f"Here are your highest-priority **Weak Topics** detected by our ML classifier & priority engine, {first_name}:"]
            for t in weak[:4]:
                lines.append(
                    f"• **{t['topic_name']}** ({t['subject_name']}): `{round(float(t.get('accuracy') or 0), 1)}%` accuracy, "
                    f"`{int(t.get('attempts') or 0)}` attempt(s), priority score `{t['calc_priority_score']}/100`."
                )
            if cards:
                lines.append(f"\n**Recommended Next Action:** {cards[0]['action']} (~{cards[0]['duration']} min)")
            return "\n".join(lines), ["What should I study today?", "Explain my performance.", "Help me understand an academic topic."]
        elif mod:
            lines = [f"Good news, {first_name}: you have **0 WEAK topics** right now! Here are **Moderate** topics you can push to Strong:"]
            for t in mod[:3]:
                lines.append(f"• **{t['topic_name']}** ({t['subject_name']}): `{round(float(t.get('accuracy') or 0), 1)}%` accuracy.")
            return "\n".join(lines), ["What should I study today?", "Explain my performance."]
        elif cards:
            return (
                f"You don't have weak assessed topics flagged yet because **{sm['total_attempts']} assignment(s)** are recorded so far.\n\n"
                f"Top priority from your active subjects: **{cards[0]['title']}** — {cards[0]['action']}",
                ["What should I study today?", "How do lectures unlock assignments?"]
            )
        return (
            f"All assessed topics look solid! Keep progressing through your remaining **{sm['total_lectures'] - sm['lectures_completed']}** active lectures.",
            ["What should I study today?", "Explain my performance."]
        )

    # 3. What to study today / study plan / tasks
    if any(k in q for k in ('study today', 'today', 'study plan', 'schedule', 'to-do', 'todo', 'task', 'next')):
        today_str = date.today().strftime('%Y-%m-%d')
        pending_tasks = db.fetch_all(
            """SELECT title, priority, duration, due_date, source
               FROM study_tasks
               WHERE student_id=%s AND status='PENDING'
               ORDER BY due_date ASC, FIELD(priority, 'HIGH', 'MEDIUM', 'LOW') LIMIT 4""",
            (student_id,)
        )
        advisor_tasks = db.fetch_all(
            """SELECT title, priority, estimated_duration, status
               FROM ai_advisor_tasks
               WHERE student_id=%s AND status IN ('SUGGESTED', 'ACCEPTED', 'IN_PROGRESS')
               ORDER BY FIELD(priority, 'HIGH', 'MEDIUM', 'LOW'), due_date ASC LIMIT 3""",
            (student_id,)
        )
        lines = [f"Here is your recommended focus for today ({today_str}), **{first_name}**:"]
        if pending_tasks:
            lines.append("\n**From Your Study Plan / To-Do:**")
            for st in pending_tasks:
                due_txt = st['due_date'].strftime('%d %b') if st.get('due_date') else 'Soon'
                lines.append(f"• [{st['priority']}] **{st['title']}** — {st['duration']} min (Due {due_txt})")
        if advisor_tasks:
            lines.append("\n**AI Advisor Recommended Tasks:**")
            for at in advisor_tasks:
                lines.append(f"• [{at['priority']}] **{at['title']}** — {at['estimated_duration']} min ({at['status']})")
        if not pending_tasks and not advisor_tasks:
            if analysis['recommendation_cards']:
                top = analysis['recommendation_cards'][0]
                lines.append(f"\n• Start with **{top['title']}** ({top['duration']} min): {top['action']}")
            else:
                lines.append("\nYou have no pending tasks right now! Open **AI Progress Advisor** or **My Subjects** to start a new module.")
        return "\n".join(lines), ["Explain my weak topics.", "Explain my performance."]

    # 4. Performance & Reports summary
    if any(k in q for k in ('performance', 'score', 'accuracy', 'progress', 'report', 'strong', 'badge', 'trend')):
        latest_rep = db.fetch_one(
            "SELECT title, period_type, created_at FROM learning_reports WHERE student_id=%s ORDER BY created_at DESC LIMIT 1",
            (student_id,)
        )
        acc_txt = f"{sm['avg_accuracy']}%" if sm['avg_accuracy'] is not None else "No attempts yet"
        sc_txt = f"{sm['avg_score']}%" if sm['avg_score'] is not None else "No attempts yet"
        lines = [
            f"**Your Authorized Performance Snapshot ({first_name}, Semester {student.get('current_semester') or '—'}):**",
            f"• **Avg Score / Accuracy:** {sc_txt} score | {acc_txt} accuracy ({sm['total_attempts']} attempt(s))",
            f"• **Lectures Completed:** {sm['lectures_completed']} / {sm['total_lectures']} ({sm['lecture_completion_rate']}%)",
            f"• **ML Topic Mastery:** {len(analysis['strong_areas'])} Strong, {len(analysis['moderate_topics'])} Moderate, {len(analysis['weak_topics'])} Weak",
            f"• **Trend:** {analysis['trend_text']}",
        ]
        if latest_rep:
            lines.append(f"• **Latest PDF Report:** {latest_rep['title']} ({latest_rep['period_type']})")
        return "\n".join(lines), ["Explain my weak topics.", "What should I study today?"]

    # 5. Academic topic tutoring
    if any(k in q for k in ('help me understand', 'academic topic', 'explain concept', 'what topic')):
        subj_rows = db.fetch_all(
            """SELECT s.name FROM student_subjects ss
               JOIN subjects s ON s.id = ss.subject_id
               WHERE ss.student_id=%s AND ss.is_active=1""",
            (student_id,)
        )
        subj_list = ", ".join(s['name'] for s in subj_rows) or "your semester courses"
        return (
            f"I can explain core concepts from your enrolled subjects (**{subj_list}**).\n\n"
            "Try asking about a specific topic such as:\n"
            "• *\"Explain Linked Lists\"* or *\"Explain Dynamic Programming\"*\n"
            "• *\"Explain Backpropagation in Neural Networks\"*\n"
            "• *\"Explain DBMS Transactions & ACID\"*\n"
            "• *\"Explain Deadlocks or CPU Scheduling\"*\n"
            "• *\"Explain A* Search or TCP vs UDP\"*",
            ["Explain Backpropagation in Neural Networks", "Explain DBMS Transactions & ACID", "Explain Linked Lists"]
        )

    academic = _academic_topic_explainer(msg)
    if academic:
        return academic, ["Explain my weak topics.", "What should I study today?"]

    if any(k in q for k in ('unlock', 'lock', 'lecture')):
        return (
            "On **Personalised Learning**, each module assignment stays **locked** while the lecture is `NOT_STARTED` or `IN_PROGRESS`. "
            "Once your real watch progress reaches **90%+** (`COMPLETED`), the Flask backend automatically unlocks the assignment!",
            ["What should I study today?", "Explain my performance."]
        )

    if any(k in q for k in ('portfolio', 'qr', 'privacy')):
        return (
            "Your **Digital Portfolio** generates a unique, revocable QR code URL. Using **QR Sharing Controls**, you decide which sections "
            "(Profile, College, Academic, Goals, Skills, Projects, Certificates, Progress Summary, Shared Reports) are visible publicly — "
            "while your email, roll number, and raw IDs always stay strictly private.",
            ["Explain my performance.", "What improvements should I focus on?"]
        )

    # Helpful contextual default for authenticated students
    return (
        f"Hi **{first_name}**! I'm **NOVA**, connected to your authorized Semester {student.get('current_semester') or '—'} metrics "
        f"(*Built-in AI Knowledge Base + ML Insights*).\n\n"
        f"Currently your goal is `{sm['goal']}`, with **{sm['lectures_completed']}/{sm['total_lectures']} lectures** done and "
        f"**{len(analysis['weak_topics'])} weak topic(s)** flagged.\n"
        "Ask me about your weak topics, today's study tasks, performance charts, or any technical concept!",
        STUDENT_SUGGESTIONS[:4]
    )


def handle_nova_chat(student_id, raw_message, page_path='/'):
    clean_msg = sanitize_user_message(raw_message)
    page_ctx = detect_page_context(page_path)

    if student_id:
        student = db.fetch_one('SELECT id, full_name, current_semester FROM students WHERE id=%s', (student_id,))
        if not student:
            reply, followups = _public_visitor_reply(clean_msg, page_ctx)
            mode = 'PUBLIC_VISITOR'
        else:
            reply, followups = _student_authenticated_reply(student_id, student, clean_msg, page_ctx)
            save_student_nova_turn(student_id, clean_msg, reply, page_ctx)
            mode = 'STUDENT_AUTHENTICATED'
    else:
        reply, followups = _public_visitor_reply(clean_msg, page_ctx)
        mode = 'PUBLIC_VISITOR'

    return {
        'ok': True,
        'mode': mode,
        'page_context': page_ctx,
        'reply': reply,
        'followups': followups,
        'meta': service_metadata(),
    }
