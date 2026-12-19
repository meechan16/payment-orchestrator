CREATE TABLE merchants (
  id             text PRIMARY KEY,
  name           text NOT NULL,
  api_key_hash   text NOT NULL UNIQUE,
  webhook_url    text,
  webhook_secret text NOT NULL
);

CREATE TABLE payments (
  id              text PRIMARY KEY,
  merchant_id     text NOT NULL REFERENCES merchants,
  amount          bigint NOT NULL CHECK (amount > 0),          -- minor units (paise, cents)
  currency        char(3) NOT NULL,
  payment_method  text NOT NULL,
  description     text,
  status          text NOT NULL DEFAULT 'created' CHECK (status IN
    ('created','processing','requires_review','succeeded','failed','canceled','partially_refunded','refunded')),
  provider        text,
  failure_code    text,
  refunded_amount bigint NOT NULL DEFAULT 0 CHECK (refunded_amount BETWEEN 0 AND amount),
  version         int NOT NULL DEFAULT 1,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON payments (merchant_id, created_at DESC);

-- Stored in the same transaction as the work it guards, so a key exists if and only if the work does.
CREATE TABLE idempotency_keys (
  merchant_id   text NOT NULL REFERENCES merchants,
  key           text NOT NULL,
  request_hash  text NOT NULL,
  status_code   int,
  response      jsonb,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (merchant_id, key)
);

CREATE TABLE attempts (
  id           text PRIMARY KEY,                                -- also the provider's idempotency key
  payment_id   text NOT NULL REFERENCES payments,
  seq          int NOT NULL,
  provider     text NOT NULL,
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','unknown','succeeded','declined','failed')),
  sends        int NOT NULL DEFAULT 1,
  provider_ref text,
  error        text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (payment_id, seq)
);
-- The double-charge guard. While one attempt might have taken money, the database refuses a second.
CREATE UNIQUE INDEX one_live_attempt ON attempts (payment_id)
  WHERE status IN ('pending','unknown','succeeded');

CREATE TABLE refunds (
  id           text PRIMARY KEY,
  payment_id   text NOT NULL REFERENCES payments,
  amount       bigint NOT NULL CHECK (amount > 0),
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','succeeded','failed')),
  sends        int NOT NULL DEFAULT 0,
  provider_ref text,
  error        text,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON refunds (payment_id);

-- Double-entry ledger: positive = debit, negative = credit. Every transaction must sum to zero.
CREATE TABLE ledger_entries (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  txn        text NOT NULL,                                     -- attempt id or refund id
  account    text NOT NULL,
  amount     bigint NOT NULL CHECK (amount <> 0),
  currency   char(3) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (txn, account)
);
CREATE FUNCTION ledger_must_balance() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT sum(amount) FROM ledger_entries WHERE txn = NEW.txn) <> 0 THEN
    RAISE EXCEPTION 'ledger transaction % does not balance', NEW.txn;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER ledger_balanced AFTER INSERT ON ledger_entries
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ledger_must_balance();

CREATE TABLE events (
  id         text PRIMARY KEY,
  seq        bigint GENERATED ALWAYS AS IDENTITY,
  payment_id text NOT NULL REFERENCES payments,
  type       text NOT NULL,
  data       jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ON events (payment_id, seq);

CREATE TABLE webhook_deliveries (
  id           text PRIMARY KEY,
  event_id     text NOT NULL UNIQUE REFERENCES events,
  merchant_id  text NOT NULL REFERENCES merchants,
  body         text NOT NULL,
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','delivered','dead')),
  attempts     int NOT NULL DEFAULT 0,
  last_error   text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  delivered_at timestamptz
);

-- The queue lives in Postgres so a job commits (or rolls back) together with the state change that needs it.
CREATE TABLE jobs (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL,
  ref          text NOT NULL,
  run_at       timestamptz NOT NULL DEFAULT now(),
  locked_until timestamptz,
  claims       int NOT NULL DEFAULT 0,                          -- fencing token
  done         boolean NOT NULL DEFAULT false,
  last_error   text
);
CREATE INDEX jobs_ready ON jobs (run_at) WHERE NOT done;
