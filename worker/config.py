import os


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    value = env(name)
    return int(value) if value else default


DATABASE_URL = env("DATABASE_URL")

JSEARCH_API_KEY = env("JSEARCH_API_KEY")
JSEARCH_MAX_CALLS_PER_RUN = env_int("JSEARCH_MAX_CALLS_PER_RUN", 1)
ADZUNA_APP_ID = env("ADZUNA_APP_ID")
ADZUNA_APP_KEY = env("ADZUNA_APP_KEY")
ADZUNA_COUNTRY = env("ADZUNA_COUNTRY", "in")
JOOBLE_API_KEY = env("JOOBLE_API_KEY")
JOOBLE_PAGES = env_int("JOOBLE_PAGES", 3)
JOB_COUNTRY = env("JOB_COUNTRY", "in")

GEMINI_API_KEY = env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-2.5-flash")
GROQ_API_KEY = env("GROQ_API_KEY")
GROQ_MODEL = env("GROQ_MODEL", "llama-3.3-70b-versatile")
LLM_MIN_INTERVAL_SEC = float(env("LLM_MIN_INTERVAL_SEC", "7"))
LLM_MAX_JOBS_PER_RUN = env_int("LLM_MAX_JOBS_PER_RUN", 10)

MAX_JOB_AGE_HOURS = env_int("MAX_JOB_AGE_HOURS", 72)
MIN_SIMILARITY = float(env("MIN_SIMILARITY", "0.35"))
MAX_QUERIES_PER_RUN = env_int("MAX_QUERIES_PER_RUN", 3)

TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = env("TELEGRAM_CHAT_ID")

SMTP_HOST = env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = env_int("SMTP_PORT", 587)
SMTP_USER = env("SMTP_USER")
SMTP_PASSWORD = env("SMTP_PASSWORD")
EMAIL_TO = env("EMAIL_TO") or SMTP_USER

DASHBOARD_URL = env("DASHBOARD_URL").rstrip("/")
