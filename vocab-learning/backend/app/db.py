import os
from datetime import datetime, timezone
from uuid import uuid4
from dotenv import load_dotenv
from sqlalchemy import create_engine, event, ForeignKey, JSON, String, Text, Integer, DateTime, Float, UniqueConstraint, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

load_dotenv()
DEMO = os.getenv('DEMO_MODE','false').lower() == 'true'
if DEMO and (os.getenv('VERCEL') or os.getenv('APP_ENV') == 'production'):
    raise RuntimeError('Demo mode is local only')
URL = os.getenv('DATABASE_URL', 'sqlite:///./vocab.sqlite3' if DEMO else '')
if not URL or (not DEMO and URL.startswith('sqlite')):
    raise RuntimeError('Production requires PostgreSQL DATABASE_URL')
if URL.startswith('postgres://'): URL = URL.replace('postgres://','postgresql+psycopg://',1)
if URL.startswith('postgresql://'): URL = URL.replace('postgresql://','postgresql+psycopg://',1)
SQLITE = URL.startswith('sqlite')
engine = create_engine(URL, **({'connect_args': {'check_same_thread':False}} if SQLITE else {'poolclass':NullPool,'connect_args':{'prepare_threshold':None}}))
if SQLITE:
    @event.listens_for(engine,'connect')
    def fk_on(conn, _): conn.execute('PRAGMA foreign_keys=ON')
else:
    engine = engine.execution_options(schema_translate_map={None:'vocab_app'})
Session = sessionmaker(bind=engine, expire_on_commit=False)
class Base(DeclarativeBase): pass

def uid(): return str(uuid4())
def now(): return datetime.now(timezone.utc)
class Set(Base):
    __tablename__='vocabulary_sets'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    user_id:Mapped[str]=mapped_column(String(36),index=True)
    title:Mapped[str]=mapped_column(String(255))
    description:Mapped[str|None]=mapped_column(Text,nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)
class Document(Base):
    __tablename__='source_documents'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    set_id:Mapped[str]=mapped_column(ForeignKey('vocabulary_sets.id',ondelete='CASCADE'),index=True)
    file_name:Mapped[str]=mapped_column(String(255))
    storage_path:Mapped[str]=mapped_column(Text)
    status:Mapped[str]=mapped_column(String(20),default='processing')
    extracted_data:Mapped[list|None]=mapped_column(JSON,nullable=True)
    error_message:Mapped[str|None]=mapped_column(Text,nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)
class Word(Base):
    __tablename__='vocabularies'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    set_id:Mapped[str]=mapped_column(ForeignKey('vocabulary_sets.id',ondelete='CASCADE'),index=True)
    source_document_id:Mapped[str|None]=mapped_column(ForeignKey('source_documents.id',ondelete='SET NULL'),nullable=True)
    word:Mapped[str]=mapped_column(String(255))
    meaning_vi:Mapped[str]=mapped_column(Text)
    part_of_speech:Mapped[str|None]=mapped_column(String(50),nullable=True)
    ipa:Mapped[str|None]=mapped_column(String(255),nullable=True)
    example:Mapped[str|None]=mapped_column(Text,nullable=True)
    example_source:Mapped[dict|None]=mapped_column(JSON,nullable=True)
    note:Mapped[str|None]=mapped_column(Text,nullable=True)
    accepted_answers:Mapped[list]=mapped_column(JSON,default=list)
    position:Mapped[int]=mapped_column(Integer,default=0)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class Progress(Base):
    __tablename__='flashcard_progress'
    __table_args__=(UniqueConstraint('user_id','vocabulary_id','direction'),)
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    user_id:Mapped[str]=mapped_column(String(36),index=True)
    vocabulary_id:Mapped[str]=mapped_column(ForeignKey('vocabularies.id',ondelete='CASCADE'),index=True)
    direction:Mapped[str]=mapped_column(String(10))
    status:Mapped[str]=mapped_column(String(10))
    last_reviewed_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)
class Quiz(Base):
    __tablename__='quiz_sessions'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    user_id:Mapped[str]=mapped_column(String(36),index=True)
    set_id:Mapped[str|None]=mapped_column(ForeignKey('vocabulary_sets.id',ondelete='SET NULL'),nullable=True,index=True)
    set_title_snapshot:Mapped[str]=mapped_column(String(255))
    config:Mapped[dict]=mapped_column(JSON)
    questions_snapshot:Mapped[list]=mapped_column(JSON)
    status:Mapped[str]=mapped_column(String(20),default='in_progress')
    score:Mapped[float|None]=mapped_column(Float,nullable=True)
    correct_count:Mapped[int|None]=mapped_column(Integer,nullable=True)
    started_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    submitted_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
class Answer(Base):
    __tablename__='quiz_answers'
    __table_args__=(UniqueConstraint('session_id','question_id'),)
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    session_id:Mapped[str]=mapped_column(ForeignKey('quiz_sessions.id',ondelete='CASCADE'),index=True)
    question_id:Mapped[str]=mapped_column(String(36))
    user_answer:Mapped[object]=mapped_column(JSON,nullable=True)
    is_correct:Mapped[bool]
    earned_points:Mapped[float]
class ImportUsage(Base):
    __tablename__='import_usage'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=uid)
    user_id:Mapped[str]=mapped_column(String(36),index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,index=True)

def init_db():
    if not SQLITE:
        with engine.begin() as c:
            c.exec_driver_sql('CREATE SCHEMA IF NOT EXISTS vocab_app')
            c.exec_driver_sql('REVOKE ALL ON SCHEMA vocab_app FROM PUBLIC')
    Base.metadata.create_all(engine)
    migrate_example_source()

def migrate_example_source():
    schema=None if SQLITE else 'vocab_app'
    if 'example_source' not in {c['name'] for c in inspect(engine).get_columns('vocabularies',schema=schema)}:
        table='vocabularies' if SQLITE else 'vocab_app.vocabularies'
        with engine.begin() as c:
            c.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN example_source JSON')

def get_db():
    with Session() as db: yield db

def dump(obj):
    return {c.key:getattr(obj,c.key) for c in obj.__table__.columns}
