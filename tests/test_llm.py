"""Code-side checks of llm.py: no model or network needed."""
import llm

FLAGS = ["ph_out_of_range", "ph_noisy"]
FACTS = [
    "pH sensor fault: pH read 15.5-15.7 in all 138 readings; valid range is 0-14.",
    "pH readings are noisy: samples fall from 831 to 249 within one reading.",
    "Water temperature normal: 73.5-75.0 F.",
    "EC steady: 243-264 uS/cm.",
]


def test_severity_is_the_highest_flag():
    assert llm.severity_for(FLAGS) == "ACT"
    assert llm.severity_for(["ph_noisy"]) == "WATCH"
    assert llm.severity_for([]) == "OK"


def test_good_reply_has_no_problems():
    good = {"headline": "pH sensor fault", "summary": "pH read 15.5-15.7, outside 0-14. Temperature and EC are normal."}
    assert llm.check_reply(good, "ACT", FACTS) == []


def test_invented_numbers_are_caught():
    assert "invented numbers ['1400']" in llm.check_reply({"headline": "x", "summary": "EC outside 0-1400."}, "ACT", FACTS)


def test_different_status_is_caught():
    assert any("different status" in p for p in llm.check_reply({"headline": "Status OK", "summary": "Fine."}, "ACT", FACTS))


def test_long_headline_is_caught():
    assert "headline too long" in llm.check_reply({"headline": "x" * 100, "summary": "Fine."}, "ACT", FACTS)


def test_unreachable_model_gives_template_report(monkeypatch):
    monkeypatch.setattr(llm, "OLLAMA_URL", "http://127.0.0.1:9/api/chat")  # nothing listens here
    report = llm.review(FLAGS, FACTS)
    assert report["source"] == "template" and report["severity"] == "ACT" and len(report["actions"]) == 2


def test_model_called_on_flag_change_or_daily(tmp_path):
    state = tmp_path / "state.json"
    assert llm.should_call_model(FLAGS, state, now=1000)
    assert not llm.should_call_model(FLAGS, state, now=2000)
    assert llm.should_call_model(["ph_noisy"], state, now=3000)
    assert llm.should_call_model(["ph_noisy"], state, now=3000 + 86401)
