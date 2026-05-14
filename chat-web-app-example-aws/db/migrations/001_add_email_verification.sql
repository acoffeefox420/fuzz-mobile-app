-- Migration: Add email verification support to users table
-- Date: 2026-05-14
-- Description: Adds columns for Cognito integration and email verification tracking

ALTER TABLE users
ADD COLUMN IF NOT EXISTS authenticated_email VARCHAR(255);

ALTER TABLE users
ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE;

ALTER TABLE users
ADD COLUMN IF NOT EXISTS cognito_user_sub VARCHAR(255) UNIQUE;

-- Update any existing users to be marked as verified (backward compatibility)
UPDATE users 
SET email_verified = true, authenticated_email = email 
WHERE email_verified = false AND authenticated_email IS NULL;
