import os
import shutil
from helpers import logger
from database import get_sqlite_db_path, setup_hospital_sqlite_db # Removed empty line

def recreate_sqlite_db(hospital_id: int, hospital_name: str, doctors: list):
    logger.log(f"Перестворення SQLite бази для лікарні {hospital_id}", "INFO")
    db_path = get_sqlite_db_path(hospital_id)
    if os.path.exists(db_path):
        backup_path = db_path + ".backup"
        shutil.copy2(db_path, backup_path)
        os.remove(db_path)
        logger.log(f"Створено резервну копію: {backup_path}", "INFO")
    setup_hospital_sqlite_db(hospital_id, hospital_name, doctors)
    logger.log(f"SQLite базу для лікарні {hospital_id} перестворено", "INFO")
    return True