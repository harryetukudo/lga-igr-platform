-- Run once as the database owner after migrations. The application connects as igr_app, which
-- cannot UPDATE, DELETE or TRUNCATE the money and audit tables even if the app is compromised.
-- The owner role (igr_owner) is used only for migrations and is held by named people.
-- Set real passwords out of band: ALTER ROLE igr_app PASSWORD '...';
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'igr_app') THEN CREATE ROLE igr_app LOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'igr_readonly') THEN CREATE ROLE igr_readonly LOGIN; END IF;
END $$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM igr_app, igr_readonly;
GRANT USAGE ON SCHEMA public TO igr_app, igr_readonly;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO igr_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO igr_app;

-- Insert-only tables
GRANT INSERT ON ledger_entries, payments, receipts, bills, audit_log, settlement_lines, settlement_batches,
  recon_matches, exemptions, enforcement_actions, sync_events TO igr_app;
-- Insert plus controlled updates (each guarded by triggers or app rules, and audited)
GRANT INSERT, UPDATE ON payers, assets, approval_requests, objections, notifications, settings, users,
  api_clients, devices, revenue_items TO igr_app;
GRANT INSERT, UPDATE (valid) ON rates TO igr_app;              -- only closing an open-ended rate
GRANT INSERT, DELETE ON sessions TO igr_app;
GRANT INSERT ON locations, baselines TO igr_app;

-- Analysts and dashboards get a read-only role without payer contact details or secrets.
-- (PostgreSQL column privileges only narrow access when there is no table-level grant.)
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public'
           AND tablename NOT IN ('payers','sessions','api_clients','users','schema_migrations') LOOP
    EXECUTE format('GRANT SELECT ON %I TO igr_readonly', t);
  END LOOP;
END $$;
GRANT SELECT ON bill_balances, payment_allocation TO igr_readonly;
GRANT SELECT (id, payer_no, tin, payer_type, name, location_id, status, source, created_at) ON payers TO igr_readonly;
