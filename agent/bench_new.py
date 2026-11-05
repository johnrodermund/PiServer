"""Benchmarks llm.review on the Pi: each model, with and without the few-shot example, 3 runs."""
import json
import sys

import llm

FLAGS = ["ph_out_of_range", "ph_noisy"]
FACTS = [
    "pH sensor fault: pH read 15.5-15.7 in all 138 readings; valid range is 0-14.",
    "pH readings are noisy: samples fall from 831 to 249 within one reading.",
    "Water temperature normal: 73.5-75.0 F.",
    "EC steady: 243-264 uS/cm.",
]

results = []
for model in ["qwen2.5:1.5b", "gemma3:1b"]:
    for few_shot in [False, True]:
        for run in range(1, 4):
            report = llm.review(FLAGS, FACTS, model=model, few_shot=few_shot)
            entry = {"model": model, "few_shot": few_shot, "run": run, "source": report["source"],
                     "headline": report["headline"], "summary": report["summary"], "attempts": report["attempts"]}
            results.append(entry)
            print(json.dumps({k: entry[k] for k in ("model", "few_shot", "run", "source")},),
                  [{k: a.get(k) for k in ("seconds", "load_s", "prompt_eval_s", "prompt_tokens", "eval_s", "out_tokens", "problems", "error")} for a in entry["attempts"]],
                  flush=True)
json.dump(results, open(sys.argv[1], "w"), indent=1)
print("done", flush=True)
