from tenders import tasks
from tenders.pipeline import ScrapeStats


def test_beat_schedule_runs_daily_in_ist():
    sched = tasks.app.conf.beat_schedule
    assert tasks.app.conf.timezone == "Asia/Kolkata"
    assert sched["scrape-gem-daily"]["args"] == ("gem",)
    assert sched["scrape-cppp-daily"]["args"] == ("cppp",)
    for entry in sched.values():
        cron = entry["schedule"]
        assert cron.day_of_week == set(range(7)) and len(cron.hour) == 1 and len(cron.minute) == 1


def test_scrape_task_queues_extraction(monkeypatch):
    queued = []
    monkeypatch.setattr(tasks, "scrape_source", lambda *a, **k: ScrapeStats("gem", listed=5, new=2, fetched_ids=[11, 12]))
    monkeypatch.setattr(tasks, "make_store", lambda s: None)
    monkeypatch.setattr(tasks, "_sessions", lambda: None)
    monkeypatch.setattr(tasks.extract, "delay", lambda tid: queued.append(tid))
    out = tasks.scrape.apply(args=("gem",)).get()
    assert queued == [11, 12]
    assert out["new"] == 2


def test_extract_task_retries_on_rate_limit(monkeypatch):
    import anthropic
    import httpx

    resp = httpx.Response(429, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    err = anthropic.RateLimitError("slow down", response=resp, body=None)

    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise err

    monkeypatch.setattr(tasks, "extract_tender", boom)
    monkeypatch.setattr(tasks, "_sessions", lambda: None)
    monkeypatch.setattr(tasks, "_extractor", lambda: None)
    result = tasks.extract.apply(args=(1,))
    # Eager mode runs the retries inline: first try + max_retries, then gives up.
    assert len(calls) == tasks.extract.max_retries + 1
    assert result.state == "FAILURE" and isinstance(result.result, anthropic.RateLimitError)
