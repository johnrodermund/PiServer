"""Turns code-computed flags into a short owner report, using a small local LLM for wording only.

Code decides severity, causes and checks. The model only rewrites the facts into a headline and
summary, and every reply is checked; anything that fails falls back to template text.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

# The reviewer runs on the same Pi as Ollama; set OLLAMA_URL to reach one on another machine.
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat")
MODEL = "qwen2.5:1.5b"
TIMEOUT_S = 240
MAX_HEADLINE = 90
MAX_SUMMARY = 320

SEVERITY_RANK = {"OK": 0, "WATCH": 1, "ACT": 2}

# Flag id -> (severity, owner-facing cause and check). Code owns this, never the model.
FLAG_TABLE = {
    "ph_out_of_range": ("ACT", "pH probe or wiring fault; check the probe connection and recalibrate."),
    "ph_off_target": ("WATCH", "pH is outside the ideal range; check the nutrient mix and adjust pH."),
    "ph_drift": ("WATCH", "pH is moving steadily; check the nutrient mix and the probe calibration."),
    "ph_noisy": ("WATCH", "Unstable pH signal; check the probe cable and ground connection."),
    "ph_stuck": ("WATCH", "pH has not changed at all; check that the probe is in the water and connected."),
    "ph_adc_decay": ("WATCH", "pH input reads like a floating pin; check the signal wire to the board."),
    "ec_out_of_range": ("ACT", "EC probe fault; check the probe and its connection."),
    "ec_off_target": ("WATCH", "EC is outside the ideal range; check the nutrient strength."),
    "ec_drift": ("WATCH", "EC is moving steadily; check the water level and nutrient strength."),
    "ec_noisy": ("WATCH", "Unstable EC signal; check the probe cable and connection."),
    "ec_stuck": ("WATCH", "EC has not changed at all; check that the probe is in the water and connected."),
    "temp_out_of_range": ("ACT", "Temperature sensor not responding; check the DS18B20 wiring."),
    "temp_off_target": ("WATCH", "Water temperature is outside the ideal range; check the heater or room temperature."),
    "temp_drift": ("WATCH", "Water temperature is moving steadily; check the heater or room temperature."),
    "temp_noisy": ("WATCH", "Unstable temperature signal; check the DS18B20 wiring."),
    "temp_stuck": ("WATCH", "Water temperature has not changed at all; check the DS18B20 wiring."),
    "device_silent": ("WATCH", "Readings stopped arriving; check the monitor's power and Wi-Fi."),
    "thresholds_invalid": ("WATCH", "The range settings file is damaged; save the ranges again from the app."),
}

SYSTEM_PROMPT = (
    "Rewrite the facts you are given as a headline and a summary for the owner. "
    "Add nothing: no new numbers, causes or advice. Keep the status exactly as given."
)

FEW_SHOT = [
    {"role": "user", "content": (
        "Status: WATCH (set by code).\n"
        "Facts:\n"
        "- EC drifting: rose from 240 to 290 uS/cm over 24 hours.\n"
        "- pH normal: 6.1-6.3.\n"
        "Write a one-line headline and a two-sentence summary for the owner. Use only these facts."
    )},
    {"role": "assistant", "content": json.dumps({
        "headline": "EC is drifting upward",
        "summary": "EC rose from 240 to 290 uS/cm over the last 24 hours. pH stayed normal at 6.1-6.3.",
    })},
]

OPTIONS = {"temperature": 0, "seed": 42, "num_predict": 120, "num_ctx": 1024}
REPLY_FORMAT = {
    "type": "object",
    "properties": {"headline": {"type": "string"}, "summary": {"type": "string"}},
    "required": ["headline", "summary"],
}


def severity_for(flag_ids):
    """Highest severity among the flags; OK when there are none."""
    severities = [FLAG_TABLE[f][0] for f in flag_ids if f in FLAG_TABLE] or ["OK"]
    return max(severities, key=SEVERITY_RANK.get)


def build_prompt(severity, facts):
    lines = [f"Status: {severity} (set by code).", "Facts:"] + [f"- {fact}" for fact in facts]
    lines.append("Write a one-line headline and a two-sentence summary for the owner. Use only these facts.")
    return "\n".join(lines)


def numbers_in(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def check_reply(reply, severity, facts):
    """Returns a list of problems; empty means the reply can be used."""
    problems = []
    headline, summary = reply.get("headline", ""), reply.get("summary", "")
    if not headline or not summary:
        problems.append("empty headline or summary")
    if len(headline) > MAX_HEADLINE or "\n" in headline:
        problems.append("headline too long")
    if len(summary) > MAX_SUMMARY or len(re.findall(r"[.!?](?:\s|$)", summary)) > 3:
        problems.append("summary too long")
    invented = numbers_in(headline + " " + summary) - numbers_in(" ".join(facts))
    if invented:
        problems.append(f"invented numbers {sorted(invented)}")
    other_status = {s for s in SEVERITY_RANK if s != severity and re.search(rf"\b{s}\b", headline + " " + summary)}
    if other_status:
        problems.append(f"different status {sorted(other_status)}")
    return problems


def template_report(severity, flag_ids, facts):
    """Wording without the model, used when the model fails or is unreachable."""
    headline = facts[0].split(":")[0] if facts else "All readings normal"
    return {"headline": f"{severity}: {headline}", "summary": " ".join(facts[:2])}


def call_model(messages, model=MODEL):
    request = {"model": model, "messages": messages, "stream": False, "format": REPLY_FORMAT,
               "options": OPTIONS, "keep_alive": 0}
    raw = urllib.request.urlopen(
        urllib.request.Request(OLLAMA_URL, json.dumps(request).encode(), {"Content-Type": "application/json"}),
        timeout=TIMEOUT_S,
    ).read()
    data = json.loads(raw)
    timing = {
        "load_s": round(data.get("load_duration", 0) / 1e9, 1),
        "prompt_eval_s": round(data.get("prompt_eval_duration", 0) / 1e9, 1),
        "prompt_tokens": data.get("prompt_eval_count", 0),
        "eval_s": round(data.get("eval_duration", 0) / 1e9, 1),
        "out_tokens": data.get("eval_count", 0),
    }
    return json.loads(data["message"]["content"]), timing


def review(flag_ids, facts, model=MODEL, few_shot=False):
    """Report for the owner. Severity, causes and checks always come from code."""
    severity = severity_for(flag_ids)
    actions = [FLAG_TABLE[f][1] for f in flag_ids if f in FLAG_TABLE]
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if few_shot:
        messages += FEW_SHOT
    messages.append({"role": "user", "content": build_prompt(severity, facts)})

    attempts = []
    for _ in range(2):
        start = time.time()
        try:
            reply, timing = call_model(messages, model)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as error:
            attempts.append({"error": str(error), "seconds": round(time.time() - start, 1)})
            break  # unreachable or broken server: a retry won't help
        problems = check_reply(reply, severity, facts)
        attempts.append({"reply": reply, "problems": problems, "seconds": round(time.time() - start, 1), **timing})
        if not problems:
            return {"severity": severity, **reply, "actions": actions, "source": "model", "attempts": attempts}
    return {"severity": severity, **template_report(severity, flag_ids, facts), "actions": actions,
            "source": "template", "attempts": attempts}


def should_call_model(flag_ids, state_path, now=None, daily_s=86400):
    """True when the set of flags changed since the last call, or a day has passed."""
    now = now or time.time()
    digest = hashlib.sha256(",".join(sorted(flag_ids)).encode()).hexdigest()
    state_path = Path(state_path)
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if state.get("digest") == digest and now - state.get("called_at", 0) < daily_s:
        return False
    state_path.write_text(json.dumps({"digest": digest, "called_at": now}))
    return True
