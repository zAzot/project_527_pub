from fastapi import APIRouter, HTTPException, status, Form, Depends, Request
from datetime import datetime
import json
import os
import socket
import time
import gc
import sqlite3
import hashlib
from models import AdminCreate, HospitalAddRequest, HospitalRemoveRequest, StaffAddRequest, StaffUpdateRequest, StaffRemoveRequest, AdminRoomStatusUpdateRequest, AdminDeleteRequest, HospitalResponse, UserResponse
from helpers import logger, ph, ADMIN_STATIC_CODE, executor
from typing import List, Optional

class AdminRouter:
    def __init__(self, app, get_current_admin, connection_pool, get_hospital_queue_connection, setup_hospital_sqlite_db, get_sqlite_db_path):
        self.app = app
        self.get_current_admin = get_current_admin
        self.connection_pool = connection_pool
        self.get_hospital_queue_connection = get_hospital_queue_connection
        self.setup_hospital_sqlite_db = setup_hospital_sqlite_db
        self.get_sqlite_db_path = get_sqlite_db_path
        self.router = APIRouter(prefix="/admin", tags=["admin"])
        @self.router.get("/home")
        def admin_home_page(request: Request, current_admin: dict = Depends(self.get_current_admin)):
            return {"message": "stub"}
        @self.router.get("/me", response_model=UserResponse)
        def get_admin_profile(current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Запит профілю адміністратора: {current_admin['username']}", "INFO")
            return current_admin

        @self.router.get("/healthcheck")
        def healthcheck_admin(current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} перевіряє стан системи", "INFO")
            return {"status": "healthy", "timestamp": datetime.utcnow().isoformat(), "checked_by": current_admin['username']}

        @self.router.get("/logs")
        def get_server_logs(server_name: Optional[str] = None, current_admin: dict = Depends(self.get_current_admin)):
            host = socket.gethostname()
            if server_name and server_name != host:
                logger.log(f"Логи для сервера {server_name} не знайдено", "WARN")
                raise HTTPException(status_code=404, detail=f"Server {server_name} not found")
            logger.log(f"Адміністратор {current_admin['username']} отримав повний лог сервера {host}", "INFO")
            if not os.path.exists("logs/app.log"): return {"server": host, "content": ""}
            with open("logs/app.log", "r", encoding="utf-8") as f: return {"server": host, "content": f.read()}

        @self.router.post("/db/manage")
        def db_manage(query: str = Form(...), current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Спроба виконання прямого SQL запиту відхилена: {current_admin['username']}", "ERROR")
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Direct SQL execution is disabled for security reasons.")

        @self.router.post("/register")
        def admin_register(admin_data: AdminCreate = Form(...)):
            logger.log(f"Спроба реєстрації адміністратора з username: {admin_data.username}, email: {admin_data.email}", "INFO")
            provided_hash = hashlib.sha256(admin_data.admin_code.encode()).hexdigest()
            static_code_hash = hashlib.sha256(ADMIN_STATIC_CODE.encode()).hexdigest()
            if provided_hash != static_code_hash:
                logger.log(f"Невірний адмін код при реєстрації адміністратора", "ERROR")
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin code")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT email, username FROM Accounts WHERE email = %s OR username = %s", (admin_data.email, admin_data.username))
                    if cursor.fetchone():
                        logger.log(f"Адміністратор з таким email або username вже існує", "ERROR")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email or username already registered")
                    hashed_pw = executor.submit(ph.hash, admin_data.password).result()
                    cursor.execute("INSERT INTO Accounts (username, email, password_hash, role, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id", (admin_data.username, admin_data.email, hashed_pw, 'admin', datetime.utcnow().isoformat()))
                    conn.commit()
                    logger.log(f"Адміністратор успішно зареєстрований: {admin_data.username}", "INFO")
                    return {"message": "Admin registered successfully", "username": admin_data.username, "email": admin_data.email}
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.post("/delete")
        def admin_delete(delete_data: AdminDeleteRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Спроба видалення адміністратором акаунта: {delete_data.email}", "INFO")
            p_hash = hashlib.sha256(delete_data.admin_code.encode()).hexdigest()
            s_hash = hashlib.sha256(ADMIN_STATIC_CODE.encode()).hexdigest()
            if p_hash != s_hash:
                logger.log(f"Невірний адмін код при видаленні акаунта", "ERROR")
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin code")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT role FROM Accounts WHERE email = %s", (delete_data.email,))
                    user = cursor.fetchone()
                    if not user:
                        logger.log(f"Акаунт з email {delete_data.email} не знайдено", "ERROR")
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
                    if user[0] == 'admin':
                        logger.log(f"Спроба видалення адміністратора: {delete_data.email}", "WARN")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete admin accounts")
                    cursor.execute("DELETE FROM Accounts WHERE email = %s", (delete_data.email,))
                    conn.commit()
                    logger.log(f"Акаунт {delete_data.email} успішно видалено адміністратором", "INFO")
                    return {"message": f"Account {delete_data.email} deleted successfully"}
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.post("/hospitals/add")
        def add_hospital(hospital_data: HospitalAddRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} додає нову лікарню: {hospital_data.name}", "INFO")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id FROM Hospitals WHERE name = %s", (hospital_data.name,))
                    if cursor.fetchone():
                        logger.log(f"Лікарня з назвою {hospital_data.name} вже існує", "ERROR")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Hospital with this name already exists")
                    metadata_json = json.dumps(hospital_data.metadata) if hospital_data.metadata else '{}'
                    cursor.execute("INSERT INTO Hospitals (name, address, metadata) VALUES (%s, %s, %s) RETURNING id", (hospital_data.name, hospital_data.address, metadata_json))
                    hospital_id = cursor.fetchone()[0]
                    cursor.execute("SELECT id FROM Accounts WHERE role = 'staff' AND hospital_id IS NULL")
                    doctors = [row[0] for row in cursor.fetchall()]
                    self.setup_hospital_sqlite_db(hospital_id, hospital_data.name, doctors)
                    conn.commit()
                    logger.log(f"Лікарню {hospital_data.name} (ID: {hospital_id}) успішно додано", "INFO")
                    return {"message": "Hospital added successfully", "hospital_id": hospital_id}
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.delete("/hospitals/remove")
        def remove_hospital(remove_data: HospitalRemoveRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} видаляє лікарню ID: {remove_data.hospital_id}", "WARN")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT name FROM Hospitals WHERE id = %s", (remove_data.hospital_id,))
                    hospital = cursor.fetchone()
                    if not hospital:
                        logger.log(f"Лікарню з ID {remove_data.hospital_id} не знайдено", "ERROR")
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital not found")
                    hospital_name = hospital[0]
                    cursor.execute("UPDATE Accounts SET hospital_id = NULL, position = NULL, hired_at = NULL, fired_at = NULL WHERE hospital_id = %s", (remove_data.hospital_id,))
                    cursor.execute("DELETE FROM Hospitals WHERE id = %s", (remove_data.hospital_id,))
                    db_path = self.get_sqlite_db_path(remove_data.hospital_id)
                    if os.path.exists(db_path):
                        gc.collect()
                        for i in range(5):
                            try:
                                os.remove(db_path)
                                logger.log(f"SQLite файл черги для лікарні {hospital_name} видалено", "INFO")
                                break
                            except PermissionError:
                                if i == 4: raise
                                time.sleep(0.2)
                    conn.commit()
                    logger.log(f"Лікарню {hospital_name} (ID: {remove_data.hospital_id}) успішно видалено", "INFO")
                    return {"message": f"Hospital {hospital_name} removed successfully"}
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.get("/hospitals/list", response_model=List[HospitalResponse])
        def list_hospitals(current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує список лікарень", "INFO")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id, name, address, metadata FROM Hospitals ORDER BY name")
                    hospitals = cursor.fetchall()
                    result = [{"id": h[0], "name": h[1], "address": h[2], "metadata": h[3] if h[3] else {}} for h in hospitals]
                    logger.log(f"Знайдено {len(result)} лікарень", "INFO")
                    return result
            except Exception as e:
                logger.log(f"Помилка отримання списку лікарень: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error listing hospitals: {str(e)}")
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.post("/staff/add")
        def add_staff(staff_data: StaffAddRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} додає нового співробітника {staff_data.username} до лікарні ID: {staff_data.hospital_id}", "INFO")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id FROM Hospitals WHERE id = %s", (staff_data.hospital_id,))
                    if not cursor.fetchone():
                        logger.log(f"Лікарню з ID {staff_data.hospital_id} не знайдено", "ERROR")
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital not found")
                    cursor.execute("SELECT id FROM Accounts WHERE email = %s OR username = %s", (staff_data.email, staff_data.username))
                    if cursor.fetchone():
                        logger.log(f"Користувач з таким email або username вже існує", "ERROR")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User with this email or username already exists")
                    hashed_pw = executor.submit(ph.hash, staff_data.password).result()
                    created_at = datetime.utcnow().isoformat()
                    hired_at = datetime.utcnow().isoformat()
                    cursor.execute("INSERT INTO Accounts (username, email, password_hash, role, hospital_id, position, hired_at, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id", (staff_data.username, staff_data.email, hashed_pw, 'staff', staff_data.hospital_id, staff_data.position, hired_at, created_at))
                    staff_id = cursor.fetchone()[0]
                    db_path = self.get_sqlite_db_path(staff_data.hospital_id)
                    if os.path.exists(db_path):
                        sqlite_conn = sqlite3.connect(db_path)
                        sqlite_conn.execute("PRAGMA journal_mode=WAL;")
                        sqlite_cursor = sqlite_conn.cursor()
                        for room_number in range(1, 6):
                            sqlite_cursor.execute("INSERT OR IGNORE INTO room_status (hospital_id, doctor_id, room_number, is_active, reason) VALUES (?, ?, ?, ?, ?)", (staff_data.hospital_id, staff_id, room_number, True, ""))
                        sqlite_conn.commit()
                        sqlite_conn.close()
                        logger.log(f"Доктора {staff_data.username} додано до SQLite бази черг", "INFO")
                    conn.commit()
                    logger.log(f"Співробітника {staff_data.username} додано до лікарні ID {staff_data.hospital_id} (ID: {staff_id})", "INFO")
                    return {"message": "Staff added successfully", "staff_id": staff_id}
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка додавання співробітника: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error adding staff: {str(e)}")
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.get("/staff/list")
        def list_all_staff(current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує список всього персоналу", "INFO")
            conn = self.connection_pool.getconn()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT a.id, a.username, a.email, a.role, a.hospital_id, a.position, a.hired_at, a.fired_at, a.created_at, h.name as hospital_name FROM Accounts a LEFT JOIN Hospitals h ON a.hospital_id = h.id WHERE a.role = 'staff' ORDER BY a.username")
                staff_list = cursor.fetchall()
                cursor.close()
                result = [{"id": s[0], "username": s[1], "email": s[2], "role": s[3], "hospital_id": s[4], "position": s[5], "hired_at": s[6], "fired_at": s[7], "created_at": s[8]} for s in staff_list]
                logger.log(f"Знайдено {len(result)} записів персоналу", "INFO")
                return result
            except Exception as e:
                logger.log(f"Помилка отримання списку персоналу: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error listing staff: {str(e)}")
            finally:
                self.connection_pool.putconn(conn)

        @self.router.get("/staff/{staff_id}")
        def get_staff(staff_id: int, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує дані співробітника ID: {staff_id}", "INFO")
            conn = self.connection_pool.getconn()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id, username, email, role, hospital_id, position, hired_at, fired_at, created_at FROM Accounts WHERE id = %s AND role = 'staff'", (staff_id,))
                staff = cursor.fetchone()
                cursor.close()
                if not staff:
                    logger.log(f"Співробітника з ID {staff_id} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Staff member not found")
                return {"id": staff[0], "username": staff[1], "email": staff[2], "role": staff[3], "hospital_id": staff[4], "position": staff[5], "hired_at": staff[6], "fired_at": staff[7], "created_at": staff[8]}
            finally:
                self.connection_pool.putconn(conn)

        @self.router.put("/staff/{staff_id}")
        def update_staff(staff_id: int, update_data: StaffUpdateRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} оновлює дані співробітника ID: {staff_id}", "INFO")
            conn = self.connection_pool.getconn()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM Accounts WHERE id = %s AND role = 'staff'", (staff_id,))
                if not cursor.fetchone():
                    cursor.close()
                    logger.log(f"Співробітника з ID {staff_id} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Staff member not found")
                update_fields, params = [], []
                if update_data.hospital_id is not None:
                    cursor.execute("SELECT id FROM Hospitals WHERE id = %s", (update_data.hospital_id,))
                    if not cursor.fetchone():
                        cursor.close()
                        logger.log(f"Лікарню з ID {update_data.hospital_id} не знайдено", "ERROR")
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital not found")
                    update_fields.append("hospital_id = %s")
                    params.append(update_data.hospital_id)
                if update_data.position is not None:
                    update_fields.append("position = %s")
                    params.append(update_data.position)
                if update_data.fired_at is not None:
                    update_fields.append("fired_at = %s")
                    params.append(update_data.fired_at)
                if update_fields:
                    params.append(staff_id)
                    cursor.execute(f"UPDATE Accounts SET {', '.join(update_fields)} WHERE id = %s", params)
                conn.commit()
                cursor.close()
                logger.log(f"Дані співробітника ID {staff_id} успішно оновлено", "INFO")
                return {"message": "Staff updated successfully"}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка оновлення співробітника: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error updating staff: {str(e)}")
            finally:
                self.connection_pool.putconn(conn)

        @self.router.delete("/staff/remove")
        def remove_staff(remove_data: StaffRemoveRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} видаляє співробітника ID: {remove_data.staff_id}", "WARN")
            conn = self.connection_pool.getconn()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT username, hospital_id FROM Accounts WHERE id = %s AND role = 'staff'", (remove_data.staff_id,))
                staff = cursor.fetchone()
                if not staff:
                    cursor.close()
                    logger.log(f"Співробітника з ID {remove_data.staff_id} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Staff member not found")
                username, hospital_id = staff
                if hospital_id:
                    db_path = self.get_sqlite_db_path(hospital_id)
                    if os.path.exists(db_path):
                        sqlite_conn = sqlite3.connect(db_path)
                        sqlite_conn.execute("PRAGMA journal_mode=WAL;")
                        sqlite_cursor = sqlite_conn.cursor()
                        sqlite_cursor.execute("DELETE FROM room_status WHERE doctor_id = ?", (remove_data.staff_id,))
                        sqlite_conn.commit()
                        sqlite_conn.close()
                        logger.log(f"Дані доктора {username} видалено з SQLite бази черг", "INFO")
                cursor.execute("DELETE FROM Accounts WHERE id = %s", (remove_data.staff_id,))
                conn.commit()
                cursor.close()
                logger.log(f"Співробітника {username} видалено", "INFO")
                return {"message": f"Staff member {username} removed successfully"}
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка видалення співробітника: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error removing staff: {str(e)}")
            finally:
                self.connection_pool.putconn(conn)

        @self.router.get("/hospitals/{hospital_id}/staff")
        def list_hospital_staff(hospital_id: int, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує список персоналу лікарні ID: {hospital_id}", "INFO")
            conn = self.connection_pool.getconn()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM Hospitals WHERE id = %s", (hospital_id,))
                if not cursor.fetchone():
                    cursor.close()
                    logger.log(f"Лікарню з ID {hospital_id} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital not found")
                cursor.execute("SELECT id, username, email, position, hired_at, fired_at, created_at FROM Accounts WHERE hospital_id = %s AND role = 'staff' ORDER BY username", (hospital_id,))
                staff_list = cursor.fetchall()
                cursor.close()
                result = [{"id": s[0], "username": s[1], "email": s[2], "position": s[3], "hired_at": s[4], "fired_at": s[5], "created_at": s[6]} for s in staff_list]
                logger.log(f"Знайдено {len(result)} співробітників у лікарні ID {hospital_id}", "INFO")
                return result
            except Exception as e:
                logger.log(f"Помилка отримання списку персоналу: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error listing staff: {str(e)}")
            finally:
                self.connection_pool.putconn(conn)

        @self.router.put("/room/status")
        def update_room_status_admin(status_data: AdminRoomStatusUpdateRequest, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} оновлює статус кабінету {status_data.room_number} лікаря {status_data.doctor_id}", "INFO")
            conn = self.get_hospital_queue_connection(status_data.hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {status_data.hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT is_active FROM room_status WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (status_data.hospital_id, status_data.doctor_id, status_data.room_number))
                if not cursor.fetchone():
                    cursor.close()
                    logger.log(f"Кабінет {status_data.room_number} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
                cursor.execute("UPDATE room_status SET is_active = ?, reason = ?, updated_at = CURRENT_TIMESTAMP WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (status_data.is_active, status_data.reason or "", status_data.hospital_id, status_data.doctor_id, status_data.room_number))
                conn.commit()
                cursor.close()
                logger.log(f"Статус кабінету {status_data.room_number} оновлено адміністратором: активний={status_data.is_active}", "INFO")
                return {"message": "Room status updated successfully by admin"}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка оновлення статусу кабінету: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error updating room status: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/rooms/status")
        def get_all_rooms_status(hospital_id: int, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує статуси всіх кабінетів лікарні {hospital_id}", "INFO")
            conn = self.get_hospital_queue_connection(hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT doctor_id, room_number, is_active, reason, updated_at FROM room_status WHERE hospital_id = ? ORDER BY doctor_id, room_number", (hospital_id,))
                rooms = cursor.fetchall()
                cursor.close()
                result = [{"doctor_id": r[0], "room_number": r[1], "is_active": bool(r[2]), "reason": r[3], "updated_at": r[4]} for r in rooms]
                logger.log(f"Отримано статуси для {len(result)} кабінетів", "INFO")
                return result
            except Exception as e:
                logger.log(f"Помилка отримання статусів кабінетів: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error getting rooms status: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/doctor/{doctor_id}/rooms")
        def get_doctor_rooms(doctor_id: int, hospital_id: int, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує статуси кабінетів лікаря {doctor_id}", "INFO")
            conn = self.get_hospital_queue_connection(hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT room_number, is_active, reason, updated_at FROM room_status WHERE hospital_id = ? AND doctor_id = ? ORDER BY room_number", (hospital_id, doctor_id))
                rooms = cursor.fetchall()
                cursor.close()
                result = [{"room_number": r[0], "is_active": bool(r[1]), "reason": r[2], "updated_at": r[3]} for r in rooms]
                logger.log(f"Отримано статуси для {len(result)} кабінетів лікаря {doctor_id}", "INFO")
                return result
            except Exception as e:
                logger.log(f"Помилка отримання статусів кабінетів: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error getting rooms status: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/queue/user/{queue_id}")
        def get_queue_user(queue_id: int, hospital_id: int, doctor_id: int, room_number: int, current_admin: dict = Depends(self.get_current_admin)):
            logger.log(f"Адміністратор {current_admin['username']} запитує дані користувача з черги ID {queue_id}", "INFO")
            conn = self.get_hospital_queue_connection(hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT user_id, created_at FROM queue_active WHERE id = ? AND hospital_id = ? AND doctor_id = ? AND room_number = ?", (queue_id, hospital_id, doctor_id, room_number))
                queue_record = cursor.fetchone()
                if not queue_record:
                    cursor.close()
                    logger.log(f"Запис черги з ID {queue_id} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Queue record not found")
                user_id, created_at = queue_record
                pg_conn = self.connection_pool.getconn()
                try:
                    with pg_conn.cursor() as pg_cursor:
                        pg_cursor.execute("SELECT username, email FROM Accounts WHERE id = %s", (user_id,))
                        user = pg_cursor.fetchone()
                        if not user:
                            logger.log(f"Користувача з ID {user_id} не знайдено в PostgreSQL", "ERROR")
                            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
                        username, email = user
                finally:
                    self.connection_pool.putconn(pg_conn)
                cursor.execute("SELECT COUNT(*) FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? AND created_at < ?", (hospital_id, doctor_id, room_number, created_at))
                position = cursor.fetchone()[0] + 1
                cursor.close()
                logger.log(f"Дані користувача з черги ID {queue_id} отримано", "INFO")
                return {"queue_id": queue_id, "user_id": user_id, "username": username, "email": email, "position": position, "created_at": created_at}
            except HTTPException:
                raise
            except Exception as e:
                logger.log(f"Помилка отримання даних користувача з черги: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error getting queue user: {str(e)}")
            finally:
                conn.close()

        app.include_router(self.router)