# App: Fuzz Mobile + Flask Microservices
# Version: 0.1
# Author: bean the fox
# Date of Last Edit: 2026-05-14

import os
import uuid
from contextlib import contextmanager

import psycopg2
from flask import Flask, jsonify, request
from flask_cors import CORS
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://fuzz:fuzz@postgres:5432/fuzzapp",
)
JWT_SECRET = os.getenv("JWT_SECRET", "change-me")
TOKEN_MAX_AGE_SECONDS = int(os.getenv("TOKEN_MAX_AGE_SECONDS", "604800"))
PORT = int(os.getenv("PORT", "5004"))

app = Flask(__name__)
CORS(app)
serializer = URLSafeTimedSerializer(JWT_SECRET)


# Opens a PostgreSQL connection and commits when the context exits.
@contextmanager
def get_db_connection():
    connection = psycopg2.connect(DATABASE_URL)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


# Ensures direct message thread/message tables exist.
def ensure_dm_tables():
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS direct_threads (
                    id UUID PRIMARY KEY,
                    user_a_id VARCHAR(64) NOT NULL,
                    user_b_id VARCHAR(64) NOT NULL,
                    user_a_label_for_b VARCHAR(255),
                    user_b_label_for_a VARCHAR(255),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS direct_messages (
                    id UUID PRIMARY KEY,
                    thread_id UUID REFERENCES direct_threads(id) ON DELETE CASCADE,
                    sender_user_id VARCHAR(64) NOT NULL,
                    body TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )


# Decodes and validates an auth token, returning the user ID when valid.
def decode_token(token):
    try:
        return serializer.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)["user_id"]
    except (BadSignature, SignatureExpired):
        return None


# Resolves the current user from the Authorization bearer token.
def get_authenticated_user_id():
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    return decode_token(token)


# Looks up a user's display name for non-anonymous DM labels.
def get_user_display_name(cursor, user_id):
    cursor.execute("SELECT display_name FROM users WHERE id::text = %s", (str(user_id),))
    record = cursor.fetchone()
    if record and record[0]:
        return record[0]
    return "Unknown User"


# Finds an existing thread for two users regardless of participant ordering.
def find_thread_for_users(cursor, user_id, target_user_id):
    cursor.execute(
        """
        SELECT id, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, created_at, updated_at
        FROM direct_threads
        WHERE (user_a_id = %s AND user_b_id = %s)
           OR (user_a_id = %s AND user_b_id = %s)
        LIMIT 1
        """,
        (str(user_id), str(target_user_id), str(target_user_id), str(user_id)),
    )
    return cursor.fetchone()


# Builds a thread payload with counterpart display semantics for the requesting user.
def serialize_thread(cursor, row, requester_user_id):
    (
        thread_id,
        user_a_id,
        user_b_id,
        user_a_label_for_b,
        user_b_label_for_a,
        created_at,
        updated_at,
    ) = row

    requester_user_id = str(requester_user_id)
    if requester_user_id == user_a_id:
        counterpart_user_id = user_b_id
        counterpart_label = user_b_label_for_a or get_user_display_name(cursor, counterpart_user_id)
    else:
        counterpart_user_id = user_a_id
        counterpart_label = user_a_label_for_b or get_user_display_name(cursor, counterpart_user_id)

    cursor.execute(
        """
        SELECT body, created_at
        FROM direct_messages
        WHERE thread_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (thread_id,),
    )
    latest_message = cursor.fetchone()

    return {
        "id": str(thread_id),
        "counterpartUserId": str(counterpart_user_id),
        "counterpartLabel": counterpart_label,
        "lastMessage": latest_message[0] if latest_message else None,
        "lastMessageAt": latest_message[1].isoformat() if latest_message else None,
        "createdAt": created_at.isoformat() if created_at else None,
        "updatedAt": updated_at.isoformat() if updated_at else None,
    }


# Verifies that a thread exists and the requesting user is one of its participants.
def get_thread_if_member(cursor, thread_id, requester_user_id):
    cursor.execute(
        """
        SELECT id, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, created_at, updated_at
        FROM direct_threads
        WHERE id = %s
        LIMIT 1
        """,
        (thread_id,),
    )
    row = cursor.fetchone()
    if not row:
        return None

    if str(requester_user_id) not in {row[1], row[2]}:
        return None

    return row


# Builds a message payload with sender labels that preserve anonymous DM targets.
def serialize_message(row, thread_row, requester_user_id, cursor):
    message_id, sender_user_id, body, created_at = row
    _, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, _, _ = thread_row

    requester_user_id = str(requester_user_id)
    sender_user_id = str(sender_user_id)
    sender_label = get_user_display_name(cursor, sender_user_id)

    if sender_user_id != requester_user_id:
        if requester_user_id == user_a_id and sender_user_id == user_b_id and user_b_label_for_a:
            sender_label = user_b_label_for_a
        elif requester_user_id == user_b_id and sender_user_id == user_a_id and user_a_label_for_b:
            sender_label = user_a_label_for_b

    return {
        "id": str(message_id),
        "senderUserId": sender_user_id,
        "senderLabel": sender_label,
        "body": body,
        "createdAt": created_at.isoformat(),
    }


# Returns service health for monitoring and readiness checks.
@app.get("/health")
def healthcheck():
    return jsonify({"status": "ok", "service": "dms"})


# Lists DM threads visible to the authenticated user.
@app.get("/threads")
def list_threads():
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, created_at, updated_at
                FROM direct_threads
                WHERE user_a_id = %s OR user_b_id = %s
                ORDER BY updated_at DESC
                """,
                (str(user_id), str(user_id)),
            )
            threads = [serialize_thread(cursor, row, user_id) for row in cursor.fetchall()]

    return jsonify({"threads": threads})


# Creates or reuses a DM thread between two users with optional anonymous counterpart labeling.
@app.post("/threads")
def create_or_get_thread():
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    target_user_id = str(payload.get("targetUserId") or "").strip()
    target_display_name = str(payload.get("targetDisplayName") or "").strip()
    target_is_anonymous = bool(payload.get("targetIsAnonymous", False))

    if not target_user_id:
        return jsonify({"error": "targetUserId is required"}), 400

    if str(user_id) == target_user_id:
        return jsonify({"error": "Cannot message yourself"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            existing = find_thread_for_users(cursor, user_id, target_user_id)
            if existing:
                thread_id, user_a_id, user_b_id, _, _, _, _ = existing
                if target_is_anonymous and target_display_name:
                    if str(user_id) == user_a_id and target_user_id == user_b_id:
                        cursor.execute(
                            """
                            UPDATE direct_threads
                            SET user_b_label_for_a = %s,
                                updated_at = NOW()
                            WHERE id = %s
                            """,
                            (target_display_name, thread_id),
                        )
                    elif str(user_id) == user_b_id and target_user_id == user_a_id:
                        cursor.execute(
                            """
                            UPDATE direct_threads
                            SET user_a_label_for_b = %s,
                                updated_at = NOW()
                            WHERE id = %s
                            """,
                            (target_display_name, thread_id),
                        )
                    cursor.execute(
                        """
                        SELECT id, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, created_at, updated_at
                        FROM direct_threads
                        WHERE id = %s
                        """,
                        (thread_id,),
                    )
                    existing = cursor.fetchone()

                thread_payload = serialize_thread(cursor, existing, user_id)
                return jsonify({"thread": thread_payload})

            thread_id = uuid.uuid4()
            user_a_label_for_b = None
            user_b_label_for_a = target_display_name if target_is_anonymous and target_display_name else None

            cursor.execute(
                """
                INSERT INTO direct_threads (
                    id,
                    user_a_id,
                    user_b_id,
                    user_a_label_for_b,
                    user_b_label_for_a
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (thread_id, str(user_id), target_user_id, user_a_label_for_b, user_b_label_for_a),
            )
            cursor.execute(
                """
                SELECT id, user_a_id, user_b_id, user_a_label_for_b, user_b_label_for_a, created_at, updated_at
                FROM direct_threads
                WHERE id = %s
                """,
                (thread_id,),
            )
            created_row = cursor.fetchone()
            thread_payload = serialize_thread(cursor, created_row, user_id)

            return jsonify({"thread": thread_payload}), 201


# Returns paginated messages for a DM thread visible to the authenticated user.
@app.get("/threads/<thread_id>/messages")
def list_thread_messages(thread_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    limit = request.args.get("limit", type=int) or 50
    limit = max(1, min(limit, 100))

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            thread_row = get_thread_if_member(cursor, thread_id, user_id)
            if not thread_row:
                return jsonify({"error": "Thread not found"}), 404

            cursor.execute(
                """
                SELECT id, sender_user_id, body, created_at
                FROM direct_messages
                WHERE thread_id = %s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (thread_id, limit),
            )
            rows = list(reversed(cursor.fetchall()))
            messages = [serialize_message(row, thread_row, user_id, cursor) for row in rows]

    return jsonify({"messages": messages})


# Appends a message to a DM thread for the authenticated user.
@app.post("/threads/<thread_id>/messages")
def create_thread_message(thread_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    body = str(payload.get("body") or "").strip()
    if not body:
        return jsonify({"error": "body is required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            thread_row = get_thread_if_member(cursor, thread_id, user_id)
            if not thread_row:
                return jsonify({"error": "Thread not found"}), 404

            message_id = uuid.uuid4()
            cursor.execute(
                """
                INSERT INTO direct_messages (id, thread_id, sender_user_id, body)
                VALUES (%s, %s, %s, %s)
                RETURNING id, sender_user_id, body, created_at
                """,
                (message_id, thread_id, str(user_id), body),
            )
            message_row = cursor.fetchone()
            cursor.execute(
                """
                UPDATE direct_threads
                SET updated_at = NOW()
                WHERE id = %s
                """,
                (thread_id,),
            )

            message = serialize_message(message_row, thread_row, user_id, cursor)

    return jsonify({"message": message}), 201


ensure_dm_tables()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
