
import os
import subprocess
import time
import shutil
import secrets
import hashlib
from datetime import datetime, timedelta
from argon2 import PasswordHasher
from jose import jwt
from typing import Optional, List
from concurrent.futures import ThreadPoolExecutor
import asyncio
import logging
from logging.handlers import RotatingFileHandler

class ConfigReader:
    _instance = None
    _config = {}
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load_config()
        return cls._instance
    def _load_config(self):
        from dotenv import load_dotenv
        load_dotenv()
        secret = os.getenv('SECRET_KEY')
        if not secret:
            raise ValueError("[ERROR] SECRET_KEY not found in .env file. System cannot start for security reasons.")
        self._config = {
            'SECRET_KEY': secret,
            'ALGORITHM': os.getenv('ALGORITHM', 'HS256'),
            'ACCESS_TOKEN_EXPIRE_MINUTES': int(os.getenv('ACCESS_TOKEN_EXPIRE_MINUTES', '30')),
            'ADMIN_STATIC_CODE': os.getenv('ADMIN_STATIC_CODE', '111'),
            'POSTGRES_HOST': os.getenv('POSTGRES_HOST', 'localhost'),
            'POSTGRES_DATABASE': os.getenv('POSTGRES_DATABASE', 'postgres'),
            'POSTGRES_USER': os.getenv('POSTGRES_USER', 'postgres'),
            'POSTGRES_PASSWORD': os.getenv('POSTGRES_PASSWORD', 'mysecretpassword'),
            'POSTGRES_PORT': int(os.getenv('POSTGRES_PORT', '8003')),
            'CONTAINER_NAME_POSTGRES': os.getenv('CONTAINER_NAME_POSTGRES', 'test-postgres'),
            'DOCKER_DESKTOP_PATH': os.getenv('DOCKER_DESKTOP_PATH', r"C:\Program Files\Docker\Docker\Docker Desktop.exe")
        }
    def get(self, key, default=None):
        return self._config.get(key, default)

config = ConfigReader()

SECRET_KEY = config.get('SECRET_KEY')
ALGORITHM = config.get('ALGORITHM')
ACCESS_TOKEN_EXPIRE_MINUTES = config.get('ACCESS_TOKEN_EXPIRE_MINUTES')
ADMIN_STATIC_CODE = config.get('ADMIN_STATIC_CODE')
executor = ThreadPoolExecutor(max_workers=10)
ph = PasswordHasher()
class LogCapture:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            logs_dir = "logs"
            if not os.path.exists(logs_dir): os.makedirs(logs_dir)
            cls._instance.logger = logging.getLogger("project_527")
            cls._instance.logger.setLevel(logging.INFO)
            import multiprocessing
            if multiprocessing.current_process().name == 'MainProcess':
                try:
                    handler = RotatingFileHandler('logs/app.log', maxBytes=10*1024*1024, backupCount=5, encoding='utf-8')
                    cls._instance.logger.addHandler(handler)
                except Exception: pass
        return cls._instance
    def log(self, message, level="INFO"):
        prefix_map = {"INFO": "[INFO]   ", "ERROR": "[ERROR]  ", "REQW": "[REQW]   ", "WARN": "[WARN]  "}
        prefix = prefix_map.get(level, f"[{level}]  ")
        formatted = f"{prefix}{message}"
        print(formatted)
        if level == "ERROR": self.logger.error(formatted)
        elif level == "WARN": self.logger.warning(formatted)
        else: self.logger.info(formatted)
logger = LogCapture()
def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta: expire = datetime.utcnow() + expires_delta
    else: expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt
def verify_password(plain_password: str, hashed_password: str) -> bool:
    try: return ph.verify(hashed_password, plain_password)
    except Exception: return False
async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    return await asyncio.to_thread(ph.verify, hashed_password, plain_password)
async def hash_password_async(password: str) -> str:
    return await asyncio.to_thread(ph.hash, password)
def ensure_container_running(container_name, image_name, ports, env_vars=None):
    logger.log(f"Перевірка статусу контейнера {container_name}", "INFO")
    docker_path = shutil.which("docker")
    if not docker_path:
        logger.log("Помилка: Docker не знайдено. Переконайтеся, що він встановлений та доданий до PATH.", "ERROR")
        return False
    check_process = subprocess.Popen([docker_path, "ps", "-a", "--filter", f"name={container_name}", "--format", "{{.Names}}"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='strict')
    stdout, stderr = check_process.communicate()
    if container_name not in stdout:
        logger.log(f"Контейнер {container_name} не знайдено, створюємо новий", "INFO")
        cmd = [docker_path, "run", "--name", container_name]
        if env_vars:
            for k, v in env_vars.items(): cmd.extend(["-e", f"{k}={v}"])
        cmd.extend(["-d"] + ports.split() + [image_name])
        create_process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='strict')
        stdout, stderr = create_process.communicate()
        if create_process.returncode != 0: return False
        logger.log(f"Контейнер {container_name} створено та запущено", "INFO")
    else:
        running_process = subprocess.Popen([docker_path, "ps", "--filter", f"name={container_name}", "--filter", "status=running", "--format", "{{.Names}}"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='strict')
        stdout, stderr = running_process.communicate()
        if container_name in stdout: logger.log(f"Контейнер {container_name} вже запущений", "INFO")
        else:
            start_process = subprocess.Popen([docker_path, "start", container_name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='strict')
            stdout, stderr = start_process.communicate()
            if start_process.returncode != 0: return False
    return True