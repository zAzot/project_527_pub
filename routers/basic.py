from fastapi import FastAPI, APIRouter, Request, Depends, status, HTTPException, Form, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import asyncio
import json
import sqlite3
import socket
import os
import shutil
from contextlib import asynccontextmanager
from jose import JWTError, jwt
from psycopg2 import pool
from helpers import logger, config, create_access_token, verify_password, SECRET_KEY, ALGORITHM, ph, executor
from database import connection_pool, get_hospital_queue_connection, setup_hospital_sqlite_db, PostgreSQLDB, conn_params, get_sqlite_db_path, init_async_db, close_async_sqlite_connections, AsyncSessionLocal
from models import (
    UserCreate, AdminCreate, HospitalAddRequest, HospitalRemoveRequest,
    StaffAddRequest, StaffUpdateRequest, StaffRemoveRequest, QueueAddRequest,
    QueueRemoveRequest, RoomStatusUpdateRequest, AdminRoomStatusUpdateRequest,
    StaffCompleteRequest, HospitalResponse, AdminDeleteRequest, UserLogin,
    UserResponse, Token, TokenData, TaskResponse, ReportRequest, AccountORM,
    AccountDeleteRequest, UsernameUpdateRequest, PasswordUpdateRequest,
    EmailUpdateRequest
)
from routers.admin import AdminRouter
from routers.staff import StaffRouter
from routers.user import UserRouter
from alembic_manager import check_and_run_migrations
from sqlalchemy import select
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)
migration_in_progress = False
class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, List] = {}
        self._loop = None
    def set_loop(self, loop):
        self._loop = loop
    async def connect(self, websocket, hospital_id: int, doctor_id: int):
        await websocket.accept()
        key = f"{hospital_id}_{doctor_id}"
        if key not in self.active_connections:
            self.active_connections[key] = []
        self.active_connections[key].append(websocket)
        logger.log(f"WebSocket підключено до черги лікарні {hospital_id}, лікаря {doctor_id}", "INFO")
    def disconnect(self, websocket, hospital_id: int, doctor_id: int):
        key = f"{hospital_id}_{doctor_id}"
        if key in self.active_connections:
            self.active_connections[key].remove(websocket)
            logger.log(f"WebSocket відключено від черги лікарні {hospital_id}, лікаря {doctor_id}", "INFO")
    async def broadcast_queue_update(self, hospital_id: int, doctor_id: int, message: dict):
        key = f"{hospital_id}_{doctor_id}"
        if key in self.active_connections:
            for connection in self.active_connections[key]:
                try:
                    await connection.send_json(message)
                except:
                    pass
            logger.log(f"Оновлення черги надіслано {len(self.active_connections[key])} клієнтам", "INFO")
    def broadcast_sync(self, hospital_id: int, doctor_id: int, message: dict):
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast_queue_update(hospital_id, doctor_id, message),
                self._loop
            )
        else:
            logger.log(f"WebSocket сповіщення недоступне (немає event loop)", "WARN")

manager = ConnectionManager()

class TEMP_FOR_TEST:
    def __init__(self, app):
        self.router = APIRouter()
        self.router.add_api_route("/test/clear-all-tables", self.clear_all_tables, methods=["POST"])
        app.include_router(self.router)
        logger.log("TEMP_FOR_TEST ініціалізовано: додано незахищений ендпоінт /test/clear-all-tables", "INFO")
    def clear_all_tables(self):
        logger.log("ОТРИМАНО ЗАПИТ НА ОЧИЩЕННЯ ВСІХ ТАБЛИЦЬ", "WARN")
        conn = None
        try:
            conn = connection_pool.getconn()
            with conn.cursor() as cursor:
                cursor.execute("TRUNCATE TABLE Hospitals RESTART IDENTITY CASCADE;")
                logger.log("Таблицю Hospitals очищено", "INFO")
                cursor.execute("TRUNCATE TABLE Accounts RESTART IDENTITY CASCADE;")
                logger.log("Таблицю Accounts очищено", "INFO")
                cursor.execute("TRUNCATE TABLE salt_table RESTART IDENTITY CASCADE;")
                logger.log("Таблицю salt_table очищено", "INFO")
                cursor.execute("TRUNCATE TABLE patients RESTART IDENTITY CASCADE;")
                logger.log("Таблицю patients очищено", "INFO")
                conn.commit()
            sqlite_dir = "hospital_queues"
            if os.path.exists(sqlite_dir):
                for filename in os.listdir(sqlite_dir):
                    if filename.endswith(".db"): os.remove(os.path.join(sqlite_dir, filename))
                logger.log("Всі SQLite файли черг видалено", "INFO")
            logger.log("ВСІ ТАБЛИЦІ УСПІШНО ОЧИЩЕНО", "WARN")
            return {"message": "All tables cleared successfully"}
        except Exception as e:
            conn.rollback()
            logger.log(f"Помилка при очищенні таблиць: {str(e)}", "ERROR")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error clearing tables: {str(e)}")
        finally:
            if conn: connection_pool.putconn(conn)

def get_current_user_optional(token: str = Depends(oauth2_scheme)):
    if token is None:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        role: str = payload.get("role")
        if email is None or role is None:
            return None
        token_data = TokenData(email=email, role=role)
    except JWTError:
        return None
    conn = None
    try:
        conn = connection_pool.getconn()
        with conn.cursor() as cursor: # Added context manager
            cursor.execute("""
                SELECT id, username, email, password_hash, role, hospital_id, position, hired_at, fired_at, created_at 
                FROM Accounts WHERE email = %s
            """, (token_data.email,))
            user = cursor.fetchone()
            if user is None or user[4] != role: return None
            return {
                "id": user[0],
                "username": user[1],
                "email": user[2],
                "hashed_password": user[3],
                "role": user[4],
                "hospital_id": user[5],
            "position": user[6],
            "hired_at": user[7],
            "fired_at": user[8],
            "created_at": user[9]
        }
    finally:
        if conn: connection_pool.putconn(conn)

async def global_exception_handler(request: Request, exc: Exception):
    logger.log(f"Unhandled error at {request.url.path}: {str(exc)}", "ERROR")
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})

def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"})
    user = get_current_user_optional(token)
    if user is None:
        raise credentials_exception
    return user

def get_current_admin(token: str = Depends(oauth2_scheme)):
    user = get_current_user(token)
    if user["role"] != "admin":
        logger.log(f"Спроба доступу до адмін ендпоінту користувачем з роллю: {user['role']}", "WARN")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin access required")
    return user

def get_current_staff(token: str = Depends(oauth2_scheme)):
    user = get_current_user(token)
    if user["role"] != "staff":
        logger.log(f"Спроба доступу до staff ендпоінту користувачем з роллю: {user['role']}", "WARN")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Staff access required")
    if user["fired_at"] is not None:
        logger.log(f"Звільнений співробітник {user['username']} намагається отримати доступ", "WARN")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")
    return user

def get_current_user_without_role_check(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            raise credentials_exception
        token_data = TokenData(email=email)
    except JWTError:
        raise credentials_exception
    conn = None
    try:
        conn = connection_pool.getconn()
        with conn.cursor() as cursor:
            cursor.execute("SELECT id, username, email, password_hash, role, hospital_id, position, hired_at, fired_at, created_at FROM Accounts WHERE email = %s", (token_data.email,))
            user = cursor.fetchone()
            if user is None:
                logger.log(f"Користувача з email {token_data.email} не знайдено в БД", "WARN")
                raise credentials_exception
            return {
                "id": user[0], "username": user[1], "email": user[2], "hashed_password": user[3],
                "role": user[4], "hospital_id": user[5], "position": user[6], "hired_at": user[7],
                "fired_at": user[8], "created_at": user[9]
            }
    finally:
        if conn: connection_pool.putconn(conn)

class PublicRouter:
    def __init__(self, app):
        self.app = app
        self.router = APIRouter(tags=["public"])
        @self.router.get("/")
        def welcome_page(request: Request):
            return {"detail": "stub"}
        @self.router.get("/login")
        def login_page(request: Request):
            return {"detail": "stub"}
        @self.router.get("/register")
        def register_page(request: Request):
            return {"detail": "stub"}
        @self.router.post("/register")
        def register(request: Request, username: str = Form(...), email: str = Form(...), password: str = Form(...)):
            logger.log(f"Спроба реєстрації користувача з username: {username}, email: {email}", "INFO")
            if not username.isalnum(): raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username must be alphanumeric")
            if '@' not in email or '.' not in email: raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email format")
            if len(password) < 6: raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password must be at least 6 characters")
            conn = None
            try:
                conn = connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT email, username FROM Accounts WHERE email = %s OR username = %s", (email, username))
                    if cursor.fetchone(): raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email or username already registered")
                    cursor.execute("INSERT INTO Accounts (username, email, password_hash, role, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id", (username, email, ph.hash(password), 'user', datetime.utcnow().isoformat()))
                    conn.commit()
                logger.log(f"Користувач успішно зареєстрований: {username}", "INFO")
                return {"message": "User registered successfully", "username": username, "email": email}
            finally:
                if conn: connection_pool.putconn(conn)
        @self.router.post("/token", response_model=Token)
        def login(form_data: OAuth2PasswordRequestForm = Depends()):
            logger.log(f"Спроба входу з логіном: {form_data.username}", "INFO")
            conn = None
            try:
                conn = connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT username, email, password_hash, role, fired_at FROM Accounts WHERE email = %s OR username = %s", (form_data.username, form_data.username))
                    user = cursor.fetchone()
                    if not user or not verify_password(form_data.password, user[2]):
                        logger.log(f"Невдала спроба входу: {form_data.username}", "ERROR")
                        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect login or password", headers={"WWW-Authenticate": "Bearer"})
                    if user[3] == 'staff' and user[4] is not None:
                        logger.log(f"Спроба входу звільненого співробітника: {user[0]}", "WARN")
                        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")
                    logger.log(f"Успішний вхід користувача: {user[0]} з роллю {user[3]}", "INFO")
                    return {"access_token": create_access_token(data={"sub": user[1], "role": user[3]}), "token_type": "bearer"}
            finally:
                if conn: connection_pool.putconn(conn)
        @self.router.get("/maintenance")
        def maintenance_page(request: Request):
            return {"detail": "stub"}
        @self.router.post("/logout")
        def logout():
            logger.log("Користувач вийшов з системи", "INFO")
            return {"message": "Successfully logged out"}
        app.include_router(self.router)

@asynccontextmanager
async def lifespan(app):
    global connection_pool, migration_in_progress
    manager.set_loop(asyncio.get_running_loop())
    logger.log("Ініціалізація пулу з'єднань з PostgreSQL", "INFO")
    connection_pool = pool.ThreadedConnectionPool(1, 20, **conn_params)
    conn = connection_pool.getconn()
    tables_exist = False
    try:
        cursor = conn.cursor()
        # Перевіряємо наявність таблиці accounts, щоб визначити, чи база вже ініціалізована
        cursor.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'accounts'")
        tables_exist = cursor.fetchone() is not None
        cursor.close()
        
        if not tables_exist:
            logger.log("База даних порожня. Виконується початкове створення таблиць...", "INFO")
            PostgreSQLDB(conn).setup_tables()
    finally:
        connection_pool.putconn(conn)

    if tables_exist:
        logger.log("База даних вже ініціалізована. Перевірка структури через міграції...", "INFO")
        migration_in_progress = True
        try:
            if not check_and_run_migrations(connection_pool):
                logger.log("Помилка при виконанні міграцій", "ERROR")
        finally:
            migration_in_progress = False

    logger.log("Ініціалізація асинхронного двигуна БД", "INFO")
    await init_async_db()
    logger.log(f"Використовується статичний адмін код: 111", "INFO")
    admin_router = AdminRouter(app, get_current_admin, connection_pool, get_hospital_queue_connection, setup_hospital_sqlite_db, get_sqlite_db_path)
    staff_router = StaffRouter(app, get_current_staff, connection_pool, get_hospital_queue_connection, manager)
    user_router = UserRouter(app, get_current_user, get_current_user_without_role_check, connection_pool, get_hospital_queue_connection, manager)
    yield
    logger.log("Закриття пулу з'єднань з PostgreSQL", "INFO")
    if connection_pool:
        connection_pool.closeall()
    logger.log("Закриття асинхронних з'єднань SQLite", "INFO")
    await close_async_sqlite_connections()

def create_app():
    app = FastAPI(lifespan=lifespan)
    test_cleaner = TEMP_FOR_TEST(app)
    
    @app.websocket("/ws/queue/{hospital_id}/{doctor_id}")
    async def websocket_queue_endpoint(websocket, hospital_id: int, doctor_id: int):
        await manager.connect(websocket, hospital_id, doctor_id)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket, hospital_id, doctor_id)
    
    @app.get("/home")
    def home_page(request: Request, current_user: dict = Depends(get_current_user_optional)):
        logger.log("Запит домашньої сторінки", "INFO")
        if not current_user:
            return RedirectResponse(url="/login")
        role = current_user["role"]
        if role == "admin":
            logger.log(f"Редирект адміністратора {current_user['username']} на admin_home", "INFO")
            return RedirectResponse(url="/admin/home")
        elif role == "staff":
            logger.log(f"Редирект співробітника {current_user['username']} на staff_home", "INFO")
            return RedirectResponse(url="/staff/home")
        else:
            logger.log(f"Редирект користувача {current_user['username']} на user_home", "INFO")
            return RedirectResponse(url="/user/home")
    
    @app.post("/admin/run-migration")
    async def admin_run_migration(request: Request, admin=Depends(get_current_admin)):
        global migration_in_progress
        logger.log("Адміністратор запустив міграцію", "INFO")
        migration_in_progress = True
        try:
             from alembic.config import Config
             from alembic import command
             al_cfg = Config("alembic.ini")
             al_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
             command.upgrade(al_cfg, "head")
             return {"message": "Migration completed"}
        finally:
            migration_in_progress = False
    @app.post("/admin/recreate-sqlite/{hospital_id}")
    async def admin_recreate_sqlite(hospital_id: int, hospital_name: str, doctors: list, admin=Depends(get_current_admin)):
        logger.log(f"Адміністратор запустив перестворення SQLite для лікарні {hospital_id}", "INFO")
        try:
            path = get_sqlite_db_path(hospital_id)
            if os.path.exists(path):
                backup = path + ".backup"
                shutil.copy2(path, backup)
                os.remove(path)
            setup_hospital_sqlite_db(hospital_id, hospital_name, doctors)
            return {"message": f"SQLite базу для лікарні {hospital_id} перестворено"}
        except Exception as e:
            logger.log(f"Помилка перестворення SQLite: {str(e)}", "ERROR")
            raise HTTPException(status_code=500, detail=str(e))
    
    public_router = PublicRouter(app)
    return app