-- One row per completed reading sent by an EnvMonitor device
CREATE TABLE IF NOT EXISTS readings (
  id             INTEGER PRIMARY KEY,
  device         TEXT NOT NULL,
  measured_at    TEXT NOT NULL,  -- device clock, converted to UTC: YYYY-MM-DDTHH:MM:SSZ
  received_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ph             REAL,
  ph_uncertainty REAL,
  ph_adc         REAL,
  ec             REAL,
  ec_adc         REAL,
  water_temp_f   REAL,
  UNIQUE (device, measured_at)  -- a resent reading is ignored, not duplicated
);
CREATE INDEX IF NOT EXISTS readings_by_time ON readings (device, measured_at);

-- One row per review the LLM step wrote (on a flag-set change or once a day)
CREATE TABLE IF NOT EXISTS reports (
  id           INTEGER PRIMARY KEY,
  device       TEXT NOT NULL,
  created_at   TEXT NOT NULL,   -- UTC, YYYY-MM-DDTHH:MM:SSZ
  window_start TEXT NOT NULL,   -- first reading covered
  window_end   TEXT NOT NULL,   -- last reading covered
  severity     TEXT NOT NULL CHECK (severity IN ('ok', 'watch', 'act')),
  flags        TEXT NOT NULL,   -- JSON list of {"id": ..., "evidence": ...}
  headline     TEXT NOT NULL,
  summary      TEXT NOT NULL,
  source       TEXT NOT NULL CHECK (source IN ('model', 'template')),
  model        TEXT,            -- e.g. qwen2.5:1.5b; NULL for template
  duration_s   REAL,
  flag_hash    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_by_time ON reports (device, created_at);
