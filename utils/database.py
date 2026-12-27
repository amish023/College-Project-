"""Robust parameterized MySQL data access layer using PyMySQL."""
from contextlib import contextmanager
import pymysql
import pymysql.cursors
from flask import has_app_context, current_app
from config import Config



@contextmanager
def connection():
    if has_app_context():
        cfg = current_app.config
    else:
        cfg = Config.__dict__

    db_name = (
        cfg.get('MYSQL_DB')
        or cfg.get('MYSQL_DATABASE')
        or 'personalised_learning'
    )

    host = cfg.get('MYSQL_HOST', '127.0.0.1')
    is_remote = host not in ('127.0.0.1', 'localhost')

    conn = pymysql.connect(
        host=host,
        port=int(cfg.get('MYSQL_PORT', 3306)),
        user=cfg.get('MYSQL_USER', 'root'),
        password=cfg.get('MYSQL_PASSWORD', ''),
        database=db_name,
        cursorclass=pymysql.cursors.DictCursor,
        charset='utf8mb4',
        autocommit=False,
        ssl_ca=cfg.get('MYSQL_SSL_CA') if is_remote else None,
        ssl_verify_cert=cfg.get('MYSQL_SSL_VERIFY_CERT', True) if is_remote else False,
        ssl_verify_identity=cfg.get('MYSQL_SSL_VERIFY_IDENTITY', True) if is_remote else False
    )

    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def fetch_one(sql, params=()):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()


def fetch_all(sql, params=()):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def execute(sql, params=()):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.lastrowid


def ensure_portfolio_schema():
    """Applies additive tables idempotently from migrations/*.sql."""
    from pathlib import Path
    mig_dir = Path(__file__).resolve().parent.parent / 'migrations'
    for fname in ('add_portfolio_advisor_reports.sql', 'add_nova_chatbot.sql'):
        mig_path = mig_dir / fname
        if not mig_path.exists():
            continue
        raw_sql = mig_path.read_text(encoding='utf-8')
        statements = [
            s.strip() for s in raw_sql.split(';')
            if s.strip() and not all(line.strip().startswith('--') for line in s.strip().splitlines())
        ]
        with connection() as conn:
            with conn.cursor() as cur:
                for stmt in statements:
                    cur.execute(stmt)
