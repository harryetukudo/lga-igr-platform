-- IGR Platform schema (PostgreSQL 14+)
-- Money is stored as BIGINT kobo (1 naira = 100 kobo). Never floats.
-- Tables marked APPEND-ONLY are protected by triggers: UPDATE and DELETE raise errors.
-- Mistakes are corrected with reversal entries, never by editing rows.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------- helpers
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'table % is append-only: % is not allowed (post a reversal instead)',
    TG_TABLE_NAME, TG_OP USING ERRCODE = 'P0001';
END $$;

-- Hash chain: each row stores sha256(prev_hash || canonical row text).
-- A transaction-level advisory lock serialises writers so the chain never forks.
CREATE OR REPLACE FUNCTION chain_hash() RETURNS trigger LANGUAGE plpgsql
SET timezone TO 'UTC' AS $$
DECLARE
  last_hash text;
  payload   text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext(TG_TABLE_NAME));
  EXECUTE format('SELECT hash FROM %I ORDER BY id DESC LIMIT 1', TG_TABLE_NAME) INTO last_hash;
  NEW.prev_hash := coalesce(last_hash, repeat('0', 64));
  NEW.hash := NULL;
  payload := NEW.prev_hash || '|' || (to_jsonb(NEW) - 'hash' - 'prev_hash')::text;
  NEW.hash := encode(digest(payload, 'sha256'), 'hex');
  RETURN NEW;
END $$;

-- Recompute a hash chain. Returns the first broken row id, or NULL if the chain is intact.
CREATE OR REPLACE FUNCTION verify_chain(tbl text) RETURNS TABLE(rows_checked bigint, first_bad_id bigint, head_hash text)
LANGUAGE plpgsql SET timezone TO 'UTC' AS $$
DECLARE
  r jsonb; expected_prev text := repeat('0', 64); calc text; n bigint := 0;
BEGIN
  first_bad_id := NULL;
  FOR r IN EXECUTE format('SELECT to_jsonb(t) FROM %I t ORDER BY id', tbl) LOOP
    n := n + 1;
    calc := encode(digest(expected_prev || '|' || (r - 'hash' - 'prev_hash')::text, 'sha256'), 'hex');
    IF r->>'prev_hash' <> expected_prev OR r->>'hash' <> calc THEN
      first_bad_id := (r->>'id')::bigint;
      EXIT;
    END IF;
    expected_prev := r->>'hash';
  END LOOP;
  rows_checked := n; head_hash := expected_prev;
  RETURN NEXT;
END $$;

-- ---------------------------------------------------------------- settings
CREATE TABLE settings (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- places & people
CREATE TABLE locations (
  id        bigserial PRIMARY KEY,
  name      text NOT NULL,
  kind      text NOT NULL CHECK (kind IN ('lga','ward','market','motor_park','office','street','other')),
  parent_id bigint REFERENCES locations(id),
  lat       numeric(9,6),
  lng       numeric(9,6),
  UNIQUE (parent_id, name)
);

CREATE TABLE users (
  id            bigserial PRIMARY KEY,
  username      text NOT NULL UNIQUE,
  full_name     text NOT NULL,
  password_hash text NOT NULL,
  role          text NOT NULL CHECK (role IN ('admin','revenue_officer','supervisor','field_agent','finance','auditor')),
  location_id   bigint REFERENCES locations(id),
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
  token_hash text PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);

-- Banks / payment providers / USSD aggregators that call our APIs.
CREATE TABLE api_clients (
  id          bigserial PRIMARY KEY,
  code        text NOT NULL UNIQUE,         -- e.g. 'bank_x', 'pos_y'
  name        text NOT NULL,
  secret      text NOT NULL,                -- HMAC key for webhook signatures
  channels    text[] NOT NULL,              -- channels this client may report
  active      boolean NOT NULL DEFAULT true
);

-- ---------------------------------------------------------------- payer registry
CREATE TABLE payers (
  id            bigserial PRIMARY KEY,
  payer_no      text NOT NULL UNIQUE,                 -- internal id, printed on cards
  tin           text UNIQUE,                          -- Tax ID; may be pending for informal traders (see settings)
  payer_type    text NOT NULL CHECK (payer_type IN ('individual','business','government','ngo')),
  name          text NOT NULL,
  phone         text,
  email         text,
  address       text,
  location_id   bigint REFERENCES locations(id),
  consent_sms   boolean NOT NULL DEFAULT true,
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','merged','inactive')),
  merged_into   bigint REFERENCES payers(id),
  source        text NOT NULL DEFAULT 'office' CHECK (source IN ('office','field','self_service','import')),
  client_uuid   uuid UNIQUE,                          -- idempotency key from the field app
  created_by    bigint REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX payers_name_trgm ON payers USING gin (lower(name) gin_trgm_ops);
CREATE INDEX payers_phone ON payers (phone);

-- ---------------------------------------------------------------- assets
CREATE TABLE assets (
  id           bigserial PRIMARY KEY,
  payer_id     bigint NOT NULL REFERENCES payers(id),
  asset_type   text NOT NULL CHECK (asset_type IN ('property','shop','stall','vehicle','signage','other')),
  identifier   text NOT NULL,          -- property id, shop number, plate number...
  description  text,
  attributes   jsonb NOT NULL DEFAULT '{}'::jsonb,   -- e.g. {"assessed_value_kobo": ..., "units": 2}
  location_id  bigint REFERENCES locations(id),
  lat          numeric(9,6),
  lng          numeric(9,6),
  active       boolean NOT NULL DEFAULT true,
  client_uuid  uuid UNIQUE,
  created_by   bigint REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (asset_type, identifier)
);

-- ---------------------------------------------------------------- revenue setup
CREATE TABLE revenue_heads (
  code text PRIMARY KEY,
  name text NOT NULL,
  description text
);

CREATE TABLE revenue_items (
  id            bigserial PRIMARY KEY,
  code          text NOT NULL UNIQUE,
  head_code     text NOT NULL REFERENCES revenue_heads(code),
  name          text NOT NULL,
  basis         text NOT NULL CHECK (basis IN ('flat','percent_of_value','per_unit')),
  frequency     text NOT NULL CHECK (frequency IN ('one_off','daily','monthly','quarterly','annual')),
  asset_type    text,                  -- when set, bills must reference an asset of this type
  due_days      int  NOT NULL DEFAULT 30,
  active        boolean NOT NULL DEFAULT true
);

-- Rates are versioned by effective date and cannot overlap for an item.
-- New rates go through two-person approval (see approval_requests).
CREATE TABLE rates (
  id                   bigserial PRIMARY KEY,
  item_id              bigint NOT NULL REFERENCES revenue_items(id),
  amount_kobo          bigint CHECK (amount_kobo >= 0),       -- flat / per_unit
  rate_bp              int    CHECK (rate_bp >= 0),           -- basis points, for percent_of_value
  min_kobo             bigint NOT NULL DEFAULT 0,
  penalty_bp_per_month int    NOT NULL DEFAULT 0,             -- late penalty, basis points of principal per month
  penalty_grace_days   int    NOT NULL DEFAULT 0,
  penalty_cap_bp       int    NOT NULL DEFAULT 10000,         -- cap on total penalty, bp of principal
  valid                daterange NOT NULL,
  legal_reference      text,                                  -- section of the state/LGA law or bye-law
  created_by           bigint REFERENCES users(id),
  approved_by          bigint REFERENCES users(id),
  created_at           timestamptz NOT NULL DEFAULT now(),
  EXCLUDE USING gist (item_id WITH =, valid WITH &&),
  CHECK (amount_kobo IS NOT NULL OR rate_bp IS NOT NULL)
);
-- Rates are immutable except for one thing: an open-ended rate may be closed (given an end
-- date) when a successor rate is approved. Nothing else about a rate can ever change.
CREATE OR REPLACE FUNCTION rates_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'rates cannot be deleted'; END IF;
  IF (to_jsonb(NEW) - 'valid') <> (to_jsonb(OLD) - 'valid')
     OR NOT upper_inf(OLD.valid)
     OR lower(NEW.valid) <> lower(OLD.valid)
     OR upper_inf(NEW.valid) THEN
    RAISE EXCEPTION 'rates are immutable; only an open-ended rate may be given an end date';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER rates_guard BEFORE UPDATE OR DELETE ON rates
  FOR EACH ROW EXECUTE FUNCTION rates_guard();

CREATE TABLE exemptions (
  id            bigserial PRIMARY KEY,
  item_id       bigint NOT NULL REFERENCES revenue_items(id),
  payer_id      bigint REFERENCES payers(id),
  asset_id      bigint REFERENCES assets(id),
  percent_bp    int NOT NULL CHECK (percent_bp BETWEEN 1 AND 10000),
  valid         daterange NOT NULL,
  reason        text NOT NULL,
  legal_reference text,
  requested_by  bigint REFERENCES users(id),
  approved_by   bigint REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (payer_id IS NOT NULL OR asset_id IS NOT NULL),
  CHECK (approved_by IS DISTINCT FROM requested_by)
);
CREATE TRIGGER exemptions_append_only BEFORE UPDATE OR DELETE ON exemptions
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------- bills
CREATE SEQUENCE bill_ref_seq;
CREATE SEQUENCE receipt_no_seq;
CREATE SEQUENCE payer_no_seq;

-- Pilot measurement: collections before the platform, per item per month, from old records.
CREATE TABLE baselines (
  item_id     bigint NOT NULL REFERENCES revenue_items(id),
  month       date NOT NULL CHECK (extract(day FROM month) = 1),
  amount_kobo bigint NOT NULL,
  source      text NOT NULL,
  PRIMARY KEY (item_id, month)
);

-- A bill is immutable once issued. Its balance and status come from the ledger.
CREATE TABLE bills (
  id            bigserial PRIMARY KEY,
  bill_ref      text NOT NULL UNIQUE,          -- payment reference quoted at bank/USSD/POS
  payer_id      bigint NOT NULL REFERENCES payers(id),
  asset_id      bigint REFERENCES assets(id),
  item_id       bigint NOT NULL REFERENCES revenue_items(id),
  rate_id       bigint NOT NULL REFERENCES rates(id),
  period_start  date NOT NULL,
  period_end    date NOT NULL,
  units         numeric(12,2) NOT NULL DEFAULT 1,
  gross_kobo    bigint NOT NULL CHECK (gross_kobo >= 0),
  exempt_kobo   bigint NOT NULL DEFAULT 0 CHECK (exempt_kobo >= 0),
  amount_kobo   bigint NOT NULL CHECK (amount_kobo >= 0),
  due_date      date NOT NULL,
  calc          jsonb NOT NULL,                -- how the amount was worked out (for objections/audit)
  client_uuid   uuid UNIQUE,                   -- idempotency for field app / integrations
  created_by    bigint REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (period_end >= period_start),
  CHECK (amount_kobo = gross_kobo - exempt_kobo)
);
-- One bill per payer/asset/item/period: stops double billing.
CREATE UNIQUE INDEX bills_no_duplicate ON bills (payer_id, coalesce(asset_id, 0), item_id, period_start);
CREATE TRIGGER bills_append_only BEFORE UPDATE OR DELETE ON bills
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------- payments
-- Every payment notification we receive, exactly as reported. APPEND-ONLY.
CREATE TABLE payments (
  id             bigserial PRIMARY KEY,
  client_id      bigint NOT NULL REFERENCES api_clients(id),
  provider_ref   text NOT NULL,                 -- provider's unique transaction id
  channel        text NOT NULL CHECK (channel IN ('bank_branch','transfer','card','ussd','pos','direct_debit')),
  bill_ref       text,                          -- as quoted by the payer (may be wrong)
  amount_kobo    bigint NOT NULL CHECK (amount_kobo > 0),
  paid_at        timestamptz NOT NULL,
  payer_phone    text,
  collecting_account text,                      -- government account credited
  raw            jsonb NOT NULL,
  received_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (client_id, provider_ref)              -- idempotent: replayed webhooks are ignored
);
CREATE TRIGGER payments_append_only BEFORE UPDATE OR DELETE ON payments
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------- ledger (APPEND-ONLY, HASH-CHAINED)
-- Signed amounts from the payer's point of view: + increases what they owe, - reduces it.
CREATE TABLE ledger_entries (
  id                bigserial PRIMARY KEY,
  entry_type        text NOT NULL CHECK (entry_type IN ('CHARGE','PENALTY','PAYMENT','WAIVER','REVERSAL','ALLOCATION')),
  bill_id           bigint REFERENCES bills(id),
  payer_id          bigint NOT NULL REFERENCES payers(id),
  payment_id        bigint REFERENCES payments(id),
  amount_kobo       bigint NOT NULL CHECK (amount_kobo <> 0),
  reverses_entry_id bigint UNIQUE REFERENCES ledger_entries(id),  -- each entry can be reversed once
  approval_id       bigint,
  memo              text,
  created_by        bigint REFERENCES users(id),
  created_at        timestamptz NOT NULL DEFAULT now(),
  prev_hash         text NOT NULL,
  hash              text NOT NULL,
  CHECK ((entry_type = 'REVERSAL') = (reverses_entry_id IS NOT NULL))
);
CREATE INDEX ledger_bill ON ledger_entries (bill_id);
CREATE INDEX ledger_payer ON ledger_entries (payer_id);
CREATE INDEX ledger_payment ON ledger_entries (payment_id);
CREATE TRIGGER ledger_hash BEFORE INSERT ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION chain_hash();
CREATE TRIGGER ledger_append_only BEFORE UPDATE OR DELETE ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- A reversal must exactly negate the original and belong to the same bill/payer.
CREATE OR REPLACE FUNCTION check_reversal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o ledger_entries;
BEGIN
  IF NEW.reverses_entry_id IS NOT NULL THEN
    SELECT * INTO o FROM ledger_entries WHERE id = NEW.reverses_entry_id;
    IF o.entry_type = 'REVERSAL' THEN RAISE EXCEPTION 'cannot reverse a reversal'; END IF;
    IF NEW.amount_kobo <> -o.amount_kobo OR NEW.payer_id <> o.payer_id
       OR NEW.bill_id IS DISTINCT FROM o.bill_id OR NEW.payment_id IS DISTINCT FROM o.payment_id THEN
      RAISE EXCEPTION 'reversal must exactly negate entry %', o.id;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ledger_check_reversal BEFORE INSERT ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION check_reversal();

-- Payment money can be applied at most once (net of reversals).
CREATE OR REPLACE FUNCTION check_payment_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE applied bigint; paid bigint;
BEGIN
  IF NEW.payment_id IS NOT NULL AND NEW.entry_type IN ('PAYMENT','ALLOCATION') THEN
    PERFORM pg_advisory_xact_lock(1, NEW.payment_id::int);   -- key space 1: payments
    SELECT amount_kobo INTO paid FROM payments WHERE id = NEW.payment_id;
    SELECT coalesce(-sum(amount_kobo), 0) INTO applied FROM ledger_entries
      WHERE payment_id = NEW.payment_id AND entry_type IN ('PAYMENT','ALLOCATION','REVERSAL');
    IF applied + (-NEW.amount_kobo) > paid THEN
      RAISE EXCEPTION 'payment % over-allocated (% + % > %)', NEW.payment_id, applied, -NEW.amount_kobo, paid;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ledger_check_payment BEFORE INSERT ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION check_payment_allocation();

CREATE VIEW bill_balances AS
SELECT b.id AS bill_id, b.bill_ref, b.payer_id, b.item_id, b.due_date, b.amount_kobo,
       coalesce(sum(l.amount_kobo) FILTER (WHERE l.entry_type IN ('CHARGE','PENALTY')
                OR (l.entry_type='REVERSAL' AND r.entry_type IN ('CHARGE','PENALTY'))), 0)::bigint AS charged_kobo,
       coalesce(-sum(l.amount_kobo) FILTER (WHERE l.entry_type IN ('PAYMENT','ALLOCATION')
                OR (l.entry_type='REVERSAL' AND r.entry_type IN ('PAYMENT','ALLOCATION'))), 0)::bigint AS paid_kobo,
       coalesce(-sum(l.amount_kobo) FILTER (WHERE l.entry_type = 'WAIVER'
                OR (l.entry_type='REVERSAL' AND r.entry_type = 'WAIVER')), 0)::bigint AS waived_kobo,
       coalesce(sum(l.amount_kobo), 0)::bigint AS balance_kobo
FROM bills b
LEFT JOIN ledger_entries l ON l.bill_id = b.id
LEFT JOIN ledger_entries r ON r.id = l.reverses_entry_id
GROUP BY b.id;

-- Payments not (fully) applied to any bill: the suspense account.
CREATE VIEW payment_allocation AS
SELECT p.*,
       coalesce(-sum(l.amount_kobo) FILTER (WHERE l.entry_type IN ('PAYMENT','ALLOCATION','REVERSAL')), 0)::bigint AS applied_kobo,
       p.amount_kobo - coalesce(-sum(l.amount_kobo) FILTER (WHERE l.entry_type IN ('PAYMENT','ALLOCATION','REVERSAL')), 0)::bigint AS unapplied_kobo
FROM payments p LEFT JOIN ledger_entries l ON l.payment_id = p.id
GROUP BY p.id;

-- ---------------------------------------------------------------- receipts
CREATE TABLE receipts (
  id           bigserial PRIMARY KEY,
  receipt_no   text NOT NULL UNIQUE,
  payment_id   bigint NOT NULL REFERENCES payments(id),
  bill_id      bigint REFERENCES bills(id),
  ledger_entry_id bigint NOT NULL UNIQUE REFERENCES ledger_entries(id),
  amount_kobo  bigint NOT NULL,
  payload      jsonb NOT NULL,         -- exactly what was signed
  signature    text NOT NULL,          -- Ed25519, base64url; field app verifies offline with the public key
  issued_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER receipts_append_only BEFORE UPDATE OR DELETE ON receipts
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------- notifications outbox (SMS/email)
CREATE TABLE notifications (
  id          bigserial PRIMARY KEY,
  channel     text NOT NULL CHECK (channel IN ('sms','email')),
  recipient   text NOT NULL,
  body        text NOT NULL,
  kind        text NOT NULL,
  payer_id    bigint REFERENCES payers(id),
  bill_id     bigint REFERENCES bills(id),
  status      text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','failed')),
  attempts    int NOT NULL DEFAULT 0,
  created_at  timestamptz NOT NULL DEFAULT now(),
  sent_at     timestamptz
);

-- ---------------------------------------------------------------- reconciliation
CREATE TABLE settlement_batches (
  id              bigserial PRIMARY KEY,
  bank            text NOT NULL,
  account_no      text NOT NULL,
  statement_date  date NOT NULL,
  file_sha256     text NOT NULL UNIQUE,         -- the same statement cannot be loaded twice
  uploaded_by     bigint REFERENCES users(id),
  uploaded_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE settlement_lines (
  id           bigserial PRIMARY KEY,
  batch_id     bigint NOT NULL REFERENCES settlement_batches(id),
  value_date   date NOT NULL,
  amount_kobo  bigint NOT NULL,
  bank_ref     text,
  provider_ref text,
  narration    text
);
CREATE TRIGGER settlement_lines_append_only BEFORE UPDATE OR DELETE ON settlement_lines
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

CREATE TABLE recon_matches (
  id          bigserial PRIMARY KEY,
  line_id     bigint UNIQUE REFERENCES settlement_lines(id),
  payment_id  bigint UNIQUE REFERENCES payments(id),
  method      text NOT NULL CHECK (method IN ('provider_ref','bill_ref_amount','manual')),
  matched_by  bigint REFERENCES users(id),
  matched_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- controls: two-person approval
CREATE TABLE approval_requests (
  id            bigserial PRIMARY KEY,
  kind          text NOT NULL CHECK (kind IN ('waiver','exemption','rate','reversal','allocation','payer_merge')),
  payload       jsonb NOT NULL,
  reason        text NOT NULL,
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  requested_by  bigint NOT NULL REFERENCES users(id),
  requested_at  timestamptz NOT NULL DEFAULT now(),
  decided_by    bigint REFERENCES users(id),
  decided_at    timestamptz,
  decision_note text,
  result        jsonb,
  CHECK (decided_by IS DISTINCT FROM requested_by)   -- the maker can never be the checker
);

-- ---------------------------------------------------------------- enforcement
CREATE TABLE objections (
  id           bigserial PRIMARY KEY,
  bill_id      bigint NOT NULL REFERENCES bills(id),
  payer_id     bigint NOT NULL REFERENCES payers(id),
  grounds      text NOT NULL,
  stage        text NOT NULL DEFAULT 'objection' CHECK (stage IN ('objection','appeal')),
  status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open','upheld','partly_upheld','dismissed','withdrawn')),
  filed_via    text NOT NULL DEFAULT 'office',
  filed_at     timestamptz NOT NULL DEFAULT now(),
  decided_by   bigint REFERENCES users(id),
  decided_at   timestamptz,
  decision     text,
  parent_id    bigint REFERENCES objections(id)        -- appeal of an objection decision
);

CREATE TABLE enforcement_actions (
  id          bigserial PRIMARY KEY,
  bill_id     bigint NOT NULL REFERENCES bills(id),
  action      text NOT NULL CHECK (action IN ('reminder','demand_notice','final_notice','referred_to_legal','penalty_applied')),
  note        text,
  created_by  bigint REFERENCES users(id),
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- field app sync
CREATE TABLE devices (
  id          bigserial PRIMARY KEY,
  device_code text NOT NULL UNIQUE,
  user_id     bigint NOT NULL REFERENCES users(id),
  registered_at timestamptz NOT NULL DEFAULT now(),
  active      boolean NOT NULL DEFAULT true
);

CREATE TABLE sync_events (
  client_uuid  uuid PRIMARY KEY,               -- every offline event is applied once
  device_id    bigint NOT NULL REFERENCES devices(id),
  kind         text NOT NULL,
  captured_at  timestamptz NOT NULL,
  payload      jsonb NOT NULL,
  result       jsonb,
  received_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- audit log (APPEND-ONLY, HASH-CHAINED)
CREATE TABLE audit_log (
  id         bigserial PRIMARY KEY,
  ts         timestamptz NOT NULL DEFAULT now(),
  actor_id   bigint REFERENCES users(id),
  actor      text NOT NULL,          -- username, api client code, or 'public'
  action     text NOT NULL,
  entity     text,
  entity_id  text,
  details    jsonb NOT NULL DEFAULT '{}'::jsonb,
  ip         text,
  prev_hash  text NOT NULL,
  hash       text NOT NULL
);
CREATE TRIGGER audit_hash BEFORE INSERT ON audit_log
  FOR EACH ROW EXECUTE FUNCTION chain_hash();
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- TRUNCATE bypasses row triggers, so block it too.
CREATE OR REPLACE FUNCTION forbid_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'TRUNCATE is not allowed on %', TG_TABLE_NAME; END $$;
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_log EXECUTE FUNCTION forbid_truncate();
CREATE TRIGGER ledger_no_truncate BEFORE TRUNCATE ON ledger_entries EXECUTE FUNCTION forbid_truncate();
CREATE TRIGGER payments_no_truncate BEFORE TRUNCATE ON payments EXECUTE FUNCTION forbid_truncate();
CREATE TRIGGER bills_no_truncate BEFORE TRUNCATE ON bills EXECUTE FUNCTION forbid_truncate();
CREATE TRIGGER receipts_no_truncate BEFORE TRUNCATE ON receipts EXECUTE FUNCTION forbid_truncate();
