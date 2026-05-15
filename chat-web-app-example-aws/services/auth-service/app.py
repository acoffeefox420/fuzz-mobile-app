# App: Fuzz Mobile + Flask Microservices
# Version: 0.1
# Author: bean the fox
# Date of Last Edit: 2026-05-14

import os
from contextlib import contextmanager

import boto3
import psycopg2
from flask import Flask, jsonify, request
from flask_cors import CORS
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://fuzz:fuzz@postgres:5432/fuzzapp",
)
JWT_SECRET = os.getenv("JWT_SECRET", "change-me")
TOKEN_MAX_AGE_SECONDS = int(os.getenv("TOKEN_MAX_AGE_SECONDS", "604800"))
PORT = int(os.getenv("PORT", "5001"))
COGNITO_USER_POOL_ID = os.getenv("COGNITO_USER_POOL_ID", "")
COGNITO_CLIENT_ID = os.getenv("COGNITO_CLIENT_ID", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
DEFAULT_SPECIES = "dog"
ALLOWED_SPECIES = {
    "dog",
    "cat",
    "fox",
    "bear",
    "rabbit",
    "lion",
    "panda",
    "monkey",
    "koala",
    "wolf",
    "pig",
    "chick",
    "frog",
    "tiger",
    "elephant",
}

app = Flask(__name__)
CORS(app)
serializer = URLSafeTimedSerializer(JWT_SECRET)


@contextmanager
# Opens a PostgreSQL connection and commits when the context exits.
def get_db_connection():
    connection = psycopg2.connect(DATABASE_URL)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


# Creates a signed auth token for a user ID.
def create_token(user_id):
    return serializer.dumps({"user_id": user_id})


# Decodes and validates an auth token, returning the user ID when valid.
def decode_token(token):
    try:
        data = serializer.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
        return data["user_id"]
    except (BadSignature, SignatureExpired):
        return None


# Extracts the bearer token from the Authorization header.
def get_bearer_token():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    return header.split(" ", 1)[1].strip()


# Ensures the users table has a species column and backfills defaults.
def ensure_user_columns():
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS species VARCHAR(32)
                """
            )
            cursor.execute(
                "UPDATE users SET species = %s WHERE species IS NULL OR species = ''",
                (DEFAULT_SPECIES,),
            )
            cursor.execute(
                """
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS authenticated_email VARCHAR(255)
                """
            )
            cursor.execute(
                """
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE
                """
            )
            cursor.execute(
                """
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS cognito_user_sub VARCHAR(255) UNIQUE
                """
            )


# Normalizes incoming species values to a supported default-safe value.
def normalize_species(species):
    candidate = (species or DEFAULT_SPECIES).strip().lower()
    return candidate if candidate in ALLOWED_SPECIES else DEFAULT_SPECIES


ensure_user_columns()


# Returns a Cognito client if configured.
def get_cognito_client():
    if COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID:
        return boto3.client("cognito-idp", region_name=AWS_REGION)
    return None


# Returns service health for monitoring and readiness checks.
@app.get("/health")
def healthcheck():
    return jsonify({"status": "ok", "service": "auth"})


# Registers a new user account and returns an auth token.
@app.post("/signup")
def signup():
    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    display_name = (payload.get("displayName") or "").strip()
    species = normalize_species(payload.get("species"))

    if not email or not password or not display_name:
        return jsonify({"error": "email, password, and displayName are required"}), 400

    cognito_client = get_cognito_client()
    cognito_user_sub = None

    if cognito_client and COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID:
        try:
            cognito_response = cognito_client.sign_up(
                ClientId=COGNITO_CLIENT_ID,
                Username=email,
                Password=password,
                UserAttributes=[
                    {"Name": "email", "Value": email},
                ],
            )
            cognito_user_sub = cognito_response["UserSub"]
        except cognito_client.exceptions.UsernameExistsException:
            return jsonify({"error": "An account with that email already exists"}), 409
        except cognito_client.exceptions.InvalidPasswordException as e:
            return jsonify({"error": f"Password does not meet requirements: {str(e)}"}), 400
        except Exception as e:
            return jsonify({"error": f"Signup error: {str(e)}"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM users WHERE email = %s OR display_name = %s",
                (email, display_name),
            )
            if cursor.fetchone():
                return jsonify({"error": "A user with that email or display name already exists"}), 409

            cursor.execute(
                """
                INSERT INTO users (email, password_hash, display_name, species, cognito_user_sub, email_verified)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, email, display_name, species, created_at
                """,
                (email, generate_password_hash(password), display_name, species, cognito_user_sub, False),
            )
            user_id, saved_email, saved_name, saved_species, created_at = cursor.fetchone()

    return jsonify(
        {
            "token": create_token(str(user_id)),
            "user": {
                "id": str(user_id),
                "email": saved_email,
                "displayName": saved_name,
                "species": saved_species,
                "createdAt": created_at.isoformat(),
                "emailVerified": False,
            },
        }
    ), 201


# Authenticates a user by email/password and returns an auth token.
@app.post("/login")
def login():
    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""

    if not email or not password:
        return jsonify({"error": "email and password are required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, email, display_name, species, created_at, password_hash, email_verified FROM users WHERE email = %s",
                (email,),
            )
            record = cursor.fetchone()

    password_hash = record[5] if record else None

    if not record or not password_hash or not check_password_hash(password_hash, password):
        return jsonify({"error": "Invalid credentials"}), 401

    email_verified = bool(record[6])

    if not email_verified:
        return jsonify({"error": "Email not verified. Check your inbox for the verification code."}), 403

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, email, display_name, species, created_at FROM users WHERE email = %s",
                (email,),
            )
            record = cursor.fetchone()

    if not record:
        return jsonify({"error": "User not found"}), 401

    user_id, saved_email, display_name, species, created_at = record

    return jsonify(
        {
            "token": create_token(str(user_id)),
            "user": {
                "id": str(user_id),
                "email": saved_email,
                "displayName": display_name,
                "species": species,
                "createdAt": created_at.isoformat(),
                "emailVerified": email_verified,
            },
        }
    )


# Returns the currently authenticated user's profile.
@app.get("/me")
def me():
    token = get_bearer_token()
    user_id = decode_token(token) if token else None
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, email, display_name, species, created_at FROM users WHERE id = %s",
                (user_id,),
            )
            record = cursor.fetchone()

    if not record:
        return jsonify({"error": "Unauthorized"}), 401

    saved_user_id, email, display_name, species, created_at = record
    return jsonify(
        {
            "user": {
                "id": str(saved_user_id),
                "email": email,
                "displayName": display_name,
                "species": species,
                "createdAt": created_at.isoformat(),
            }
        }
    )


# Updates the currently authenticated user's display name and species.
@app.put("/me")
def update_me():
    token = get_bearer_token()
    user_id = decode_token(token) if token else None
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    display_name = (payload.get("displayName") or "").strip()
    species = normalize_species(payload.get("species"))

    if not display_name:
        return jsonify({"error": "displayName is required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM users WHERE display_name = %s AND id <> %s",
                (display_name, user_id),
            )
            if cursor.fetchone():
                return jsonify({"error": "Display name already taken"}), 409

            cursor.execute(
                """
                UPDATE users
                SET display_name = %s, species = %s
                WHERE id = %s
                RETURNING id, email, display_name, species, created_at
                """,
                (display_name, species, user_id),
            )
            record = cursor.fetchone()

    if not record:
        return jsonify({"error": "Unauthorized"}), 401

    saved_user_id, email, saved_display_name, saved_species, created_at = record
    return jsonify(
        {
            "user": {
                "id": str(saved_user_id),
                "email": email,
                "displayName": saved_display_name,
                "species": saved_species,
                "createdAt": created_at.isoformat(),
            }
        }
    )


# Authenticates or creates a user via Telegram identity data.
@app.post("/auth/telegram")
def telegram_auth():
    """
    Authenticate or create a user via Telegram.
    
    Expected JSON payload:
    {
        "telegramId": <int>,
        "telegramPhone": "+1234567890",  # optional
        "displayName": "User Display Name"  # optional, used for new users
    }
    """
    payload = request.get_json(silent=True) or {}
    telegram_id = payload.get("telegramId")
    telegram_phone = (payload.get("telegramPhone") or "").strip()
    display_name = (payload.get("displayName") or "").strip()
    species = normalize_species(payload.get("species"))

    if not telegram_id:
        return jsonify({"error": "telegramId is required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            # Check if user already exists with this Telegram ID
            cursor.execute(
                "SELECT id, email, display_name, species, created_at FROM users WHERE telegram_id = %s",
                (telegram_id,),
            )
            record = cursor.fetchone()

            if record:
                # Existing user - return token
                user_id, email, saved_name, saved_species, created_at = record
                return jsonify(
                    {
                        "token": create_token(str(user_id)),
                        "user": {
                            "id": str(user_id),
                            "email": email,
                            "displayName": saved_name,
                            "species": saved_species,
                            "createdAt": created_at.isoformat(),
                        },
                    }
                ), 200

            # New user - create account
            if not display_name:
                display_name = f"TelegramUser{telegram_id}"

            # Check if display name is already taken
            cursor.execute(
                "SELECT id FROM users WHERE display_name = %s",
                (display_name,),
            )
            if cursor.fetchone():
                return jsonify({"error": "Display name already taken"}), 409

            # Create new user
            cursor.execute(
                """
                INSERT INTO users (telegram_id, telegram_phone, display_name, species)
                VALUES (%s, %s, %s, %s)
                RETURNING id, display_name, species, created_at
                """,
                (telegram_id, telegram_phone or None, display_name, species),
            )
            user_id, saved_name, saved_species, created_at = cursor.fetchone()

    return jsonify(
        {
            "token": create_token(str(user_id)),
            "user": {
                "id": str(user_id),
                "email": None,
                "displayName": saved_name,
                "species": saved_species,
                "createdAt": created_at.isoformat(),
            },
        }
    ), 201




# Sends a verification email to the user.
@app.post("/auth/send-verification-email")
def send_verification_email():
    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()

    if not email:
        return jsonify({"error": "email is required"}), 400

    cognito_client = get_cognito_client()
    if not cognito_client or not COGNITO_USER_POOL_ID:
        return jsonify({"error": "Email verification service not configured"}), 503

    try:
        cognito_client.resend_confirmation_code(
            ClientId=COGNITO_CLIENT_ID,
            Username=email,
        )
        return jsonify({"message": "Verification email sent"}), 200
    except cognito_client.exceptions.UserNotFoundException:
        return jsonify({"error": "User not found"}), 404
    except cognito_client.exceptions.InvalidParameterException:
        return jsonify({"error": "User is already verified"}), 400
    except Exception as e:
        return jsonify({"error": f"Error sending email: {str(e)}"}), 500


# Confirms email verification from Cognito callback.
@app.post("/auth/confirm-email")
def confirm_email():
    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    confirmation_code = payload.get("confirmationCode", "").strip()

    if not email or not confirmation_code:
        return jsonify({"error": "email and confirmationCode are required"}), 400

    cognito_client = get_cognito_client()
    if not cognito_client or not COGNITO_USER_POOL_ID:
        return jsonify({"error": "Email verification service not configured"}), 503

    try:
        cognito_client.confirm_sign_up(
            ClientId=COGNITO_CLIENT_ID,
            Username=email,
            ConfirmationCode=confirmation_code,
        )
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET email_verified = true, authenticated_email = %s WHERE email = %s",
                    (email, email),
                )
        return jsonify({"message": "Email verified successfully"}), 200
    except cognito_client.exceptions.InvalidParameterException:
        return jsonify({"error": "Invalid confirmation code"}), 400
    except Exception as e:
        return jsonify({"error": f"Verification error: {str(e)}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)