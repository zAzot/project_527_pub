from fastapi import APIRouter, HTTPException, status, Form, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from datetime import datetime
from models import UsernameUpdateRequest, PasswordUpdateRequest, EmailUpdateRequest, AccountDeleteRequest, QueueAddRequest, QueueRemoveRequest, UserResponse, Token, QueuePositionResponse
from helpers import logger, ph, create_access_token, verify_password, executor

class UserRouter:
    def __init__(self, app, get_current_user, get_current_user_without_role_check, connection_pool, get_hospital_queue_connection, manager):
        self.app = app
        self.get_current_user = get_current_user
        self.get_current_user_without_role_check = get_current_user_without_role_check
        self.connection_pool = connection_pool
        self.get_hospital_queue_connection = get_hospital_queue_connection
        self.manager = manager
        self.router = APIRouter(prefix="/user", tags=["user"])
        @self.router.get("/home")
        def user_home_page(request: Request, current_user: dict = Depends(self.get_current_user)):
            if current_user["role"] != "user":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User access required")
            return {"message": "stub"}
        @self.router.get("/me", response_model=UserResponse)
        def get_me(current_user: dict = Depends(self.get_current_user)):
            logger.log(f"Запит профілю користувача: {current_user['username']}", "INFO")
            return current_user
        @self.router.get("/edit-account-home")
        def edit_account_home(request: Request, current_user: dict = Depends(self.get_current_user)):
            return {"detail": "stub"}
        @self.router.get("/edit-account-username")
        def edit_account_username(request: Request, current_user: dict = Depends(self.get_current_user)):
            return {"detail": "stub"}
        @self.router.get("/edit-account-password")
        def edit_account_password(request: Request, current_user: dict = Depends(self.get_current_user)):
            return {"detail": "stub"}
        @self.router.get("/edit-account-email")
        def edit_account_email(request: Request, current_user: dict = Depends(self.get_current_user)):
            return {"detail": "stub"}
        @self.router.post("/update-username")
        def update_username(update_data: UsernameUpdateRequest, current_user: dict = Depends(self.get_current_user)):
            logger.log(f"Спроба зміни username для: {current_user['username']} на {update_data.new_username}", "INFO")
            if not update_data.new_username.isalnum():
                logger.log(f"Username повинен містити тільки літери та цифри", "ERROR")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username must be alphanumeric")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id FROM Accounts WHERE username = %s AND id != %s", (update_data.new_username, current_user["id"]))
                    if cursor.fetchone():
                        logger.log(f"Username {update_data.new_username} вже зайнятий іншим користувачем", "ERROR")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken by another user")
                    cursor.execute("UPDATE Accounts SET username = %s WHERE id = %s RETURNING email, role", (update_data.new_username, current_user["id"]))
                    updated = cursor.fetchone()
                    conn.commit()
                    if not updated: raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update username")
                    new_token = create_access_token(data={"sub": updated[0], "role": updated[1]})
                    logger.log(f"Username успішно змінено для: {current_user['username']} на {update_data.new_username}", "INFO")
                    return {"message": "Username updated successfully", "new_username": update_data.new_username, "access_token": new_token, "token_type": "bearer"}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка при зміні username: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error updating username: {str(e)}")
            finally:
                if conn: self.connection_pool.putconn(conn)
        @self.router.post("/update-password", response_model=Token)
        def update_password(update_data: PasswordUpdateRequest, current_user: dict = Depends(self.get_current_user)):
            logger.log(f"Спроба зміни пароля для: {current_user['username']}", "INFO")
            if not verify_password(update_data.old_password, current_user["hashed_password"]):
                logger.log(f"Невірний старий пароль для: {current_user['username']}", "ERROR")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect old password")
            if len(update_data.new_password) < 6: raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must be at least 6 characters")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                new_hashed = executor.submit(ph.hash, update_data.new_password).result()
                with conn.cursor() as cursor:
                    cursor.execute("UPDATE Accounts SET password_hash = %s WHERE id = %s RETURNING email, role", (new_hashed, current_user["id"]))
                    updated = cursor.fetchone()
                    conn.commit()
                    if not updated: raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update password")
                    access_token = create_access_token(data={"sub": updated[0], "role": updated[1]})
                    logger.log(f"Пароль успішно змінено для: {current_user['username']}, згенеровано новий токен", "INFO")
                    return {"access_token": access_token, "token_type": "bearer"}
            finally:
                if conn: self.connection_pool.putconn(conn)
        @self.router.post("/update-email", response_model=Token)
        def update_email(update_data: EmailUpdateRequest, current_user: dict = Depends(self.get_current_user)):
            logger.log(f"Спроба зміни email для: {current_user['username']} на {update_data.new_email}", "INFO")
            if '@' not in update_data.new_email or '.' not in update_data.new_email:
                logger.log(f"Невірний формат email", "ERROR")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email format")
            if not verify_password(update_data.password, current_user["hashed_password"]):
                logger.log(f"Невірний пароль при зміні email для: {current_user['username']}", "ERROR")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect password")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id FROM Accounts WHERE email = %s AND id != %s", (update_data.new_email, current_user["id"]))
                    if cursor.fetchone():
                        logger.log(f"Email {update_data.new_email} вже використовується іншим користувачем", "ERROR")
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already in use by another user")
                    cursor.execute("UPDATE Accounts SET email = %s WHERE id = %s RETURNING email, role", (update_data.new_email, current_user["id"]))
                    updated = cursor.fetchone()
                    conn.commit()
                    if not updated: raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update email")
                    access_token = create_access_token(data={"sub": updated[0], "role": updated[1]})
                    logger.log(f"Email успішно змінено для: {current_user['username']} на {update_data.new_email}, згенеровано новий токен", "INFO")
                    return {"access_token": access_token, "token_type": "bearer"}
            finally:
                if conn: self.connection_pool.putconn(conn)
        @self.router.post("/delete-account")
        def delete_account(delete_data: AccountDeleteRequest, current_user: dict = Depends(self.get_current_user)):
            logger.log(f"Спроба видалення акаунту: {current_user['username']}", "WARN")
            if not verify_password(delete_data.password, current_user["hashed_password"]):
                logger.log(f"Невірний пароль при видаленні: {current_user['username']}", "ERROR")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect password")
            conn = None
            try:
                conn = self.connection_pool.getconn()
                with conn.cursor() as cursor:
                    cursor.execute("DELETE FROM Accounts WHERE id = %s", (current_user["id"],))
                    conn.commit()
                    logger.log(f"Акаунт успішно видалено: {current_user['username']}", "INFO")
                    return {"message": "Account deleted successfully"}
            finally:
                if conn: self.connection_pool.putconn(conn)
        @self.router.post("/queue/add")
        def add_to_queue(queue_data: QueueAddRequest, current_user: dict = Depends(self.get_current_user_without_role_check)):
            logger.log(f"Користувач {current_user['username']} додається до черги лікарні {queue_data.hospital_id}, доктора {queue_data.doctor_id}, кабінет {queue_data.room_number}", "INFO")
            conn = self.get_hospital_queue_connection(queue_data.hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {queue_data.hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM queue_active WHERE user_id = ?", (current_user["id"],))
                if cursor.fetchone():
                    cursor.close()
                    logger.log(f"Користувач {current_user['username']} вже знаходиться в черзі", "WARN")
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User already in queue")
                cursor.execute("SELECT is_active FROM room_status WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (queue_data.hospital_id, queue_data.doctor_id, queue_data.room_number))
                room_status = cursor.fetchone()
                if not room_status or not room_status[0]:
                    cursor.close()
                    logger.log(f"Кабінет {queue_data.room_number} не приймає пацієнтів", "WARN")
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This room is not currently accepting patients")
                cursor.execute("SELECT COUNT(*) FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (queue_data.hospital_id, queue_data.doctor_id, queue_data.room_number))
                if cursor.fetchone()[0] >= 50:
                    cursor.close()
                    logger.log(f"Черга переповнена", "WARN")
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Queue is full (max 50)")
                cursor.execute("SELECT COUNT(*) FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?", (queue_data.hospital_id, queue_data.doctor_id, queue_data.room_number))
                queue_length = cursor.fetchone()[0]
                cursor.execute("INSERT INTO queue_active (hospital_id, doctor_id, room_number, user_id) VALUES (?, ?, ?, ?)", (queue_data.hospital_id, queue_data.doctor_id, queue_data.room_number, current_user["id"]))
                conn.commit()
                queue_id = cursor.lastrowid
                cursor.close()
                self.manager.broadcast_sync(queue_data.hospital_id, queue_data.doctor_id, {
                    "type": "queue_update",
                    "action": "add",
                    "queue_id": queue_id,
                    "user_id": current_user["id"],
                    "username": current_user["username"],
                    "room_number": queue_data.room_number,
                    "queue_length": queue_length + 1
                })
                logger.log(f"Користувача {current_user['username']} додано до черги з ID {queue_id}", "INFO")
                return {"message": "Added to queue successfully", "queue_id": queue_id, "queue_length": queue_length + 1}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка додавання до черги: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error adding to queue: {str(e)}")
            finally:
                conn.close()
        @self.router.get("/queue/position", response_model=QueuePositionResponse)
        def get_queue_position(
            hospital_id: int,
            doctor_id: int,
            room_number: int,
            current_user: dict = Depends(self.get_current_user)
        ):
            logger.log(f"Користувач {current_user['username']} запитує позицію в черзі", "INFO")
            conn = self.get_hospital_queue_connection(hospital_id)
            if not conn: raise HTTPException(status_code=404, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id FROM queue_active 
                    WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? AND user_id = ?
                """, (hospital_id, doctor_id, room_number, current_user["id"]))
                user_entry = cursor.fetchone()
                if not user_entry:
                    cursor.close()
                    raise HTTPException(status_code=404, detail="User not found in queue")
                entry_id = user_entry[0]
                cursor.execute("""
                    SELECT COUNT(*) FROM queue_active 
                    WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? 
                    AND id < ?
                """, (hospital_id, doctor_id, room_number, entry_id))
                position = cursor.fetchone()[0] + 1
                cursor.execute("""
                    SELECT COUNT(*) FROM queue_active 
                    WHERE hospital_id = ? AND doctor_id = ? AND room_number = ?
                """, (hospital_id, doctor_id, room_number))
                queue_length = cursor.fetchone()[0]
                cursor.close()
                estimated_wait_minutes = position * 15 if position > 0 else 0
                return {
                    "position": position,
                    "queue_length": queue_length,
                    "estimated_wait_minutes": estimated_wait_minutes
                }
            finally:
                conn.close()
        @self.router.post("/queue/remove")
        def remove_from_queue(queue_data: QueueRemoveRequest, current_user: dict = Depends(self.get_current_user_without_role_check)):
            logger.log(f"Користувач {current_user['username']} виходить з черги", "INFO")
            conn = self.get_hospital_queue_connection(queue_data.hospital_id)
            if not conn:
                logger.log(f"База даних для лікарні ID {queue_data.hospital_id} не знайдена", "ERROR")
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital queue database not found")
            try:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM queue_active WHERE hospital_id = ? AND doctor_id = ? AND room_number = ? AND user_id = ?", (queue_data.hospital_id, queue_data.doctor_id, queue_data.room_number, current_user["id"]))
                conn.commit()
                row_count = cursor.rowcount
                cursor.close()
                if row_count == 0:
                    logger.log(f"Користувача {current_user['username']} не знайдено в черзі", "WARN")
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found in queue")
                self.manager.broadcast_sync(queue_data.hospital_id, queue_data.doctor_id, {
                    "type": "queue_update",
                    "action": "remove",
                    "user_id": current_user["id"],
                    "username": current_user["username"],
                    "room_number": queue_data.room_number
                })
                logger.log(f"Користувача {current_user['username']} видалено з черги", "INFO")
                return {"message": "Removed from queue successfully"}
            except HTTPException:
                raise
            except Exception as e:
                conn.rollback()
                logger.log(f"Помилка видалення з черги: {str(e)}", "ERROR")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error removing from queue: {str(e)}")
        app.include_router(self.router)
      