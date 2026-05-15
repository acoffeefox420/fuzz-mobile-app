# SQL Admin Login Guide (PostgreSQL)

This project uses PostgreSQL (via Docker), not MySQL.

## 1) Start the database container

From the `chat-web-app-example-aws` folder:

```bash
docker compose up -d postgres
```

If you want the web admin UI too:

```bash
docker compose up -d postgres adminer
```

## 2) Admin credentials and connection values

From `docker-compose.yml`, defaults are:

- Database: `fuzzapp`
- Username: `fuzz`
- Password: `fuzz`
- Host (from your machine): `localhost`
- Port: `5432`

If you set `POSTGRES_DB`, `POSTGRES_USER`, or `POSTGRES_PASSWORD` in `.env`, use those values instead.

## 3) Login as admin in Adminer (web UI)

1. Open `http://localhost:8080`
2. Fill in:
   - System: `PostgreSQL`
   - Server: `postgres` (if Adminer runs in Docker) or `localhost`
   - Username: `fuzz` (or your `POSTGRES_USER`)
   - Password: `fuzz` (or your `POSTGRES_PASSWORD`)
   - Database: `fuzzapp` (or your `POSTGRES_DB`)
3. Click **Login**.

## 4) Login as admin in terminal (`psql`)

Run inside the running PostgreSQL container:

```bash
docker compose exec postgres psql -U fuzz -d fuzzapp
```

If you changed env vars, replace `fuzz`/`fuzzapp` accordingly.

## 5) Quick admin verification commands

After login to `psql`, run:

```sql
\l
\dt
SELECT current_user, current_database();
```

## 6) Common troubleshooting

- `connection refused`:
  - PostgreSQL container is not running. Start it with `docker compose up -d postgres`.
- `password authentication failed`:
  - Credentials do not match current env vars/initialized volume.
- Wrong DB values after changing env:
  - Existing Docker volume may still have old credentials. Recreate only if safe for your data:

```bash
docker compose down -v
docker compose up -d postgres adminer
```
