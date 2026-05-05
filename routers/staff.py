from fastapi import APIRouter, HTTPException, status, Depends, Request
from datetime import datetime
import json
from models import RoomStatusUpdateRequest, StaffCompleteRequest, UserResponse
from helpers import logger

class StaffRouter:
    def __init__(self, app, get_current_staff, connection_pool, get_hospital_queue_connection, manager):
        self.app = app
        self.get_current_staff = get_current_staff
        self.connection_pool = connection_pool
        self.get_hospital_queue_connection = get_hospital_queue_connection
        self.manager = manager
        self.router = APIRouter(prefix="/staff", tags=["staff"])

        @self.router.get("/home")
        def staff_home_page(request: Request, current_staff: dict = Depends(self.get_current_staff)):
            return {"message": "stub"}

        @self.router.get("/me", response_model=UserResponse)
        def get_current_staff_profile(current_staff: dict = Depends(self.get_current_staff)):
            logger.log(f"Запит профілю поточного співробітника {current_staff['username']}", "INFO")
            return current_staff

        @self.router.put("/room/status")
        def update_room_status_staff(status_data: RoomStatusUpdateRequest, current_staff: dict = Depends(self.get_current_staff)):
            logger.log(f"Співробітник {current_staff['username']} оновлює статус кабінету {status_data.room_number}", "INFO")
            if current_staff["hospital_id"] != status_data.hospital_id or current_staff["id"] != status_data.doctor_id:
                logger.log(f"Співробітник {current_staff['username']} не має доступу до цього кабінету", "WARN")
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You don't have access to this room")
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
                logger.log(f"Статус кабінету {status_data.room_number} оновлено: активний={status_data.is_active}, причина={status_data.reason}", "INFO")
                return {"message": "Room status updated successfully"}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка оновлення статусу кабінету: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error updating room status: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/room/status")
        def get_my_room_status(room_number: int, current_staff: dict = Depends(self.get_current_staff)):
            logger.log(f"Співробітник {current_staff['username']} запитує статус свого кабінету {room_number}", "INFO")
            conn = self.get_hospital_queue_connection(current_staff["hospital_id"])
            if not conn:
                logger.log(f"База даних для лікарні ID {current_staff['hospital_id']} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT is_active, reason, updated_at FROM room_status WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (current_staff["hospital_id"], current_staff["id"], room_number))
                room = cursor.fetchone()
                cursor.close()
                if not room:
                    logger.log(f"Кабінет {room_number} не знайдено", "ERROR")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
                return {"room_number": room_number, "is_active": bool(room[0]), "reason": room[1], "updated_at": room[2]}
            except HTTPException:
                raise
            except Exception as e:
                logger.log(f"Помилка отримання статусу кабінету: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error getting room status: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/queue/all")
        def get_full_queue(doctor_id: int, room_number: int, current_staff: dict = Depends(self.get_current_staff)):
            logger.log(f"Співробітник {current_staff['username']} запитує повну чергу для кабінету {room_number}", "INFO")
            conn = self.get_hospital_queue_connection(current_staff["hospital_id"])
            if not conn:
                logger.log(f"База даних для лікарні ID {current_staff['hospital_id']} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id, user_id, created_at FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? ORDER BY created_at ASC", (current_staff["hospital_id"], current_staff["id"], room_number))
                queue = cursor.fetchall()
                cursor.close()
                result = []
                pg_conn = None
                try:
                    pg_conn = self.connection_pool.getconn()
                    with pg_conn.cursor() as pg_cursor:
                        for idx, (queue_id, user_id, created_at) in enumerate(queue):
                            pg_cursor.execute("SELECT username FROM Accounts WHERE id = %s", (user_id,))
                            user = pg_cursor.fetchone()
                            username = user[0] if user else "Unknown"
                            result.append({
                                "queue_id": queue_id,
                                "position": idx + 1,
                                "user_id": user_id,
                                "username": username,
                                "created_at": created_at,
                                "estimated_wait_minutes": idx * 10
                            })
                finally:
                    if pg_conn: self.connection_pool.putconn(pg_conn)
                logger.log(f"Отримано {len(result)} записів черги для лікаря {current_staff['id']}, кабінет {room_number}", "INFO")
                return {"queue": result, "total": len(result)}
            except Exception as e:
                logger.log(f"Помилка отримання черги: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error getting queue: {str(e)}")
            finally:
                conn.close()

        @self.router.get("/patients/{patient_id}/history")
        def get_patient_history(
            patient_id: int,
            current_user: dict = Depends(self.get_current_staff)
        ):
            logger.log(f"Співробітник {current_user['username']} запитує історію пацієнта {patient_id}", "INFO")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT a.username, a.email, p.medical_history FROM patients p JOIN Accounts a ON p.account_id = a.id WHERE p.id = %s", (patient_id,))
                    patient = cursor.fetchone()
                    if not patient: raise HTTPException(status_code=404, detail="Patient not found")
                    username, email, medical_history = patient
                    return {"patient_id": patient_id, "username": username, "email": email, "history": medical_history if medical_history else []}
            except Exception as e:
                logger.log(f"Помилка отримання історії пацієнта: {str(e)}", "ERROR")
                raise HTTPException(status_code=500, detail=f"Error getting patient history: {str(e)}")
            finally:
                if conn: self.connection_pool.putconn(conn)

        @self.router.post("/queue/remove_first")
        def remove_first_from_queue(
            request: StaffCompleteRequest,
            current_user: dict = Depends(self.get_current_staff)
        ):
            logger.log(f"Співробітник {current_user['username']} завершує прийом пацієнта", "INFO")
            if current_user["hospital_id"] != request.hospital_id:
                raise HTTPException(status_code=403, detail="You can only manage your own hospital")
            conn = self.get_hospital_queue_connection(request.hospital_id)
            if not conn:
                raise HTTPException(status_code=404, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT is_active FROM room_status WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (request.hospital_id, request.doctor_id, request.room_number))
                room_status = cursor.fetchone()
                if not room_status or not room_status[0]:
                    cursor.close()
                    raise HTTPException(status_code=400, detail="Room is not active")
                cursor.execute("SELECT id, user_id FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? ORDER BY created_at ASC LIMIT 1", (request.hospital_id, request.doctor_id, request.room_number))
                first_in_queue = cursor.fetchone()
                if not first_in_queue:
                    cursor.close()
                    raise HTTPException(status_code=404, detail="Queue is empty")
                queue_id, user_id = first_in_queue
                cursor.execute("DELETE FROM queue_active WHERE id = ?", (queue_id,))
                pg_conn = None
                try:
                    pg_conn = self.connection_pool.getconn()
                    with pg_conn.cursor() as pg_cursor:
                        pg_cursor.execute("SELECT id FROM patients WHERE account_id = %s", (user_id,))
                        patient = pg_cursor.fetchone()
                        patient_id = patient[0] if patient else None
                        if not patient:
                            pg_cursor.execute("INSERT INTO patients (account_id, medical_history) VALUES (%s, %s) RETURNING id", (user_id, '[]'))
                            patient_id = pg_cursor.fetchone()[0]
                        visit_record = {"date": datetime.utcnow().isoformat(), "hospital_id": request.hospital_id, "doctor_id": request.doctor_id, "room_number": request.room_number, "notes": request.visit_notes, "diagnosis": request.diagnosis, "prescription": request.prescription}
                        pg_cursor.execute("UPDATE patients SET medical_history = medical_history || %s WHERE id = %s", (json.dumps([visit_record]), patient_id))
                        pg_conn.commit()
                finally:
                    if pg_conn: self.connection_pool.putconn(pg_conn)
                conn.commit()
                cursor.close()
                self.manager.broadcast_sync(request.hospital_id, request.doctor_id, {
                    "type": "queue_updated",
                    "hospital_id": request.hospital_id,
                    "doctor_id": request.doctor_id,
                    "room_number": request.room_number,
                    "action": "completed"
                })
                logger.log(f"Прийом пацієнта завершено, оновлення черги надіслано", "INFO")
                return {"message": "Appointment completed successfully", "queue_id": queue_id}
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка завершення прийому: {str(e)}", "ERROR")
                raise
            finally:
                conn.close()

        app.include_router(self.router)