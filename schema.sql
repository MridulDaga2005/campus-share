CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    pickup_location TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS borrow_requests (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id),
    borrower_id INTEGER NOT NULL REFERENCES users(id),
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'collected', 'returned', 'declined', 'cancelled')),
    pickup_code TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_loan_per_item
ON borrow_requests (item_id)
WHERE status IN ('approved', 'collected');

CREATE TABLE IF NOT EXISTS wanted_posts (
    id INTEGER PRIMARY KEY,
    posted_by INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    needed_by TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS item_photos (
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    jpeg BLOB NOT NULL
);