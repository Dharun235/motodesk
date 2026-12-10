"""Post-call memory: summaries are stored and shape the next call's context."""

from motodesk import memory, tools


def test_remember_stores_summary_and_next_call_sees_it(monkeypatch):
    monkeypatch.setattr(memory, "summarise", lambda t: {"name": "Priya", "interest": "Activa", "budget": "1 lakh",
                                                        "temperature": "warm", "summary": "Wants a white Activa.", "follow_up": ""})
    memory.remember("+917777", [("maya", "Hello"), ("caller", "Activa white irukka?")])
    context = tools.caller_context("+917777")
    assert "Priya" in context and "white Activa" in context


def test_silent_call_is_not_remembered(monkeypatch):
    monkeypatch.setattr(memory, "summarise", lambda t: 1 / 0)  # never reached: nothing to summarise
    assert memory.remember("+916666", [("maya", "Hello?")]) is None
    assert tools.caller_context("+916666").endswith("New caller.")
