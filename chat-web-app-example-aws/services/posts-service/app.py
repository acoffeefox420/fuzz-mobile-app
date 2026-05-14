# App: Fuzz Mobile + Flask Microservices
# Version: 0.1
# Author: bean the fox
# Date of Last Edit: 2026-05-14

import os
import uuid
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import boto3
import psycopg2
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.utils import secure_filename


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://fuzz:fuzz@postgres:5432/fuzzapp",
)
JWT_SECRET = os.getenv("JWT_SECRET", "change-me")
TOKEN_MAX_AGE_SECONDS = int(os.getenv("TOKEN_MAX_AGE_SECONDS", "604800"))
PORT = int(os.getenv("PORT", "5002"))
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_BUCKET_ARN = os.getenv("S3_BUCKET_ARN", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
PUBLIC_ASSET_BASE_URL = os.getenv("PUBLIC_ASSET_BASE_URL", "http://localhost:5002")
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/tmp/fuzz-uploads"))
SPECIES_EMOJIS = {
    "dog": "🐶",
    "cat": "🐱",
    "fox": "🦊",
    "bear": "🐻",
    "rabbit": "🐰",
    "lion": "🦁",
    "panda": "🐼",
    "monkey": "🐵",
    "koala": "🐨",
    "wolf": "🐺",
    "pig": "🐷",
    "chick": "🐥",
    "frog": "🐸",
    "tiger": "🐯",
    "elephant": "🐘",
}

app = Flask(__name__)
CORS(app)
serializer = URLSafeTimedSerializer(JWT_SECRET)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


# Ensures required schema updates for comment votes, reply nesting, and species defaults.
def ensure_comment_votes_table():
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS species VARCHAR(32)
                """
            )
            cursor.execute(
                "UPDATE users SET species = COALESCE(species, 'dog') WHERE species IS NULL OR species = ''"
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS comment_votes (
                    comment_id INTEGER REFERENCES comments(id),
                    user_id INTEGER REFERENCES users(id),
                    PRIMARY KEY (comment_id, user_id),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
                ALTER TABLE comments
                ADD COLUMN IF NOT EXISTS parent_comment_id INTEGER REFERENCES comments(id)
                """
            )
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


@contextmanager
# Opens a PostgreSQL connection and commits when the context exits.
def get_db_connection():
    connection = psycopg2.connect(DATABASE_URL)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


ensure_comment_votes_table()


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


# Resolves the active upload bucket name from environment configuration.
def get_upload_bucket_name():
    bucket_name = S3_BUCKET.strip() or S3_BUCKET_ARN.strip()
    if bucket_name.startswith("arn:aws:s3:::"):
        bucket_name = bucket_name.split("arn:aws:s3:::", 1)[1]
    return bucket_name


# Uploads a file to S3 when configured, otherwise stores it locally.
def upload_file(file_storage):
    filename = secure_filename(file_storage.filename or "upload.jpg")
    object_key = f"posts/{uuid.uuid4()}-{filename}"
    bucket_name = get_upload_bucket_name()

    if bucket_name:
        s3_client = boto3.client("s3", region_name=AWS_REGION)
        s3_client.upload_fileobj(
            file_storage.stream,
            bucket_name,
            object_key,
            ExtraArgs={"ContentType": file_storage.mimetype or "application/octet-stream"},
        )
        return {
            "bucket_name": bucket_name,
            "object_key": object_key,
            "image_url": f"https://{bucket_name}.s3.{AWS_REGION}.amazonaws.com/{object_key}",
            "mime_type": file_storage.mimetype or "application/octet-stream",
        }

    destination = UPLOAD_DIR / object_key.replace("/", "-")
    file_storage.save(destination)
    return {
        "bucket_name": None,
        "object_key": destination.name,
        "image_url": f"{PUBLIC_ASSET_BASE_URL}/uploads/{destination.name}",
        "mime_type": file_storage.mimetype or "application/octet-stream",
    }


# Maps a species name to its emoji badge.
def species_to_emoji(species):
    return SPECIES_EMOJIS.get((species or "").strip().lower(), "🐾")


# Converts a post query row into the API post payload shape.
def serialize_post_row(row):
    boops = row[10]
    booped_by_me = row[12]
    anonymous_emoji = species_to_emoji(row[9]) if row[6] else None
    return {
        "id": str(row[0]),
        "conventionId": str(row[1]),
        "authorUserId": str(row[2]),
        "authorName": "Anonymous" if row[6] else row[8],
        "anonymousSpecies": row[9] if row[6] else None,
        "anonymousEmoji": anonymous_emoji,
        "body": row[3],
        "imageUrl": row[4],
        "isAnonymous": row[6],
        "createdAt": row[5].isoformat(),
        "boops": boops,
        "upvotes": boops,
        "boopedByMe": booped_by_me,
        "commentCount": row[11],
        "trendingScore": float(row[13]) if row[13] is not None else 0.0,
    }


# Converts a comment query row into the API comment payload shape.
def serialize_comment_row(row):
    boops = row[9]
    anonymous_emoji = species_to_emoji(row[7]) if row[4] else None
    return {
        "id": str(row[0]),
        "postId": str(row[1]),
        "authorUserId": str(row[2]),
        "authorName": "Anonymous" if row[4] else row[6],
        "anonymousSpecies": row[7] if row[4] else None,
        "anonymousEmoji": anonymous_emoji,
        "body": row[3],
        "isAnonymous": row[4],
        "createdAt": row[5].isoformat(),
        "parentCommentId": str(row[8]) if row[8] is not None else None,
        "boops": boops,
        "likes": boops,
        "replies": [],
    }


# Loads posts plus nested comments for a convention feed ordering mode.
def load_feed(order_by, convention_id, user_id=None):
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT
                    p.id,
                    p.convention_id,
                    p.author_user_id,
                    p.body,
                    p.image_url,
                    p.created_at,
                    p.is_anonymous,
                    c.name,
                    u.display_name,
                    u.species,
                    COUNT(DISTINCT v.user_id) AS boops,
                    COUNT(DISTINCT cm.id) AS comment_count,
                    CASE WHEN my_vote.user_id IS NULL THEN FALSE ELSE TRUE END AS booped_by_me,
                    ((COUNT(DISTINCT v.user_id) * 4) + (COUNT(DISTINCT cm.id) * 2) + 1)
                        / GREATEST(EXTRACT(EPOCH FROM NOW() - p.created_at) / 3600, 1) AS trending_score
                FROM posts p
                INNER JOIN conventions c ON c.id = p.convention_id
                INNER JOIN users u ON u.id = p.author_user_id
                LEFT JOIN votes v ON v.post_id = p.id
                LEFT JOIN votes my_vote ON my_vote.post_id = p.id AND my_vote.user_id = %s
                LEFT JOIN comments cm ON cm.post_id = p.id
                WHERE p.convention_id = %s
                GROUP BY p.id, c.name, u.display_name, u.species, my_vote.user_id
                ORDER BY {order_by}
                LIMIT 100
                """,
                (user_id, convention_id),
            )
            posts = [serialize_post_row(row) for row in cursor.fetchall()]

            post_ids = [post["id"] for post in posts]
            comments = {}
            if post_ids:
                cursor.execute(
                    """
                    SELECT
                        cm.id,
                        cm.post_id,
                        cm.author_user_id,
                        cm.body,
                        cm.is_anonymous,
                        cm.created_at,
                        u.display_name,
                        u.species,
                        cm.parent_comment_id,
                        COUNT(DISTINCT cv.user_id) AS likes
                    FROM comments cm
                    INNER JOIN users u ON u.id = cm.author_user_id
                    LEFT JOIN comment_votes cv ON cv.comment_id = cm.id
                    WHERE cm.post_id = ANY(%s::int[])
                    GROUP BY cm.id, u.display_name, u.species
                    ORDER BY COUNT(DISTINCT cv.user_id) DESC, cm.created_at ASC
                    """,
                    (post_ids,),
                )

                comment_tree = defaultdict(dict)
                for row in cursor.fetchall():
                    serialized = serialize_comment_row(row)
                    comment_tree[serialized["postId"]][serialized["id"]] = serialized

                for post_id, post_comments in comment_tree.items():
                    top_level_comments = []
                    for comment in post_comments.values():
                        parent_id = comment["parentCommentId"]
                        if parent_id and parent_id in post_comments:
                            post_comments[parent_id]["replies"].append(comment)
                        else:
                            top_level_comments.append(comment)

                    def sort_comment_branch(comment_list):
                        comment_list.sort(key=lambda item: (-item["likes"], item["createdAt"]))
                        for comment in comment_list:
                            sort_comment_branch(comment["replies"])

                    sort_comment_branch(top_level_comments)
                    comments[post_id] = top_level_comments

    for post in posts:
        post["comments"] = comments.get(post["id"], [])
    return posts


def get_user_display_name(cursor, user_id):
    cursor.execute("SELECT display_name FROM users WHERE id::text = %s", (str(user_id),))
    record = cursor.fetchone()
    if record and record[0]:
        return record[0]
    return "Unknown User"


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


def serialize_dm_thread(cursor, row, requester_user_id):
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


def get_dm_thread_if_member(cursor, thread_id, requester_user_id):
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


def serialize_dm_message(row, thread_row, requester_user_id, cursor):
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
    return jsonify({"status": "ok", "service": "posts"})


# Serves locally stored uploaded media files in development mode.
@app.get("/uploads/<path:filename>")
def serve_upload(filename):
    return send_from_directory(UPLOAD_DIR, filename)


# Returns the chronological feed for a specific convention.
@app.get("/feed/chronological")
def chronological_feed():
    convention_id = request.args.get("conventionId")
    if not convention_id:
        return jsonify({"error": "conventionId is required"}), 400
    return jsonify({"posts": load_feed("p.created_at DESC", convention_id, get_authenticated_user_id())})


# Returns the newest-first feed for a specific convention.
@app.get("/feed/new")
def new_feed():
    convention_id = request.args.get("conventionId")
    if not convention_id:
        return jsonify({"error": "conventionId is required"}), 400
    return jsonify({"posts": load_feed("p.created_at DESC", convention_id, get_authenticated_user_id())})


# Returns the trending feed for a specific convention.
@app.get("/feed/trending")
def trending_feed():
    convention_id = request.args.get("conventionId")
    if not convention_id:
        return jsonify({"error": "conventionId is required"}), 400
    return jsonify({"posts": load_feed("trending_score DESC, p.created_at DESC", convention_id, get_authenticated_user_id())})


# Creates a new post with optional image upload.
@app.post("/posts")
def create_post():
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    convention_id = request.form.get("conventionId", "").strip()
    body = request.form.get("body", "").strip()
    is_anonymous = request.form.get("isAnonymous", "false").lower() == "true"
    image = request.files.get("image")

    if not convention_id or not body:
        return jsonify({"error": "conventionId and body are required"}), 400

    uploaded_photo = upload_file(image) if image else None
    image_url = uploaded_photo["image_url"] if uploaded_photo else None

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO posts (convention_id, author_user_id, body, image_url, is_anonymous)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, convention_id, author_user_id, body, image_url, created_at, is_anonymous
                """,
                (convention_id, user_id, body, image_url, is_anonymous),
            )
            post_id, saved_convention_id, author_user_id, saved_body, saved_image_url, created_at, saved_is_anonymous = cursor.fetchone()
            cursor.execute("SELECT display_name FROM users WHERE id = %s", (user_id,))
            display_name = cursor.fetchone()[0]

            if uploaded_photo:
                cursor.execute(
                    """
                    INSERT INTO user_photos (user_id, post_id, s3_bucket, s3_key, image_url, mime_type)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user_id,
                        post_id,
                        uploaded_photo["bucket_name"],
                        uploaded_photo["object_key"],
                        uploaded_photo["image_url"],
                        uploaded_photo["mime_type"],
                    ),
                )

    return jsonify(
        {
            "post": {
                "id": str(post_id),
                "conventionId": str(saved_convention_id),
                "authorUserId": str(author_user_id),
                "authorName": "Anonymous" if saved_is_anonymous else display_name,
                "body": saved_body,
                "imageUrl": saved_image_url,
                "isAnonymous": saved_is_anonymous,
                "createdAt": created_at.isoformat(),
                "boops": 0,
                "upvotes": 0,
                "boopedByMe": False,
                "commentCount": 0,
                "comments": [],
            }
        }
    ), 201


# Creates a top-level comment or threaded reply on a post.
@app.post("/posts/<post_id>/comments")
def create_comment(post_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    body = (payload.get("body") or "").strip()
    parent_comment_id = payload.get("parentCommentId")
    is_anonymous = bool(payload.get("isAnonymous", False))
    if not body:
        return jsonify({"error": "body is required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM posts WHERE id = %s", (post_id,))
            if not cursor.fetchone():
                return jsonify({"error": "Post not found"}), 404

            if parent_comment_id:
                cursor.execute(
                    "SELECT id FROM comments WHERE id = %s AND post_id = %s",
                    (parent_comment_id, post_id),
                )
                if not cursor.fetchone():
                    return jsonify({"error": "Parent comment not found"}), 404

            cursor.execute(
                """
                INSERT INTO comments (post_id, author_user_id, parent_comment_id, body, is_anonymous)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, post_id, author_user_id, body, is_anonymous, created_at, parent_comment_id
                """,
                (post_id, user_id, parent_comment_id, body, is_anonymous),
            )
            comment_id, saved_post_id, author_user_id, saved_body, saved_is_anonymous, created_at, saved_parent_comment_id = cursor.fetchone()
            cursor.execute("SELECT display_name FROM users WHERE id = %s", (user_id,))
            display_name = cursor.fetchone()[0]

    return jsonify(
        {
            "comment": {
                "id": str(comment_id),
                "postId": str(saved_post_id),
                "authorUserId": str(author_user_id),
                "authorName": "Anonymous" if saved_is_anonymous else display_name,
                "body": saved_body,
                "isAnonymous": saved_is_anonymous,
                "createdAt": created_at.isoformat(),
                "parentCommentId": str(saved_parent_comment_id) if saved_parent_comment_id is not None else None,
                "boops": 0,
                "likes": 0,
                "replies": [],
            }
        }
    ), 201


# Adds a boop/like to a comment by the authenticated user.
@app.post("/comments/<comment_id>/upvote")
def upvote_comment(comment_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM comments WHERE id = %s", (comment_id,))
            if not cursor.fetchone():
                return jsonify({"error": "Comment not found"}), 404

            cursor.execute(
                """
                INSERT INTO comment_votes (comment_id, user_id)
                VALUES (%s, %s)
                ON CONFLICT (comment_id, user_id) DO NOTHING
                """,
                (comment_id, user_id),
            )
            cursor.execute("SELECT COUNT(*) FROM comment_votes WHERE comment_id = %s", (comment_id,))
            boop_count = cursor.fetchone()[0]

    return jsonify({"commentId": comment_id, "boops": boop_count, "likes": boop_count})


# Toggles a boop/upvote on a post for the authenticated user.
@app.post("/posts/<post_id>/upvote")
def upvote_post(post_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM posts WHERE id = %s", (post_id,))
            if not cursor.fetchone():
                return jsonify({"error": "Post not found"}), 404

            cursor.execute(
                "SELECT 1 FROM votes WHERE post_id = %s AND user_id = %s",
                (post_id, user_id),
            )
            booped_by_me = cursor.fetchone() is not None

            if booped_by_me:
                cursor.execute(
                    "DELETE FROM votes WHERE post_id = %s AND user_id = %s",
                    (post_id, user_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO votes (post_id, user_id)
                    VALUES (%s, %s)
                    ON CONFLICT (post_id, user_id) DO NOTHING
                    """,
                    (post_id, user_id),
                )

            cursor.execute("SELECT COUNT(*) FROM votes WHERE post_id = %s", (post_id,))
            boop_count = cursor.fetchone()[0]

    return jsonify(
        {
            "postId": post_id,
            "boops": boop_count,
            "upvotes": boop_count,
            "boopedByMe": not booped_by_me,
        }
    )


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
            threads = [serialize_dm_thread(cursor, row, user_id) for row in cursor.fetchall()]

    return jsonify({"threads": threads})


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

                thread_payload = serialize_dm_thread(cursor, existing, user_id)
                return jsonify({"thread": thread_payload})

            thread_id = str(uuid.uuid4())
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
            thread_payload = serialize_dm_thread(cursor, created_row, user_id)

    return jsonify({"thread": thread_payload}), 201


@app.get("/threads/<thread_id>/messages")
def list_thread_messages(thread_id):
    user_id = get_authenticated_user_id()
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    limit = request.args.get("limit", type=int) or 50
    limit = max(1, min(limit, 100))

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            thread_row = get_dm_thread_if_member(cursor, thread_id, user_id)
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
            messages = [serialize_dm_message(row, thread_row, user_id, cursor) for row in rows]

    return jsonify({"messages": messages})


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
            thread_row = get_dm_thread_if_member(cursor, thread_id, user_id)
            if not thread_row:
                return jsonify({"error": "Thread not found"}), 404

            message_id = str(uuid.uuid4())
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

            message = serialize_dm_message(message_row, thread_row, user_id, cursor)

    return jsonify({"message": message}), 201


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)