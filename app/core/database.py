import logging
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.engine.url import make_url
from app.core.config import DB_URL, settings

logger = logging.getLogger(__name__)

url = make_url(DB_URL)

if url.get_backend_name().startswith("sqlite"):
    engine = create_engine(DB_URL, connect_args={"check_same_thread": False})
else:
    engine = create_engine(
        DB_URL,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_pre_ping=True,
        echo=False,
    )
    
    max_connections = settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW
    logger.info(
        f"Database connection pool configured: "
        f"pool_size={settings.DB_POOL_SIZE}, "
        f"max_overflow={settings.DB_MAX_OVERFLOW}, "
        f"max_total={max_connections} connections"
    )

def create_schema() -> None:
    if url.get_backend_name().startswith("sqlite"):
        twilio = """        CREATE TABLE IF NOT EXISTS twilio_call_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          patient_phone TEXT UNIQUE,
          patient_name TEXT,
          current_step INTEGER,
          responses TEXT,
          repeat_count INTEGER,
          fail_count INTEGER,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
        auto_schedule = """        CREATE TABLE IF NOT EXISTS auto_schedule_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          patient_phone TEXT NOT NULL,
          phone_digits TEXT NOT NULL UNIQUE,
          patient_name TEXT,
          patient_id INTEGER,
          slots_json TEXT,
          proposed_text TEXT,
          available_time DATETIME,
          last_call_sid TEXT,
          last_status TEXT,
          last_status_at DATETIME,
          last_outcome TEXT,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
        hets_table = """        CREATE TABLE IF NOT EXISTS hets_transactions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          mbi TEXT, first_name TEXT, last_name TEXT, dob DATE,
          raw_270 TEXT, raw_271 TEXT,
          pt_used REAL, ot_used REAL, part_b_active INTEGER,
          response_summary TEXT
        );
        """
        providers = """        CREATE TABLE IF NOT EXISTS provider_contacts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          plan_name TEXT, name TEXT, specialty TEXT,
          address TEXT, city TEXT, state TEXT, zip TEXT,
          phone TEXT, fax TEXT, source_url TEXT, source_note TEXT,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
        welcome_sessions = """        CREATE TABLE IF NOT EXISTS welcome_call_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          patient_id INTEGER,
          patient_phone TEXT NOT NULL,
          patient_name TEXT,
          patient_language TEXT,
          insurance_id TEXT,
          insurance_name TEXT,
          form_version TEXT DEFAULT 'v1',
          status TEXT DEFAULT 'pending',
          current_question TEXT,
          answered_fields TEXT DEFAULT '[]',
          answers TEXT DEFAULT '{}',
          pending_fields TEXT DEFAULT '[]',
          transcript TEXT DEFAULT '[]',
          claude_session TEXT,
          last_call_sid TEXT,
          last_call_status TEXT,
          last_call_error TEXT,
          call_attempts INTEGER DEFAULT 0,
          retry_after DATETIME,
          resume_required INTEGER DEFAULT 0,
          metadata_json TEXT DEFAULT '{}',
          completed_at DATETIME,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
        welcome_sessions_index = """        CREATE UNIQUE INDEX IF NOT EXISTS idx_welcome_call_sessions_phone_active
          ON welcome_call_sessions (patient_phone)
          WHERE status IN ('pending','in_progress','awaiting_resume');
        """
        welcome_attempts = """        CREATE TABLE IF NOT EXISTS welcome_call_attempts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          attempt_number INTEGER NOT NULL,
          twilio_sid TEXT,
          status TEXT,
          outcome TEXT,
          started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          ended_at DATETIME,
          duration_seconds INTEGER,
          disconnect_reason TEXT,
          payload TEXT,
          transcript TEXT,
          FOREIGN KEY(session_id) REFERENCES welcome_call_sessions(id) ON DELETE CASCADE
        );
        """
        welcome_attempts_session_index = """        CREATE INDEX IF NOT EXISTS idx_welcome_call_attempts_session
          ON welcome_call_attempts (session_id);
        """
        welcome_attempts_sid_index = """        CREATE UNIQUE INDEX IF NOT EXISTS idx_welcome_call_attempts_sid
          ON welcome_call_attempts (twilio_sid)
          WHERE twilio_sid IS NOT NULL;
        """
        agent_sessions = """        CREATE TABLE IF NOT EXISTS agent_chat_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_uuid TEXT NOT NULL UNIQUE,
          user_id TEXT NOT NULL,
          clinician_id INTEGER,
          user_type TEXT DEFAULT 'clinician',
          title TEXT DEFAULT 'New Chat',
          messages TEXT DEFAULT '[]',
          context_json TEXT DEFAULT '{}',
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
        agent_sessions_user_index = """        CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_user
          ON agent_chat_sessions (user_id, updated_at DESC);
        """
        agent_messages = """        CREATE TABLE IF NOT EXISTS agent_chat_messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          sender TEXT NOT NULL,
          content TEXT NOT NULL,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(session_id) REFERENCES agent_chat_sessions(id) ON DELETE CASCADE
        );
        """
        agent_messages_session_index = """        CREATE INDEX IF NOT EXISTS idx_agent_chat_messages_session
          ON agent_chat_messages (session_id, created_at ASC);
        """
        intake_tokens = """        CREATE TABLE IF NOT EXISTS intake_form_tokens (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          token TEXT NOT NULL UNIQUE,
          session_id INTEGER NOT NULL,
          patient_id INTEGER,
          patient_phone TEXT NOT NULL,
          patient_name TEXT,
          sent_by_user_id TEXT,
          sent_by_user_name TEXT,
          sent_by_user_phone TEXT,
          status TEXT DEFAULT 'pending',
          expires_at DATETIME NOT NULL,
          submitted_at DATETIME,
          created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(session_id) REFERENCES welcome_call_sessions(id) ON DELETE CASCADE
        );
        """
        intake_tokens_index = """        CREATE INDEX IF NOT EXISTS idx_intake_form_tokens_session
          ON intake_form_tokens (session_id);
        """
    else:
        twilio = """        CREATE TABLE IF NOT EXISTS twilio_call_sessions (
          id SERIAL PRIMARY KEY,
          patient_phone VARCHAR(30) UNIQUE,
          patient_name VARCHAR(100),
          current_step INTEGER,
          responses JSONB,
          repeat_count INTEGER,
          fail_count INTEGER,
          created_at TIMESTAMPTZ DEFAULT now()
        );
        """
        auto_schedule = """        CREATE TABLE IF NOT EXISTS auto_schedule_sessions (
          id SERIAL PRIMARY KEY,
          patient_phone VARCHAR(32) NOT NULL,
          phone_digits VARCHAR(32) NOT NULL UNIQUE,
          patient_name VARCHAR(200),
          patient_id INTEGER,
          slots_json TEXT,
          proposed_text TEXT,
          available_time TIMESTAMPTZ,
          last_call_sid VARCHAR(64),
          last_status VARCHAR(32),
          last_status_at TIMESTAMPTZ,
          last_outcome VARCHAR(64),
          created_at TIMESTAMPTZ DEFAULT now(),
          updated_at TIMESTAMPTZ DEFAULT now()
        );
        """
        hets_table = """        CREATE TABLE IF NOT EXISTS hets_transactions (
          id SERIAL PRIMARY KEY,
          created_at timestamptz DEFAULT now(),
          mbi varchar(20) NOT NULL,
          first_name varchar(100),
          last_name varchar(100),
          dob date,
          raw_270 text,
          raw_271 text,
          pt_used numeric,
          ot_used numeric,
          part_b_active boolean,
          response_summary jsonb
        );
        """
        providers = """        CREATE TABLE IF NOT EXISTS provider_contacts (
          id SERIAL PRIMARY KEY,
          plan_name varchar(120),
          name varchar(200),
          specialty varchar(120),
          address text,
          city varchar(120),
          state char(2),
          zip varchar(10),
          phone varchar(32),
          fax varchar(32),
          source_url text,
          source_note text,
          created_at timestamptz DEFAULT now()
        );
        """
        welcome_sessions = """        CREATE TABLE IF NOT EXISTS welcome_call_sessions (
          id SERIAL PRIMARY KEY,
          patient_id INTEGER,
          patient_phone VARCHAR(32) NOT NULL,
          patient_name VARCHAR(200),
          patient_language VARCHAR(10),
          insurance_id VARCHAR(64),
          insurance_name VARCHAR(200),
          form_version VARCHAR(32) DEFAULT 'v1',
          status VARCHAR(32) DEFAULT 'pending',
          current_question VARCHAR(64),
          answered_fields JSONB DEFAULT '[]'::jsonb NOT NULL,
          answers JSONB DEFAULT '{}'::jsonb NOT NULL,
          pending_fields JSONB DEFAULT '[]'::jsonb NOT NULL,
          transcript JSONB DEFAULT '[]'::jsonb NOT NULL,
          claude_session JSONB,
          last_call_sid VARCHAR(64),
          last_call_status VARCHAR(32),
          last_call_error TEXT,
          call_attempts INTEGER DEFAULT 0,
          retry_after TIMESTAMPTZ,
          resume_required BOOLEAN DEFAULT FALSE,
          metadata_json JSONB DEFAULT '{}'::jsonb NOT NULL,
          completed_at TIMESTAMPTZ,
          created_at TIMESTAMPTZ DEFAULT now(),
          updated_at TIMESTAMPTZ DEFAULT now()
        );
        """
        welcome_sessions_index = """        CREATE UNIQUE INDEX IF NOT EXISTS idx_welcome_call_sessions_phone_active
          ON welcome_call_sessions (patient_phone)
          WHERE status IN ('pending','in_progress','awaiting_resume');
        """
        welcome_attempts = """        CREATE TABLE IF NOT EXISTS welcome_call_attempts (
          id SERIAL PRIMARY KEY,
          session_id INTEGER NOT NULL REFERENCES welcome_call_sessions(id) ON DELETE CASCADE,
          attempt_number INTEGER NOT NULL,
          twilio_sid VARCHAR(64),
          status VARCHAR(32),
          outcome VARCHAR(32),
          started_at TIMESTAMPTZ DEFAULT now(),
          ended_at TIMESTAMPTZ,
          duration_seconds INTEGER,
          disconnect_reason TEXT,
          payload JSONB,
          transcript JSONB
        );
        """
        welcome_attempts_session_index = """        CREATE INDEX IF NOT EXISTS idx_welcome_call_attempts_session
          ON welcome_call_attempts (session_id);
        """
        welcome_attempts_sid_index = """        CREATE UNIQUE INDEX IF NOT EXISTS idx_welcome_call_attempts_sid
          ON welcome_call_attempts (twilio_sid)
          WHERE twilio_sid IS NOT NULL;
        """
        agent_sessions = """        CREATE TABLE IF NOT EXISTS agent_chat_sessions (
          id SERIAL PRIMARY KEY,
          session_uuid VARCHAR(64) NOT NULL UNIQUE,
          user_id VARCHAR(64) NOT NULL,
          clinician_id INTEGER,
          user_type VARCHAR(32) DEFAULT 'clinician',
          title VARCHAR(200) DEFAULT 'New Chat',
          messages JSONB DEFAULT '[]'::jsonb NOT NULL,
          context_json JSONB DEFAULT '{}'::jsonb NOT NULL,
          created_at TIMESTAMPTZ DEFAULT now(),
          updated_at TIMESTAMPTZ DEFAULT now()
        );
        """
        agent_sessions_user_index = """        CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_user
          ON agent_chat_sessions (user_id, updated_at DESC);
        """
        agent_messages = """        CREATE TABLE IF NOT EXISTS agent_chat_messages (
          id SERIAL PRIMARY KEY,
          session_id INTEGER NOT NULL REFERENCES agent_chat_sessions(id) ON DELETE CASCADE,
          sender VARCHAR(16) NOT NULL,
          content TEXT NOT NULL,
          created_at TIMESTAMPTZ DEFAULT now()
        );
        """
        agent_messages_session_index = """        CREATE INDEX IF NOT EXISTS idx_agent_chat_messages_session
          ON agent_chat_messages (session_id, created_at ASC);
        """
        intake_tokens = """        CREATE TABLE IF NOT EXISTS intake_form_tokens (
          id SERIAL PRIMARY KEY,
          token VARCHAR(64) NOT NULL UNIQUE,
          session_id INTEGER NOT NULL REFERENCES welcome_call_sessions(id) ON DELETE CASCADE,
          patient_id INTEGER,
          patient_phone VARCHAR(32) NOT NULL,
          patient_name VARCHAR(200),
          sent_by_user_id VARCHAR(64),
          sent_by_user_name VARCHAR(200),
          sent_by_user_phone VARCHAR(32),
          status VARCHAR(16) DEFAULT 'pending',
          expires_at TIMESTAMPTZ NOT NULL,
          submitted_at TIMESTAMPTZ,
          created_at TIMESTAMPTZ DEFAULT now()
        );
        """
        intake_tokens_index = """        CREATE INDEX IF NOT EXISTS idx_intake_form_tokens_session
          ON intake_form_tokens (session_id);
        """
    try:
        with engine.begin() as conn:
            conn.execute(text(twilio))
            conn.execute(text(auto_schedule))
            conn.execute(text(hets_table))
            conn.execute(text(providers))
            conn.execute(text(welcome_sessions))
            conn.execute(text(welcome_sessions_index))
            conn.execute(text(welcome_attempts))
            conn.execute(text(welcome_attempts_session_index))
            conn.execute(text(welcome_attempts_sid_index))
            conn.execute(text(agent_sessions))
            conn.execute(text(agent_sessions_user_index))
            conn.execute(text(agent_messages))
            conn.execute(text(agent_messages_session_index))
            conn.execute(text(intake_tokens))
            conn.execute(text(intake_tokens_index))
        logger.info("Database schema created/verified successfully")
    except OperationalError as e:
        logger.warning(
            f"Failed to connect to database during schema creation: {e}. "
            "The application will continue to start, but database operations may fail. "
            "Please check your database connection settings."
        )
    except Exception as e:
        logger.error(
            f"Unexpected error during schema creation: {e}. "
            "The application will continue to start, but database operations may fail."
        )
