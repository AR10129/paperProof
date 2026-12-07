-- M2: per-page facts from preflight (DATA_MODEL: pages). page_label/_conf are
-- filled by classify later. Rows are upserted by the preflight job (idempotent).
CREATE TABLE pages (
  document_id     text NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  page_no         int  NOT NULL CHECK (page_no >= 1),
  tenant_id       text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  width           numeric(10,2) NOT NULL CHECK (width > 0),
  height          numeric(10,2) NOT NULL CHECK (height > 0),
  rotation        smallint NOT NULL DEFAULT 0 CHECK (rotation IN (0, 90, 180, 270)),
  deskew_angle    real NOT NULL DEFAULT 0,
  page_kind       text NOT NULL CHECK (page_kind IN ('native_text', 'scanned', 'mixed')),
  blank           boolean NOT NULL DEFAULT false,
  text_coverage   real,
  image_coverage  real,
  image_key       text,
  page_label      text,
  page_label_conf real,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (document_id, page_no)
);
CREATE INDEX pages_tenant_idx ON pages (tenant_id);

ALTER TABLE pages ENABLE ROW LEVEL SECURITY;
ALTER TABLE pages FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pages
  USING (tenant_id = current_setting('app.tenant_id', true))
  WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

-- DELETE: a re-run of preflight that yields fewer pages removes the stale tail.
GRANT SELECT, INSERT, UPDATE, DELETE ON pages TO pp_app;
