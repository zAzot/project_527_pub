
import os
from helpers import logger, config
from sqlalchemy import create_engine, inspect, text
from alembic.config import Config
from alembic import command
def check_and_run_migrations(connection_pool):
    logger.log("Перевірка необхідності міграцій", "INFO")
    if not os.path.exists("alembic"):
        from alembic.config import Config
        from alembic import command
        al_cfg = Config()
        al_cfg.set_main_option("script_location", "alembic")
        al_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
        command.init(al_cfg, "alembic")
        with open("alembic/env.py", "a") as f: f.write("\n\ntarget_metadata = None\n")
        logger.log("Alembic ініціалізовано, створюємо початкову міграцію", "INFO")
        if not (os.path.exists("alembic/versions") and os.listdir("alembic/versions")):
            try:
                alembic_cfg = Config("alembic.ini")
                alembic_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
                command.revision(alembic_cfg, autogenerate=True, message="initial_migration")
            except Exception as e:
                logger.log(f"Помилка створення міграції: {str(e)}", "ERROR")
                return False
        try:
            alembic_cfg = Config("alembic.ini")
            alembic_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
            command.upgrade(alembic_cfg, "head")
            logger.log("Міграцію успішно завершено", "INFO")
            return True
        except Exception as e:
            logger.log(f"Помилка початкової міграції: {str(e)}", "ERROR")
            return False
    if not connection_pool:
        logger.log("Пул з'єднань не ініціалізовано", "ERROR")
        return False
    conn = connection_pool.getconn()
    try:
        engine = create_engine(f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
        inspector = inspect(engine)
        tables = inspector.get_table_names()
        required_tables = ['hospitals', 'accounts', 'patients', 'salt_table']
        if not all(table in tables for table in required_tables):
            logger.log("Не всі необхідні таблиці існують", "WARN")
            connection_pool.putconn(conn)
            logger.log("Запуск міграції бази даних", "INFO")
            try:
                al_cfg = Config("alembic.ini")
                al_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
                command.upgrade(al_cfg, "head")
                logger.log("Міграцію успішно завершено", "INFO")
                return True
            except Exception as migrate_e:
                logger.log(f"Помилка міграції: {str(migrate_e)}", "ERROR")
                return False
        actual_columns = {}
        for table in required_tables:
            actual_columns[table] = [col['name'] for col in inspector.get_columns(table)]
        expected = {'hospitals': ['id', 'name', 'address', 'metadata'], 'accounts': ['id', 'username', 'email', 'password_hash', 'role', 'hospital_id', 'position', 'hired_at', 'fired_at', 'created_at'], 'patients': ['id', 'account_id', 'medical_history'], 'salt_table': ['id', 'salt']}
        match = True
        for t, cols in expected.items():
            if t not in actual_columns or set(cols) != set(actual_columns[t]):
                match = False
                break
        if not match:
            logger.log("Структура бази даних відрізняється від очікуваної", "WARN")
            connection_pool.putconn(conn)
            logger.log("Запуск міграції бази даних", "INFO")
            try:
                al_cfg = Config("alembic.ini")
                al_cfg.set_main_option("sqlalchemy.url", f"postgresql://{config.get('POSTGRES_USER')}:{config.get('POSTGRES_PASSWORD')}@{config.get('POSTGRES_HOST')}:{config.get('POSTGRES_PORT')}/{config.get('POSTGRES_DATABASE')}")
                command.upgrade(al_cfg, "head")
                logger.log("Міграцію успішно завершено", "INFO")
                return True
            except Exception as migrate_e:
                logger.log(f"Помилка міграції: {str(migrate_e)}", "ERROR")
                return False
        logger.log("Схема бази даних актуальна", "INFO")
        return True
    except Exception as e:
        logger.log(f"Помилка перевірки схеми: {str(e)}", "ERROR")
        return False
    finally:
        connection_pool.putconn(conn)