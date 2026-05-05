
import os
import json
import sqlite3
import asyncio
from psycopg2 import pool
from datetime import datetime
from helpers import logger, config
from typing import List
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy import text
from contextlib import asynccontextmanager
import aiosqlite

conn_params = {
    "host": config.get('POSTGRES_HOST'),
    "database": config.get('POSTGRES_DATABASE'),
    "user": config.get('POSTGRES_USER'),
    "password": config.get('POSTGRES_PASSWORD'),
    "port": str(config.get('POSTGRES_PORT'))
}
connection_pool = None
async_engine = None
AsyncSessionLocal = None
Base = declarative_base()
_async_sqlite_connections = {}
class SQLiteConnectionPool:
    def __init__(self, max_connections=10):
        self.max_connections = max_connections
        self._pool = {}
        self._semaphore = asyncio.Semaphore(max_connections)
    @asynccontextmanager
    async def get_connection(self, hospital_id):
        async with self._semaphore:
            if hospital_id not in self._pool:
                conn = await aiosqlite.connect(get_sqlite_db_path(hospital_id))
                await conn.execute("PRAGMA journal_mode=WAL;")
                self._pool[hospital_id] = conn
            yield self._pool[hospital_id]
sqlite_pool = SQLiteConnectionPool()
async def init_async_db():
    global async_engine, AsyncSessionLocal
    user = config.get('POSTGRES_USER')
    password = config.get('POSTGRES_PASSWORD')
    host = config.get('POSTGRES_HOST')
    port = config.get('POSTGRES_PORT')
    dbname = config.get('POSTGRES_DATABASE')
    async_db_url = f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{dbname}"
    async_engine = create_async_engine(async_db_url, pool_size=10, max_overflow=20, pool_pre_ping=True, echo=False)
    AsyncSessionLocal = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
async def get_async_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception: 
            await session.rollback()
            raise
        finally: await session.close()
def get_sqlite_db_path(hospital_id: int) -> str:
    sqlite_dir = "hospital_queues"
    if not os.path.exists(sqlite_dir):
        os.makedirs(sqlite_dir)
    return os.path.join(sqlite_dir, f"hospital_{hospital_id}.db")
def setup_hospital_sqlite_db(hospital_id: int, hospital_name: str, doctors: List[int]):
    db_path = get_sqlite_db_path(hospital_id)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS queue_active (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hospital_id INTEGER,
            doctor_id INTEGER,
            room_number INTEGER,
            user_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_queue_lookup 
        ON queue_active(hospital_id, doctor_id, room_number, created_at)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS room_status (
            hospital_id INTEGER,
            doctor_id INTEGER,
            room_number INTEGER,
            is_active BOOLEAN DEFAULT 1,
            reason TEXT DEFAULT '',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (hospital_id, doctor_id, room_number)
        )
    """)
    for doctor_id in doctors:
        for room_number in range(1, 6):
            cursor.execute("""
                INSERT OR IGNORE INTO room_status (hospital_id, doctor_id, room_number, is_active, reason)
                VALUES (?, ?, ?, ?, ?)
            """, (hospital_id, doctor_id, room_number, True, ""))
    conn.commit()
    conn.close()
    logger.log(f"SQLite базу даних для лікарні {hospital_name} (ID: {hospital_id}) створено з WAL режимом", "INFO")
def get_hospital_queue_connection(hospital_id: int):
    db_path = get_sqlite_db_path(hospital_id)
    if not os.path.exists(db_path): 
        logger.log(f"База даних для лікарні ID {hospital_id} не знайдена", "ERROR")
        return None
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn
async def get_async_sqlite_connection(hospital_id: int):
    db_path = get_sqlite_db_path(hospital_id)
    if not os.path.exists(db_path): 
        logger.log(f"База даних для лікарні ID {hospital_id} не знайдена", "ERROR")
        return None
    if hospital_id not in _async_sqlite_connections:
        conn = await aiosqlite.connect(db_path)
        await conn.execute("PRAGMA journal_mode=WAL;")
        _async_sqlite_connections[hospital_id] = conn
    return _async_sqlite_connections[hospital_id]
async def close_async_sqlite_connections():
    for conn in _async_sqlite_connections.values():
        await conn.close()
    _async_sqlite_connections.clear()

class PostgreSQLDB:
    def __init__(self, conn):
        self.conn = conn
    def setup_tables(self):
        cursor = self.conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS Hospitals (
                id SERIAL PRIMARY KEY, 
                name VARCHAR UNIQUE, 
                address VARCHAR, 
                metadata JSONB
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS Accounts (
                id SERIAL PRIMARY KEY, 
                username VARCHAR UNIQUE, 
                email VARCHAR UNIQUE, 
                password_hash VARCHAR, 
                role VARCHAR, 
                hospital_id INT REFERENCES Hospitals(id) ON DELETE SET NULL,
                position VARCHAR,
                hired_at VARCHAR,
                fired_at VARCHAR,
                created_at VARCHAR
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS patients (
                id SERIAL PRIMARY KEY, 
                account_id INT REFERENCES Accounts(id) ON DELETE CASCADE, 
                medical_history JSONB DEFAULT '[]'
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS salt_table (
                id SERIAL PRIMARY KEY, 
                salt BYTEA
            );
        """)
        self.conn.commit()
        cursor.close()
        logger.log("Перевірка та ініціалізація базових таблиць завершена.", "INFO")
    async def setup_tables_async(self):
        async with async_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)