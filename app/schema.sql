-- Applied by the installer as the postgres user. Safe to run again.
-- The web app and the worker log in as different roles over a Unix socket (peer
-- authentication, so there is no database password). Each role only gets what it needs.

BEGIN;

CREATE TABLE IF NOT EXISTS settings (
    key    text PRIMARY KEY,
    value  text NOT NULL
);

CREATE TABLE IF NOT EXISTS torrents (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    link        text,
    file        bytea,
    name        text NOT NULL DEFAULT '',
    hash        text,
    state       text NOT NULL DEFAULT 'queued',
    files       jsonb,                  -- the videos in it, once that is known. See contents.py
    picked      jsonb,                  -- which of them to download, as file numbers
    error       text,
    size_bytes  bigint NOT NULL DEFAULT 0,
    done_bytes  bigint NOT NULL DEFAULT 0,
    need_bytes  bigint NOT NULL DEFAULT 0,  -- disk space it takes in all. See disk.py
    rate        bigint NOT NULL DEFAULT 0,
    peers       integer NOT NULL DEFAULT 0,
    remove      boolean NOT NULL DEFAULT false,
    added_at    timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    CHECK (link IS NOT NULL OR file IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS media (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    torrent_id  uuid REFERENCES torrents ON DELETE SET NULL,
    title       text NOT NULL,
    source      text NOT NULL,
    source_subs jsonb NOT NULL DEFAULT '[]',
    position    integer NOT NULL DEFAULT 0,
    state       text NOT NULL DEFAULT 'waiting'
                CHECK (state IN ('waiting', 'converting', 'ready', 'failed')),
    slow        boolean NOT NULL DEFAULT false,     -- its picture turned out to need converting
    began_at    timestamptz,
    progress    real NOT NULL DEFAULT 0,
    error       text,
    method      text,
    duration    double precision NOT NULL DEFAULT 0,
    width       integer NOT NULL DEFAULT 0,
    height      integer NOT NULL DEFAULT 0,
    size_bytes  bigint NOT NULL DEFAULT 0,
    subs        jsonb NOT NULL DEFAULT '[]',
    quiet       jsonb NOT NULL DEFAULT '[]',    -- good moments for an intermission, in seconds
    remove      boolean NOT NULL DEFAULT false,
    added_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sessions (
    token       bytea PRIMARY KEY,      -- SHA-256 of the cookie, never the cookie
    admin       boolean NOT NULL DEFAULT false,     -- the host
    cohost      text,                   -- a co-host's name. Nothing for everyone else
    library     boolean NOT NULL DEFAULT false,
    expires_at  timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS invites (
    code        text PRIMARY KEY,
    label       text NOT NULL DEFAULT '',
    cohost      boolean NOT NULL DEFAULT false,     -- makes whoever uses it first a co-host
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rooms (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    code        text NOT NULL UNIQUE,   -- the one link that lets people in
    media_id    uuid REFERENCES media ON DELETE SET NULL,
    playing     boolean NOT NULL DEFAULT false,
    pos         double precision NOT NULL DEFAULT 0,
    at_ms       double precision NOT NULL DEFAULT 0,
    breaks      jsonb NOT NULL DEFAULT '[]',    -- intermissions to come: [[position, seconds], ...]
    plan        jsonb,                          -- the rule for every film: {"when", "length"}
    follow      text NOT NULL DEFAULT 'next',   -- what comes after an episode: next, random or off
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS members (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id     uuid NOT NULL REFERENCES rooms ON DELETE CASCADE,
    session     bytea NOT NULL REFERENCES sessions ON DELETE CASCADE,
    name        text NOT NULL,
    role        text NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer', 'mod')),
    removed     boolean NOT NULL DEFAULT false,
    UNIQUE (room_id, session)
);

-- What was said in a room. It lasts exactly as long as the room does.
CREATE TABLE IF NOT EXISTS chat (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id     uuid NOT NULL REFERENCES rooms ON DELETE CASCADE,
    member      text NOT NULL,          -- a member's id, or 'host'
    name        text NOT NULL,
    role        text NOT NULL,
    said        text NOT NULL,
    key         text                    -- made up by the page, so that a message sent twice is said once
);
CREATE INDEX IF NOT EXISTS chat_by_room ON chat (room_id, id);

-- Columns that came later, for a server that was set up before them.
ALTER TABLE media ADD COLUMN IF NOT EXISTS slow boolean NOT NULL DEFAULT false;
ALTER TABLE media ADD COLUMN IF NOT EXISTS began_at timestamptz;
ALTER TABLE media ADD COLUMN IF NOT EXISTS quiet jsonb NOT NULL DEFAULT '[]';
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS breaks jsonb NOT NULL DEFAULT '[]';
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS plan jsonb;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS follow text NOT NULL DEFAULT 'next';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS cohost text;
ALTER TABLE chat ADD COLUMN IF NOT EXISTS key text;
ALTER TABLE invites ADD COLUMN IF NOT EXISTS cohost boolean NOT NULL DEFAULT false;
ALTER TABLE torrents ADD COLUMN IF NOT EXISTS files jsonb;
ALTER TABLE torrents ADD COLUMN IF NOT EXISTS picked jsonb;
ALTER TABLE torrents ADD COLUMN IF NOT EXISTS need_bytes bigint NOT NULL DEFAULT 0;
ALTER TABLE torrents DROP CONSTRAINT IF EXISTS torrents_state_check;
ALTER TABLE torrents ADD CONSTRAINT torrents_state_check CHECK (
    state IN ('queued', 'finding', 'choosing', 'downloading', 'converting', 'failed'));

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, "blanketfort-web", "blanketfort-worker";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- The web app faces the internet. It can ask for work, but it cannot mark anything ready
-- or choose which file on disk an entry points to.
GRANT SELECT ON torrents, media TO "blanketfort-web";
GRANT INSERT (link, file, name), UPDATE (picked, remove) ON torrents TO "blanketfort-web";
GRANT UPDATE (title, remove) ON media TO "blanketfort-web";
GRANT SELECT, INSERT, UPDATE, DELETE ON settings, sessions, invites, rooms, members, chat TO "blanketfort-web";

-- The worker never sees sessions, codes, chat, or the admin passphrase hash.
GRANT SELECT, DELETE ON torrents, media TO "blanketfort-worker";
GRANT UPDATE (name, hash, state, files, picked, error, size_bytes, done_bytes, need_bytes, rate, peers, started_at)
    ON torrents TO "blanketfort-worker";
GRANT INSERT (torrent_id, title, source, source_subs, position) ON media TO "blanketfort-worker";
GRANT UPDATE (state, slow, began_at, progress, error, method, duration, width, height, size_bytes, subs, quiet)
    ON media TO "blanketfort-worker";

COMMIT;
