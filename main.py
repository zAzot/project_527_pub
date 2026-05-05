import subprocess
import os
import sys
import time
import shutil
from helpers import logger, ensure_container_running, config
from routers.basic import create_app
if __name__ == "__main__":
    logger.log("Запуск оркестратора процесів", "INFO")
    docker_p = shutil.which("docker")
    if not docker_p:
        logger.log("Помилка: Docker не знайдено. Переконайтеся, що він встановлений та доданий до PATH.", "ERROR")
        sys.exit(1)
    proc_docker = subprocess.Popen("tasklist /FI \"IMAGENAME eq Docker Desktop.exe\"", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', shell=True)
    out_docker, _ = proc_docker.communicate()
    if "Docker Desktop.exe" not in out_docker:
        logger.log("Docker Desktop не запущено", "WARN")
        logger.log("Запуск Docker Desktop", "INFO")
        docker_desktop_path = config.get('DOCKER_DESKTOP_PATH')
        subprocess.Popen([docker_desktop_path])
        logger.log("Очікування запуску Docker (60 секунд)", "INFO")
        started = False
        for i in range(60):
            time.sleep(1)
            p = subprocess.Popen("tasklist /FI \"IMAGENAME eq Docker Desktop.exe\"", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', shell=True)
            o, _ = p.communicate()
            if "Docker Desktop.exe" in o:
                logger.log("Docker Desktop запущено", "INFO")
                time.sleep(10)
                started = True
                break
        if not started:
            logger.log("Не вдалося запустити Docker Desktop", "ERROR")
            sys.exit(1)
    else:
        logger.log("Docker Desktop вже запущено", "INFO")
    logger.log("Запуск PostgreSQL контейнера", "INFO")
    if not ensure_container_running(config.get('CONTAINER_NAME_POSTGRES'), "postgres", "-p 8003:5432", {"POSTGRES_PASSWORD": config.get('POSTGRES_PASSWORD')}):
        sys.exit(1)
    logger.log("Очікування готовності PostgreSQL", "INFO")
    pg_ready = False
    for _ in range(30):
        process = subprocess.Popen(f"\"{docker_p}\" exec {config.get('CONTAINER_NAME_POSTGRES')} pg_isready -U {config.get('POSTGRES_USER')}", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', shell=True)
        if process.wait() == 0:
            logger.log("PostgreSQL готовий до роботи!", "INFO")
            pg_ready = True
            break
        time.sleep(1)
    if not pg_ready:
        logger.log("PostgreSQL не запустився вчасно.", "ERROR")
        sys.exit(1)
    logger.log("Всі сервіси успішно запущено", "INFO")
    logger.log(f"Запуск FastAPI сервера на http://localhost:8000", "INFO")
    app = create_app()
    try:
        import uvicorn
        uvicorn.run(app, host="0.0.0.0", port=8000, reload=False)
    except KeyboardInterrupt: logger.log("Отримано сигнал завершення роботи", "INFO")
    finally:
        logger.log("Зупинка контейнера PostgreSQL", "INFO")
        if docker_p:
            stop_p = subprocess.Popen([docker_p, "stop", config.get('CONTAINER_NAME_POSTGRES')], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if stop_p.wait() != 0:
                logger.log(f"Помилка зупинки {config.get('CONTAINER_NAME_POSTGRES')}", "ERROR")
            else: logger.log(f"Контейнер {config.get('CONTAINER_NAME_POSTGRES')} зупинено", "INFO")
        from database import connection_pool
        if connection_pool: connection_pool.closeall()
        logger.log("Програма завершена", "INFO")