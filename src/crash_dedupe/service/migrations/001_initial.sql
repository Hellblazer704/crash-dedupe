CREATE TABLE projects (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    key_hash    bytea NOT NULL UNIQUE,
    -- Groups that still hold a signature. With frame_counts it gives the rarity of a frame.
    live_groups integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE groups (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id   bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'ignored')),
    regressed_at timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON groups (project_id);

-- An event points at its signature and never at a group. Merging or splitting groups therefore
-- moves a few signature rows, however many events there are, and can't race with new events.
CREATE TABLE signatures (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id  bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    group_id    bigint NOT NULL REFERENCES groups,
    fingerprint text NOT NULL,
    language    text NOT NULL,
    types       text[] NOT NULL,
    frames      text[] NOT NULL,
    message     text NOT NULL,
    example     text NOT NULL,
    event_count bigint NOT NULL DEFAULT 0,
    first_seen  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL,
    UNIQUE (project_id, fingerprint)
);
CREATE INDEX ON signatures (group_id);

CREATE TABLE events (
    project_id   bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    event_id     text NOT NULL,
    signature_id bigint NOT NULL REFERENCES signatures ON DELETE CASCADE,
    occurred_at  timestamptz NOT NULL,
    message      text NOT NULL,
    release      text,
    environment  text,
    PRIMARY KEY (project_id, event_id)
);
CREATE INDEX ON events (signature_id, occurred_at DESC);

-- The inverted index that candidate retrieval reads: which signatures contain a frame?
CREATE TABLE postings (
    project_id   bigint NOT NULL,
    frame_hash   bigint NOT NULL,
    signature_id bigint NOT NULL REFERENCES signatures ON DELETE CASCADE,
    PRIMARY KEY (project_id, frame_hash, signature_id)
);
CREATE INDEX ON postings (signature_id);
-- How many groups contain a frame. `ingest.count_frames` keeps it exact when signatures move.
CREATE TABLE frame_counts (
    project_id bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    frame_hash bigint NOT NULL,
    groups     integer NOT NULL,
    PRIMARY KEY (project_id, frame_hash)
);

-- Every change to what belongs together, by a worker or a person. Rows are only ever added.
CREATE TABLE decisions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id  bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('attach', 'merge', 'split', 'undo')),
    actor       text NOT NULL,
    score       double precision,
    explanation jsonb,
    undoes      bigint UNIQUE REFERENCES decisions,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON decisions (project_id, id DESC);

CREATE TABLE moves (
    decision_id  bigint NOT NULL REFERENCES decisions ON DELETE CASCADE,
    signature_id bigint NOT NULL REFERENCES signatures ON DELETE CASCADE,
    from_group   bigint REFERENCES groups,
    to_group     bigint NOT NULL REFERENCES groups,
    PRIMARY KEY (decision_id, signature_id)
);
CREATE INDEX ON moves (signature_id, decision_id DESC);

-- Pairs of groups that a person said are different bugs. a_group < b_group.
CREATE TABLE separations (
    a_group bigint NOT NULL REFERENCES groups ON DELETE CASCADE,
    b_group bigint NOT NULL REFERENCES groups ON DELETE CASCADE,
    PRIMARY KEY (a_group, b_group),
    CHECK (a_group < b_group)
);
CREATE INDEX ON separations (b_group);

CREATE TABLE suggestions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id   bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    signature_id bigint NOT NULL REFERENCES signatures ON DELETE CASCADE,
    candidate_id bigint NOT NULL REFERENCES signatures ON DELETE CASCADE,
    score        double precision NOT NULL,
    explanation  jsonb NOT NULL,
    status       text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'accepted', 'rejected')),
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON suggestions (project_id, score DESC) WHERE status = 'pending';

CREATE TABLE dead_letters (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payload    text NOT NULL,
    error      text NOT NULL,
    deliveries integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
