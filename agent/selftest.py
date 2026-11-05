"""Offline checks of llm.py's code-side logic: no network needed."""
import os
import tempfile

import llm

FLAGS = ["ph_out_of_range", "ph_noisy"]
FACTS = [
    "pH sensor fault: pH read 15.5-15.7 in all 138 readings; valid range is 0-14.",
    "pH readings are noisy: samples fall from 831 to 249 within one reading.",
    "Water temperature normal: 73.5-75.0 F.",
    "EC steady: 243-264 uS/cm.",
]

assert llm.severity_for(FLAGS) == "ACT"
assert llm.severity_for(["ph_noisy"]) == "WATCH"
assert llm.severity_for([]) == "OK"

good = {"headline": "pH sensor fault", "summary": "pH read 15.5-15.7, outside 0-14. Temperature and EC are normal."}
assert llm.check_reply(good, "ACT", FACTS) == [], llm.check_reply(good, "ACT", FACTS)
assert "invented numbers ['1400']" in llm.check_reply({"headline": "x", "summary": "EC outside 0-1400."}, "ACT", FACTS)
assert any("different status" in p for p in llm.check_reply({"headline": "Status OK", "summary": "Fine."}, "ACT", FACTS))
assert "headline too long" in llm.check_reply({"headline": "x" * 100, "summary": "Fine."}, "ACT", FACTS)

llm.OLLAMA_URL = "http://127.0.0.1:9/api/chat"  # nothing listens here
report = llm.review(FLAGS, FACTS)
assert report["source"] == "template" and report["severity"] == "ACT" and len(report["actions"]) == 2, report

with tempfile.TemporaryDirectory() as folder:
    state = os.path.join(folder, "state.json")
    assert llm.should_call_model(FLAGS, state, now=1000)
    assert not llm.should_call_model(FLAGS, state, now=2000)
    assert llm.should_call_model(["ph_noisy"], state, now=3000)
    assert llm.should_call_model(["ph_noisy"], state, now=3000 + 86401)

print("selftest ok; offline template report:", report["headline"])
