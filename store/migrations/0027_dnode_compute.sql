-- Ðnode 3, 4 and 7: business accounts, jobs, metering, invoices, settlements, models and datasets. Only new tables.
CREATE TABLE dnode_tenants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    daily_jobs INTEGER NOT NULL DEFAULT 200,
    credit_koinu INTEGER NOT NULL DEFAULT 5000000000,
    created_at INTEGER NOT NULL
);
CREATE TABLE dnode_service_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    prefix TEXT NOT NULL UNIQUE,
    key_hash TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    scopes TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_used_at INTEGER,
    revoked_at INTEGER
);
CREATE TABLE dnode_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    family TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    training TEXT NOT NULL DEFAULT '{}',
    evaluation TEXT NOT NULL DEFAULT '{}',
    datasets TEXT NOT NULL DEFAULT '[]',
    manifest_id TEXT,
    tenant_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft',
    approved_by INTEGER,
    created_at INTEGER NOT NULL,
    UNIQUE (name, version)
);
CREATE TABLE dnode_datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    tenant_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    license TEXT NOT NULL DEFAULT '',
    allow_training INTEGER NOT NULL DEFAULT 0,
    allow_public_models INTEGER NOT NULL DEFAULT 0,
    keep_until INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    created_at INTEGER NOT NULL,
    UNIQUE (tenant_id, name, version)
);
CREATE TABLE dnode_dataset_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id INTEGER NOT NULL,
    at INTEGER NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE dnode_runners (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    image TEXT NOT NULL,
    command TEXT NOT NULL,
    cpu INTEGER NOT NULL,
    ram_mb INTEGER NOT NULL,
    gpu INTEGER NOT NULL DEFAULT 0,
    seconds INTEGER NOT NULL,
    agree INTEGER NOT NULL DEFAULT 2,
    price_koinu INTEGER NOT NULL,
    pay_koinu INTEGER NOT NULL,
    model_id INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);
CREATE TABLE dnode_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    tenant_id INTEGER,
    runner_id INTEGER NOT NULL,
    request_key TEXT,
    private INTEGER NOT NULL DEFAULT 0,
    input BLOB,
    input_sha256 TEXT NOT NULL,
    expected_sha256 TEXT,
    output BLOB,
    output_sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    detail TEXT NOT NULL DEFAULT '',
    price_koinu INTEGER NOT NULL DEFAULT 0,
    invoice_id INTEGER,
    created_at INTEGER NOT NULL,
    finished_at INTEGER,
    expires_at INTEGER NOT NULL,
    UNIQUE (tenant_id, request_key)
);
CREATE INDEX dnode_jobs_status ON dnode_jobs(status, created_at);
CREATE TABLE dnode_job_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    node_id INTEGER NOT NULL,
    owner_address TEXT NOT NULL,
    lease_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'leased',
    progress INTEGER NOT NULL DEFAULT 0,
    output BLOB,
    output_sha256 TEXT,
    seconds INTEGER,
    detail TEXT NOT NULL DEFAULT '',
    leased_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    finished_at INTEGER
);
CREATE INDEX dnode_attempts_job ON dnode_job_attempts(job_id);
CREATE INDEX dnode_attempts_node ON dnode_job_attempts(node_id, status);
CREATE TABLE dnode_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL UNIQUE,
    job_id INTEGER NOT NULL,
    node_id INTEGER NOT NULL,
    owner_address TEXT NOT NULL,
    koinu INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'owed',
    settlement_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX dnode_usage_owner ON dnode_usage(owner_address, status);
CREATE TABLE dnode_invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT NOT NULL UNIQUE,
    tenant_id INTEGER NOT NULL,
    address TEXT NOT NULL,
    koinu INTEGER NOT NULL,
    credit_koinu INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    txid TEXT,
    created_at INTEGER NOT NULL,
    paid_at INTEGER
);
CREATE TABLE dnode_credits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    job_id INTEGER UNIQUE,
    koinu INTEGER NOT NULL,
    invoice_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE dnode_settlements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_address TEXT NOT NULL,
    koinu INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    txid TEXT,
    created_at INTEGER NOT NULL,
    paid_at INTEGER
);
CREATE TABLE dnode_payments_seen (
    txid TEXT NOT NULL,
    vout INTEGER NOT NULL,
    used_for TEXT NOT NULL,
    PRIMARY KEY (txid, vout)
);
CREATE TABLE dnode_disputes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL UNIQUE,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    answer TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    resolved_at INTEGER
);
