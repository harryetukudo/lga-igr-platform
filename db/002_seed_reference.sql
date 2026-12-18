-- Reference data. The nine heads follow the Model Harmonised Taxes and Levies Law.
-- VERIFY against the client state's enacted law before go-live: states may rename heads,
-- assign some to the state rather than the LGA, or set different collection rules.

INSERT INTO revenue_heads (code, name, description) VALUES
 ('INCOME_TAX',   'Income tax',               'Personal income tax items the LGA administers by agency/mandate (usually state-collected)'),
 ('STAMP_DUTY',   'Stamp duties',             'Stamp duties within the state/LGA remit'),
 ('PROPERTY_TAX', 'Property tax',             'Tenement rate / land use charge on landed property'),
 ('ROAD_TAX',     'Road tax',                 'Vehicle-related taxes within the remit'),
 ('HAULAGE',      'Haulage levy',             'Levy on haulage of goods; replaces many park and loading levies'),
 ('ECON_DEV',     'Economic development levy','Consolidated business/economic development levy'),
 ('HARMONISED',   'Harmonised levy',          'Consolidated levy replacing multiple fragmented LGA levies'),
 ('USER_CHARGE',  'User charge',              'Charges for a specific service actually rendered (e.g. waste, permits, signage)'),
 ('DAILY_TICKET', 'Daily ticket',             'Daily fee for traders in markets and similar locations')
ON CONFLICT (code) DO NOTHING;

INSERT INTO settings (key, value) VALUES
 ('lga_name',              '"Demo Local Government"'),
 ('state_name',            '"Demo State"'),
 ('bill_ref_prefix',       '"LG"'),
 ('require_tin_for_billing', 'false'),       -- turn on once Tax IDs are issued to the payer base
 ('tin_pattern',           '"^[0-9]{8,13}(-[0-9]{4})?$"'),
 ('receipt_verify_base_url','"http://localhost:8000/verify"'),
 ('reminder_days_before_due', '3'),
 ('defaulter_days_after_due', '0'),
 ('session_hours',         '10'),
 ('allowed_channels',      '["bank_branch","transfer","card","ussd","pos","direct_debit"]'),
 ('unsettled_alert_days',  '2')               -- payments reported but not in the bank statement after N days
ON CONFLICT (key) DO NOTHING;
