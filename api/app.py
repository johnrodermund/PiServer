"""EnvMonitor readings API: stores readings sent by EnvMonitor devices."""
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Path as PathParam, Query, Response, status
from pydantic import AwareDatetime, BaseModel, Field, model_validator

import db
import llm
import stats

HERE = Path(__file__).parent
DB_PATH = Path(os.environ.get("ENVMONITOR_DB", HERE / "data" / "readings.db"))
TOKEN_FILE = Path(os.environ.get("ENVMONITOR_TOKEN_FILE", HERE / "api_token"))
THRESHOLDS_PATH = Path(os.environ.get("ENVMONITOR_THRESHOLDS", HERE / "thresholds.json"))
API_TOKEN = TOKEN_FILE.read_text().strip()


@asynccontextmanager
async def lifespan(_app):
    db.init_db(DB_PATH)
    yield


app = FastAPI(title="EnvMonitor readings API", lifespan=lifespan)

# Sensor values are optional so a reading with a failed sensor is still stored.
# Ranges are not enforced: out-of-range values like pH 15.6 are evidence of a fault.
SensorValue = Optional[float]


class Reading(BaseModel):
    device: str = Field(min_length=1, max_length=64, examples=["envmonitor-1"])
    measured_at: AwareDatetime = Field(examples=["2026-11-04T18:00:00-05:00"])
    ph: SensorValue = Field(default=None, allow_inf_nan=False)
    ph_uncertainty: SensorValue = Field(default=None, allow_inf_nan=False)
    ph_adc: SensorValue = Field(default=None, allow_inf_nan=False)
    ec: SensorValue = Field(default=None, allow_inf_nan=False)
    ec_adc: SensorValue = Field(default=None, allow_inf_nan=False)
    water_temp_f: SensorValue = Field(default=None, allow_inf_nan=False)


Range = Annotated[list[float], Field(min_length=2, max_length=2)]  # NaN is rejected by stats.validate_thresholds
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class MetricLimits(BaseModel):
    valid: Range
    target: Range
    drift_per_hour: Positive
    noisy_std: Positive


class Thresholds(BaseModel):
    """Ranges and flag limits. target must sit inside valid; stats.validate_thresholds checks that."""
    ph: MetricLimits
    ec: MetricLimits
    temp: MetricLimits
    stuck_min_count: int = Field(ge=2)
    silent_intervals: int = Field(ge=1)
    default_interval_s: Positive


class EventIn(BaseModel):
    """One tank event as a device syncs it. The device is the only writer, so the newest updated_at wins."""
    device: str = Field(min_length=1, max_length=64)
    occurred_at: AwareDatetime
    origin_at: Optional[AwareDatetime] = None
    kind: Literal["topup", "feeding", "buffer", "water_change", "other", "ph_swing", "nutrients"]
    detail: Optional[Literal["di", "tap", "unknown"]] = None
    source: Literal["detected", "manual"]
    status: Literal["suggested", "confirmed", "rejected"]
    ec_before: SensorValue = Field(default=None, allow_inf_nan=False)
    ec_after: SensorValue = Field(default=None, allow_inf_nan=False)
    ph_before: SensorValue = Field(default=None, allow_inf_nan=False)
    ph_after: SensorValue = Field(default=None, allow_inf_nan=False)
    note: Optional[str] = Field(default=None, max_length=200)
    updated_at: AwareDatetime
    deleted: bool = False

    @model_validator(mode="after")
    def detail_only_for_topups(self):
        if self.detail is not None and self.kind != "topup":
            raise ValueError("detail is only for topup events")
        return self


EventUid = Annotated[str, PathParam(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")]


def require_token(authorization: Optional[str] = Header(default=None)):
    """Every endpoint except /health needs: Authorization: Bearer <token from api_token>."""
    supplied = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
    if not secrets.compare_digest(supplied.encode(), API_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="Missing or wrong API token",
                            headers={"WWW-Authenticate": "Bearer"})


def connect():
    return db.connect(DB_PATH)


def now():
    """Current UTC time; tests replace it."""
    return datetime.now(timezone.utc)


def utc_text(moment):
    """Stored timestamps are UTC text so they sort and compare correctly."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.get("/health")
def health():
    """Confirms the API is up and the database is readable. Needs no token."""
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    return {"status": "ok", "readings": count}


@app.post("/readings", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_token)])
def add_reading(reading: Reading, response: Response):
    """Stores one reading. Resending the same device and measured_at is ignored."""
    with connect() as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO readings"
            " (device, measured_at, ph, ph_uncertainty, ph_adc, ec, ec_adc, water_temp_f)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (reading.device, utc_text(reading.measured_at), reading.ph, reading.ph_uncertainty,
             reading.ph_adc, reading.ec, reading.ec_adc, reading.water_temp_f),
        )
    if cursor.rowcount == 0:
        response.status_code = status.HTTP_200_OK
        return {"stored": False, "reason": "duplicate"}
    return {"stored": True, "id": cursor.lastrowid}


@app.get("/readings", dependencies=[Depends(require_token)])
def list_readings(
    device: Optional[str] = None,
    since: Optional[AwareDatetime] = Query(default=None, description="Include readings at or after this time"),
    until: Optional[AwareDatetime] = Query(default=None, description="Include readings before this time"),
    limit: int = Query(default=100, ge=1, le=5000),
):
    """Readings matching the filters, newest first."""
    conditions, values = [], []
    if device is not None:
        conditions.append("device = ?")
        values.append(device)
    if since is not None:
        conditions.append("measured_at >= ?")
        values.append(utc_text(since))
    if until is not None:
        conditions.append("measured_at < ?")
        values.append(utc_text(until))
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    with connect() as conn:
        rows = conn.execute(f"SELECT * FROM readings{where} ORDER BY measured_at DESC LIMIT ?", (*values, limit)).fetchall()
    return [dict(row) for row in rows]


@app.get("/readings/latest", dependencies=[Depends(require_token)])
def latest_reading(device: Optional[str] = None):
    """The most recent reading, optionally for one device."""
    readings = list_readings(device=device, since=None, until=None, limit=1)
    if not readings:
        raise HTTPException(status_code=404, detail="No readings yet")
    return readings[0]


@app.get("/stats", dependencies=[Depends(require_token)])
def window_statistics(device: Optional[str] = None, window: Literal["24h", "7d", "30d"] = "24h"):
    """Statistics, flags and code-set severity for the readings in the last window."""
    end = now()
    start = end - stats.WINDOWS[window]
    with connect() as conn:
        rows = db.readings_between(conn, device, utc_text(start), utc_text(end))
    _, window_stats, flags = stats.evaluate(rows, THRESHOLDS_PATH, end)  # read each time so edits apply at once
    return {
        "device": device,
        "window": window,
        "start": utc_text(start),
        "end": utc_text(end),
        "stats": window_stats,
        "flags": flags,
        "severity": llm.severity_for([flag["id"] for flag in flags]).lower(),
    }


@app.get("/reports", dependencies=[Depends(require_token)])
def list_reports(
    device: Optional[str] = None,
    since: Optional[AwareDatetime] = Query(default=None, description="Include reports at or after this time"),
    until: Optional[AwareDatetime] = Query(default=None, description="Include reports before this time"),
    limit: int = Query(default=100, ge=1, le=1000),
):
    """LLM reviewer reports, newest first."""
    with connect() as conn:
        return db.list_reports(conn, device, since and utc_text(since), until and utc_text(until), limit)


@app.get("/reports/latest", dependencies=[Depends(require_token)])
def latest_report(device: Optional[str] = None):
    """The most recent report, optionally for one device."""
    with connect() as conn:
        reports = db.list_reports(conn, device, None, None, 1)
    if not reports:
        raise HTTPException(status_code=404, detail="No reports yet")
    return reports[0]


@app.get("/thresholds", dependencies=[Depends(require_token)])
def get_thresholds():
    """The ranges and flag limits in use: the built-in ones if the file is missing or broken."""
    return stats.effective_thresholds(THRESHOLDS_PATH)[0]


@app.put("/thresholds", dependencies=[Depends(require_token)])
def put_thresholds(thresholds: Thresholds):
    """Replaces the ranges. They apply to the next /stats request and the next review."""
    data = thresholds.model_dump()
    try:
        stats.save_thresholds(THRESHOLDS_PATH, data)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    return data


@app.put("/events/{uid}", dependencies=[Depends(require_token)])
def put_event(uid: EventUid, event: EventIn, response: Response):
    """Adds or updates one synced event. 201 when new; 200 when updated, stale, deleted or absent,
    so the device stops resending in every case."""
    record = event.model_dump()
    for key in ("occurred_at", "origin_at", "updated_at"):
        if record[key] is not None:
            record[key] = utc_text(record[key])
    record["uid"] = uid
    with connect() as conn:
        result = db.upsert_event(conn, record)
    response.status_code = status.HTTP_201_CREATED if result == "created" else status.HTTP_200_OK
    return {"result": result}


@app.get("/events", dependencies=[Depends(require_token)])
def list_events(
    device: Optional[str] = None,
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=200, ge=1, le=1000),
    include_rejected: bool = False,
):
    """Tank events in the last `days`, newest first."""
    since = utc_text(now() - timedelta(days=days))
    with connect() as conn:
        return {"events": db.list_events(conn, device, since, limit, include_rejected)}
