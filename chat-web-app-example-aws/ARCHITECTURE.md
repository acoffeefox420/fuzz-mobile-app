# Fuzz Mobile Architecture

## System Overview

```mermaid
graph TB
    subgraph Client["📱 React Native Frontend"]
        App["App.tsx<br/>Main Container"]
        Login["Login / Signup<br/>Pages"]
        Feed["Convention Feed<br/>Trending / New"]
        Composer["Post Composer"]
        Comments["Comments &<br/>Nested Replies"]
        DMs["Direct Messages"]
        Convention["Convention<br/>Selection"]
        Settings["Account Settings"]
    end

    subgraph Services["🔧 Flask Microservices<br/>EC2 Instance"]
        Auth["Auth Service<br/>Port 5001"]
        Posts["Posts Service<br/>Port 5002"]
        DM["DM Service<br/>Port 5002"]
        Conv["Conventions Service<br/>Port 5003"]
    end

    subgraph Database["💾 PostgreSQL Database"]
        Users["users<br/>id, email, display_name,<br/>species, telegram_id"]
        PostsTable["posts<br/>id, convention_id,<br/>author_user_id, body,<br/>image_url, is_anonymous"]
        CommentsTable["comments<br/>id, post_id, author_user_id,<br/>parent_comment_id, body"]
        ConventionsTable["conventions<br/>id, name, venue_name,<br/>latitude, longitude,<br/>starts_at, ends_at"]
        DMTable["direct_messages<br/>id, sender_id, recipient_id,<br/>body, is_read"]
    end

    subgraph AWS["☁️ AWS Resources"]
        EC2["EC2 Instance<br/>34.201.49.221"]
        S3["S3 Bucket<br/>Image Storage"]
        Cognito["Cognito<br/>Optional Auth"]
    end

    App -->|submitAuth| Auth
    Auth -->|verify| Users
    Auth -->|store/retrieve| Users

    App -->|loadLocationAndConventions| Conv
    Conv -->|query| ConventionsTable

    App -->|openConvention| Posts
    Posts -->|query feed| PostsTable
    Posts -->|create post| PostsTable
    Posts -->|upload image| S3

    App -->|loadComments| Posts
    Posts -->|nested query| CommentsTable
    Posts -->|upvote| CommentsTable

    App -->|openDM| DM
    DM -->|send message| DMTable
    DM -->|fetch thread| DMTable

    App -->|updateProfile| Auth
    Auth -->|update| Users

    Auth -.->|optional| Cognito
    Posts -.->|optional| S3

    Auth --- EC2
    Posts --- EC2
    DM --- EC2
    Conv --- EC2
    EC2 --- Database

    style App fill:#4CAF50,color:#fff
    style Client fill:#81C784,color:#fff
    style Services fill:#2196F3,color:#fff
    style Database fill:#FF9800,color:#fff
    style AWS fill:#9C27B0,color:#fff
```

## Data Flow

### Authentication Flow
1. User enters email/password (or Telegram ID)
2. App calls `POST /login` (or `/signup`) → Auth Service
3. Auth Service validates credentials against PostgreSQL `users` table
4. Returns JWT token + user profile
5. App stores token in AsyncStorage for subsequent requests

### Post Feed Flow
1. App fetches list of conventions (within geolocation range if enabled)
2. User selects a convention
3. App calls `GET /feed/{trending|new}?conventionId=X` → Posts Service
4. Posts Service queries `posts` table filtered by convention & timestamp
5. Posts are rendered with upvote counts and comment previews
6. User can expand post to see full comment tree

### Post Creation Flow
1. User opens Composer, writes text + optionally picks image
2. App calls `POST /posts` with body, image (as multipart), convention_id
3. Posts Service uploads image to S3 (if provided)
4. Stores post record in PostgreSQL with image URL
5. App re-fetches feed to show new post

### Comment Flow
1. User taps "Reply" or "Comment" on a post/comment
2. App calls `POST /posts/{postId}/comments` → Posts Service
3. Posts Service inserts into `comments` table (with optional parent_comment_id for nested replies)
4. App re-renders comment tree with new comment

### Direct Messages Flow
1. User navigates to Direct Messages tab
2. App fetches DM threads from DM Service
3. User selects a thread
4. App calls `GET /dm/{threadId}/messages` → DM Service
5. User types message and taps Send
6. App calls `POST /dm/{threadId}/messages` → DM Service
7. Message is stored in `direct_messages` table

## Services

### Auth Service (Port 5001)
**Endpoints:**
- `POST /signup` - Register new user (email/password)
- `POST /login` - Authenticate user
- `GET /me` - Get current authenticated user profile
- `PUT /me` - Update display name & species
- `POST /auth/telegram` - Authenticate via Telegram
- `POST /auth/send-verification-email` - Request email verification code
- `POST /auth/confirm-email` - Verify email with code
- `GET /health` - Service health check

### Posts Service (Port 5002)
**Endpoints:**
- `GET /feed/{trending|new}?conventionId=X` - Fetch posts for convention
- `POST /posts` - Create new post
- `GET /posts/{postId}/comments` - Fetch comment thread
- `POST /posts/{postId}/comments` - Add comment
- `POST /posts/{postId}/upvote` - Upvote post
- `POST /comments/{commentId}/upvote` - Upvote comment
- `GET /health` - Service health check

### Conventions Service (Port 5003)
**Endpoints:**
- `GET /conventions?lat=X&lng=Y` - List conventions near user location
- `GET /access?lat=X&lng=Y` - Check if user is within any active convention
- `POST /conventions` - Create new convention (admin)
- `GET /health` - Service health check

### DM Service (Port 5002)
**Endpoints:**
- `GET /dm/threads` - List DM threads for user
- `GET /dm/{threadId}/messages` - Fetch messages in thread
- `POST /dm/{threadId}/messages` - Send message
- `GET /health` - Service health check

## Frontend Components & State

### Main State
- `token` - JWT for authenticated requests
- `user` - Current logged-in user profile
- `conventions` - List of conventions
- `selectedConvention` - Active convention
- `posts` - Feed posts for active convention
- `feedMode` - 'trending' or 'new'
- `expandedPostId` - Currently expanded post (for nested comments)
- `dmThreads` - List of active DM conversations
- `activeDmThread` - Currently open DM thread
- `dmMessages` - Messages in active thread

### Key Functions
- `submitAuth()` - Handle login/signup
- `confirmEmailVerification()` - Verify email code
- `loadLocationAndConventions()` - Fetch conventions near user
- `openConvention()` - Select convention & load feed
- `createPost()` - Submit new post
- `addComment()` - Submit comment on post
- `upvotePost()` / `upvoteComment()` - Increment upvote count
- `sendDmMessage()` - Send direct message

## Database Schema

### users
```sql
id (SERIAL PK)
email (VARCHAR UNIQUE)
password_hash (VARCHAR)
display_name (VARCHAR UNIQUE)
species (VARCHAR) -- 'dog', 'cat', 'fox', etc.
telegram_id (BIGINT UNIQUE)
telegram_phone (VARCHAR)
email_verified (BOOLEAN)
cognito_user_sub (VARCHAR UNIQUE) -- Optional AWS Cognito integration
created_at (TIMESTAMP)
```

### conventions
```sql
id (SERIAL PK)
name (VARCHAR)
description (TEXT)
venue_name (VARCHAR)
city (VARCHAR)
latitude (DECIMAL)
longitude (DECIMAL)
radius_meters (DECIMAL) -- Geofence radius for access
starts_at (TIMESTAMP)
ends_at (TIMESTAMP)
created_at (TIMESTAMP)
```

### posts
```sql
id (SERIAL PK) -- or UUID for distributed systems
convention_id (FK → conventions)
author_user_id (FK → users)
body (TEXT)
image_url (VARCHAR) -- S3 URL if image uploaded
is_anonymous (BOOLEAN)
created_at (TIMESTAMP)
```

### comments
```sql
id (SERIAL PK)
post_id (FK → posts)
author_user_id (FK → users)
parent_comment_id (FK → comments) -- NULL for top-level, set for nested replies
body (TEXT)
is_anonymous (BOOLEAN)
created_at (TIMESTAMP)
```

### direct_messages
```sql
id (SERIAL PK)
sender_id (FK → users)
recipient_id (FK → users)
body (TEXT)
is_read (BOOLEAN)
created_at (TIMESTAMP)
```

## Technology Stack

**Frontend:**
- React Native 0.80.3
- TypeScript
- React 19.1
- Hermes JS Engine
- AsyncStorage for local persistence
- React Navigation (implicit)

**Backend:**
- Flask 2.x (Python)
- Flask-CORS for cross-origin requests
- itsdangerous for JWT token signing
- psycopg2 for PostgreSQL connections
- boto3 for AWS S3 integration
- werkzeug for file uploads

**Database:**
- PostgreSQL 12+ with UUID support (for post IDs)

**Infrastructure:**
- AWS EC2 (Ubuntu) - runs all microservices
- PostgreSQL (on EC2 or RDS)
- S3 bucket for image storage (optional)
- AWS Cognito for optional OAuth (optional)

## Deployment

All services run on a single EC2 instance (`34.201.49.221`) on different ports:
- Auth: 5001
- Posts: 5002
- DM: 5002 (shares Posts port)
- Conventions: 5003
- PostgreSQL: 5432 (internal only)

Services communicate with PostgreSQL via environment variable `DATABASE_URL`.

Mobile app reaches services via public EC2 IP with HTTP cleartext enabled on release build.

## Security Considerations

- **Authentication:** JWT tokens with configurable expiration (default 7 days)
- **Authorization:** Bearer token required for POST/PUT endpoints
- **Anonymous Posts:** Users can post/comment anonymously while still tracked server-side
- **Geofencing:** Conventions enforce location-based access (10-mile radius)
- **Email Verification:** Optional email verification for new signups
- **S3 Uploads:** Images stored in private S3 bucket with public URL (if configured)

## Future Improvements

- [ ] Implement WebSocket for real-time messaging
- [ ] Add pagination to feed & comment queries
- [ ] Cache convention data with TTL
- [ ] Implement rate limiting on posts/comments
- [ ] Add image compression before S3 upload
- [ ] Support thread-level notifications
- [ ] Add user blocking / mute functionality
- [ ] Implement admin moderation dashboard
