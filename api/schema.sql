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
