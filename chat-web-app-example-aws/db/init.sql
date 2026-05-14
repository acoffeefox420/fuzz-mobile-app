-- Create users table with support for email and Telegram authentication
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE,
    password_hash VARCHAR(255),
    display_name VARCHAR(255) UNIQUE,
    species VARCHAR(32) DEFAULT 'dog',
    telegram_id BIGINT UNIQUE,
    telegram_phone VARCHAR(20),
    authenticated_email VARCHAR(255),
    email_verified BOOLEAN DEFAULT FALSE,
    cognito_user_sub VARCHAR(255) UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create conventions table
CREATE TABLE IF NOT EXISTS conventions (
    id SERIAL PRIMARY KEY,
    name VARCHAR(255),
    description TEXT,
    venue_name VARCHAR(255),
    city VARCHAR(255),
    latitude DECIMAL(9, 6),
    longitude DECIMAL(9, 6),
    radius_meters DECIMAL(10, 2),
    starts_at TIMESTAMP,
    ends_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create posts table
CREATE TABLE IF NOT EXISTS posts (
    id SERIAL PRIMARY KEY,
    convention_id INTEGER REFERENCES conventions(id),
    author_user_id INTEGER REFERENCES users(id),
    body TEXT,
    image_url VARCHAR(512),
    is_anonymous BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create comments table
CREATE TABLE IF NOT EXISTS comments (
    id SERIAL PRIMARY KEY,
    post_id INTEGER REFERENCES posts(id),
    author_user_id INTEGER REFERENCES users(id),
    parent_comment_id INTEGER REFERENCES comments(id),
    body TEXT,
    is_anonymous BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create votes table (one vote per user per post)
CREATE TABLE IF NOT EXISTS votes (
    post_id INTEGER REFERENCES posts(id),
    user_id INTEGER REFERENCES users(id),
    PRIMARY KEY (post_id, user_id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create uploaded photo table (tracks which user uploaded which photo and which post it belongs to)
CREATE TABLE IF NOT EXISTS user_photos (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    post_id INTEGER REFERENCES posts(id),
    s3_bucket VARCHAR(255),
    s3_key VARCHAR(512),
    image_url VARCHAR(512),
    mime_type VARCHAR(255),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create comment votes table (one like per user per comment)
CREATE TABLE IF NOT EXISTS comment_votes (
    comment_id INTEGER REFERENCES comments(id),
    user_id INTEGER REFERENCES users(id),
    PRIMARY KEY (comment_id, user_id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Insert sample conventions for testing
INSERT INTO conventions (name, venue_name, city, latitude, longitude, radius_meters, starts_at, ends_at)
VALUES 
    (
        'FuzzCon Downtown',
        'Pike Place Market, Seattle, WA',
        'Seattle',
        47.6089,
        -122.3359,
        16093.44,
        CURRENT_TIMESTAMP + INTERVAL '1 day',
        CURRENT_TIMESTAMP + INTERVAL '1 day 4 hours'
    ),
    (
        'Night Howl Expo',
        'Portland State University, Portland, OR',
        'Portland',
        45.5123,
        -122.6756,
        16093.44,
        CURRENT_TIMESTAMP + INTERVAL '2 days',
        CURRENT_TIMESTAMP + INTERVAL '2 days 4 hours'
    )
ON CONFLICT DO NOTHING;
