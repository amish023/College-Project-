"""Student Profile, Secure Avatar Processing, Completion Scoring, QR Generation & Token Security."""
import hashlib
import io
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse

from itsdangerous import URLSafeSerializer, BadSignature
from PIL import Image, ImageOps
import qrcode
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdf_canvas

from config import Config
from utils import database as db

BASE_DIR = Path(__file__).resolve().parent.parent
AVATAR_UPLOAD_DIR = BASE_DIR / 'instance' / 'uploads' / 'avatars'
REPORT_STORAGE_DIR = BASE_DIR / 'instance' / 'reports'

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP'}
MAX_AVATAR_BYTES = 3 * 1024 * 1024  # 3 MB

ANIMATED_AVATARS = [
    {
        'id': 'nova-scholar',
        'name': 'Nova Scholar',
        'tagline': 'Orbiting Neural Halo',
        'primary': '#38BDF8',
        'secondary': '#8B5CF6',
        'accent': '#A855F7',
        'hair': '#1E293B',
        'skin': '#F1C27D',
        'visor': '#38BDF8'
    },
    {
        'id': 'cyber-sage',
        'name': 'Cyber Sage',
        'tagline': 'Electric Cyan Analyst',
        'primary': '#06B6D4',
        'secondary': '#2563EB',
        'accent': '#38BDF8',
        'hair': '#0F172A',
        'skin': '#E0AC69',
        'visor': '#22D3EE'
    },
    {
        'id': 'quantum-coder',
        'name': 'Quantum Coder',
        'tagline': 'Violet Matrix Thinker',
        'primary': '#8B5CF6',
        'secondary': '#EC4899',
        'accent': '#C084FC',
        'hair': '#312E81',
        'skin': '#C68642',
        'visor': '#C084FC'
    },
    {
        'id': 'iris-researcher',
        'name': 'Iris Researcher',
        'tagline': 'Emerald ML Pioneer',
        'primary': '#10B981',
        'secondary': '#38BDF8',
        'accent': '#34D399',
        'hair': '#1E1B4B',
        'skin': '#F5CBA7',
        'visor': '#34D399'
    },
    {
        'id': 'aurora-architect',
        'name': 'Aurora Architect',
        'tagline': 'Indigo Systems Builder',
        'primary': '#6366F1',
        'secondary': '#38BDF8',
        'accent': '#818CF8',
        'hair': '#334155',
        'skin': '#8D5524',
        'visor': '#60A5FA'
    },
    {
        'id': 'pulse-analyst',
        'name': 'Pulse Analyst',
        'tagline': 'Amber Precision Strategist',
        'primary': '#F59E0B',
        'secondary': '#8B5CF6',
        'accent': '#FBBF24',
        'hair': '#0F172A',
        'skin': '#FFDBAC',
        'visor': '#FBBF24'
    }
]

AVATAR_MAP = {a['id']: a for a in ANIMATED_AVATARS}

# Lightweight in-memory rate limiter for public token endpoints
_RATE_BUCKETS = defaultdict(deque)


def check_rate_limit(key, max_requests=40, window_seconds=60):
    now = time.time()
    q = _RATE_BUCKETS[key]
    while q and q[0] < now - window_seconds:
        q.popleft()
    if len(q) >= max_requests:
        return False
    q.append(now)
    return True


def _serializer():
    return URLSafeSerializer(Config.SECRET_KEY, salt='pl-share-token-v1')


def generate_share_token():
    return secrets.token_urlsafe(24)


def hash_token(raw_token):
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def encrypt_token(raw_token):
    return _serializer().dumps(raw_token)


def decrypt_token(ciphertext):
    if not ciphertext:
        return None
    try:
        return _serializer().loads(ciphertext)
    except BadSignature:
        return None


def safe_external_url(raw_url):
    if not raw_url:
        return None
    val = raw_url.strip()
    if not val:
        return None
    parsed = urlparse(val)
    if parsed.scheme in ('http', 'https') and parsed.netloc:
        return val[:255]
    return None


def save_avatar_upload(file_storage, crop_params=None):
    """
    Validates uploaded image using Pillow (JPEG/PNG/WEBP only, <=3MB),
    strips EXIF/executables, applies optional normalized pan/zoom crop,
    and saves a sanitized circular-ready WebP file in instance/uploads/avatars/.
    """
    AVATAR_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    raw_bytes = file_storage.read(MAX_AVATAR_BYTES + 1)
    if not raw_bytes:
        raise ValueError('Uploaded file is empty.')
    if len(raw_bytes) > MAX_AVATAR_BYTES:
        raise ValueError('Image file exceeds maximum 3 MB size limit.')

    try:
        probe = Image.open(io.BytesIO(raw_bytes))
        probe.verify()
        if probe.format not in ALLOWED_IMAGE_FORMATS:
            raise ValueError('Only JPEG, PNG, and WebP images are permitted.')
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img).convert('RGB')
    except ValueError:
        raise
    except Exception:
        raise ValueError('Invalid or corrupted image file.')

    w, h = img.size
    if w < 48 or h < 48:
        raise ValueError('Image resolution is too small (minimum 48x48 pixels).')

    # Apply zoom & offset crop centered in square frame
    zoom = 1.0
    offset_x = 0.0  # -0.5 to 0.5
    offset_y = 0.0
    if isinstance(crop_params, dict):
        try:
            zoom = min(2.5, max(1.0, float(crop_params.get('zoom', 1.0))))
            offset_x = min(0.4, max(-0.4, float(crop_params.get('x', 0.0))))
            offset_y = min(0.4, max(-0.4, float(crop_params.get('y', 0.0))))
        except (TypeError, ValueError):
            zoom, offset_x, offset_y = 1.0, 0.0, 0.0

    side = min(w, h) / zoom
    cx = (w / 2.0) - (offset_x * side)
    cy = (h / 2.0) - (offset_y * side)
    left = max(0.0, min(w - side, cx - side / 2.0))
    top = max(0.0, min(h - side, cy - side / 2.0))

    cropped = img.crop((int(left), int(top), int(left + side), int(top + side)))
    resized = cropped.resize((400, 400), Image.Resampling.LANCZOS)

    filename = f'avatar_{uuid.uuid4().hex}.webp'
    dest = AVATAR_UPLOAD_DIR / filename
    resized.save(dest, format='WEBP', quality=88)
    return filename


def remove_avatar_file(filename):
    if not filename:
        return
    # Prevent path traversal
    safe_name = os.path.basename(filename)
    path = AVATAR_UPLOAD_DIR / safe_name
    if path.exists() and path.is_file():
        try:
            path.unlink()
        except OSError:
            pass


def compute_profile_completion(student, profile, pref):
    """Computes weighted profile completion across 5 structured pillars."""
    basic_done = bool(
        (student.get('full_name') or '').strip()
        and (profile.get('headline') or '').strip()
        and (profile.get('short_bio') or '').strip()
    )
    academic_done = bool(
        student.get('current_semester')
        and (profile.get('college_name') or '').strip()
        and (profile.get('department') or '').strip()
        and (profile.get('degree_course') or '').strip()
    )
    skills_done = bool(
        (profile.get('technical_skills') or '').strip()
        or (profile.get('programming_languages') or '').strip()
        or (profile.get('frameworks_tools') or '').strip()
    )
    goals_done = bool(
        pref and (pref.get('learning_goal') or '').strip() and pref.get('target_date')
    )
    links_or_projects_done = bool(
        (profile.get('projects_achievements') or '').strip()
        or (profile.get('github_url') or '').strip()
        or (profile.get('linkedin_url') or '').strip()
        or (profile.get('portfolio_url') or '').strip()
    )

    sections = [
        {'key': 'basic', 'label': 'Basic Information', 'completed': basic_done, 'weight': 25},
        {'key': 'academic', 'label': 'Academic Information', 'completed': academic_done, 'weight': 25},
        {'key': 'skills', 'label': 'Technical Skills', 'completed': skills_done, 'weight': 20},
        {'key': 'goals', 'label': 'Learning Goals', 'completed': goals_done, 'weight': 15},
        {'key': 'links', 'label': 'Projects & Professional Links', 'completed': links_or_projects_done, 'weight': 15},
    ]
    pct = sum(s['weight'] for s in sections if s['completed'])
    return round(float(pct), 1), sections


def get_or_create_profile(student_id):
    row = db.fetch_one('SELECT * FROM student_profiles WHERE student_id=%s', (student_id,))
    if not row:
        db.execute(
            "INSERT IGNORE INTO student_profiles (student_id, avatar_mode, animated_avatar_id) VALUES (%s, 'INITIALS', 'nova-scholar')",
            (student_id,)
        )
        row = db.fetch_one('SELECT * FROM student_profiles WHERE student_id=%s', (student_id,))
    return row


def compute_student_badges(student_id, profile, completion_pct, lecture_count, attempt_stats, strong_count):
    """Computes achievement badges purely from real student milestones."""
    badges = []
    if completion_pct >= 80:
        badges.append({'title': 'Digital Identity Builder', 'desc': 'Profile >= 80% complete', 'icon': 'bi-person-badge-fill', 'color': '#38BDF8'})
    if lecture_count >= 1:
        badges.append({'title': 'Active Video Learner', 'desc': f'{lecture_count} lecture(s) verified', 'icon': 'bi-play-circle-fill', 'color': '#10B981'})
    if (attempt_stats.get('total_attempts') or 0) >= 1:
        badges.append({'title': 'Assessment Explorer', 'desc': f'{attempt_stats.get("total_attempts")} quiz attempt(s) logged', 'icon': 'bi-check2-circle', 'color': '#8B5CF6'})
    if float(attempt_stats.get('avg_accuracy') or 0) >= 75.0 and (attempt_stats.get('total_attempts') or 0) >= 1:
        badges.append({'title': 'Precision Scholar', 'desc': 'Average accuracy >= 75%', 'icon': 'bi-bullseye', 'color': '#F59E0B'})
    if strong_count >= 1:
        badges.append({'title': 'Topic Master', 'desc': f'{strong_count} topic(s) rated STRONG by ML', 'icon': 'bi-trophy-fill', 'color': '#38BDF8'})
    if (profile.get('projects_achievements') or '').strip():
        badges.append({'title': 'Project Achiever', 'desc': 'Showcased academic projects', 'icon': 'bi-rocket-takeoff-fill', 'color': '#A855F7'})
    return badges


def ensure_portfolio_share(student_id):
    row = db.fetch_one('SELECT * FROM portfolio_shares WHERE student_id=%s', (student_id,))
    if not row:
        raw = generate_share_token()
        db.execute(
            """INSERT INTO portfolio_shares (student_id, token_hash, token_encrypted, is_active)
               VALUES (%s, %s, %s, 1)""",
            (student_id, hash_token(raw), encrypt_token(raw))
        )
        row = db.fetch_one('SELECT * FROM portfolio_shares WHERE student_id=%s', (student_id,))
    return row


def regenerate_portfolio_share(student_id):
    raw = generate_share_token()
    existing = db.fetch_one('SELECT id FROM portfolio_shares WHERE student_id=%s', (student_id,))
    if existing:
        db.execute(
            """UPDATE portfolio_shares
               SET token_hash=%s, token_encrypted=%s, is_active=1, revoked_at=NULL
               WHERE student_id=%s""",
            (hash_token(raw), encrypt_token(raw), student_id)
        )
    else:
        db.execute(
            """INSERT INTO portfolio_shares (student_id, token_hash, token_encrypted, is_active)
               VALUES (%s, %s, %s, 1)""",
            (student_id, hash_token(raw), encrypt_token(raw))
        )
    return raw


def generate_qr_png_bytes(url):
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color='#080D1B', back_color='#FFFFFF').convert('RGB')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf.getvalue()


def generate_qr_pdf_bytes(url, student_name, headline='Digital Student Learning Portfolio'):
    png_bytes = generate_qr_png_bytes(url)
    buf = io.BytesIO()
    c = pdf_canvas.Canvas(buf, pagesize=A4)
    w, h = A4

    # Dark navy futuristic header band
    c.setFillColor(HexColor('#080D1B'))
    c.rect(0, h - 180, w, 180, fill=1, stroke=0)

    c.setFillColor(HexColor('#38BDF8'))
    c.setFont('Helvetica-Bold', 12)
    c.drawCentredString(w / 2.0, h - 55, 'PERSONALISED LEARNING — DIGITAL PORTFOLIO PASS')

    c.setFillColor(HexColor('#F8FAFC'))
    c.setFont('Helvetica-Bold', 24)
    c.drawCentredString(w / 2.0, h - 95, student_name[:48])

    c.setFillColor(HexColor('#94A3B8'))
    c.setFont('Helvetica', 12)
    c.drawCentredString(w / 2.0, h - 122, (headline or 'AI-Based Personalized Learning Portfolio')[:72])

    # QR Code Frame
    qr_size = 240
    qr_x = (w - qr_size) / 2.0
    qr_y = h - 480
    c.setStrokeColor(HexColor('#253653'))
    c.setLineWidth(2)
    c.roundRect(qr_x - 20, qr_y - 20, qr_size + 40, qr_size + 40, 16, stroke=1, fill=0)

    img_reader = ImageReader(io.BytesIO(png_bytes))
    c.drawImage(img_reader, qr_x, qr_y, width=qr_size, height=qr_size)

    c.setFillColor(HexColor('#0F172A'))
    c.setFont('Helvetica-Bold', 13)
    c.drawCentredString(w / 2.0, qr_y - 55, 'Scan QR Code to View Verified Academic Progress')

    c.setFillColor(HexColor('#475569'))
    c.setFont('Helvetica', 9)
    c.drawCentredString(w / 2.0, qr_y - 78, url[:95])

    c.setFillColor(HexColor('#94A3B8'))
    c.setFont('Helvetica', 8)
    c.drawCentredString(w / 2.0, 42, 'Personalised Learning • Only explicitly approved student sections are publicly displayed.')

    c.showPage()
    c.save()
    buf.seek(0)
    return buf.getvalue()
