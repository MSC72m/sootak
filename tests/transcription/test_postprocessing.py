from sootak.modules.transcription.application.postprocessing import (
    DictationRoute,
    agent_invoked,
    expand_snippets,
    parse_snippets,
    resolve_dictation_route,
)


def test_snippets_apply_longest_trigger_first_at_unicode_boundaries() -> None:
    snippets = parse_snippets('{"on call": "@oncall", "call": "phone", "سوتک": "Sootak"}')
    assert expand_snippets("on call now; recall call. سوتک", snippets) == (
        "@oncall now; recall phone. Sootak"
    )


def test_invalid_snippet_config_is_ignored() -> None:
    assert parse_snippets("[]") == []
    assert parse_snippets("not json") == []


def test_route_and_agent_detection_are_explicit_and_opt_in() -> None:
    assert resolve_dictation_route(
        cleanup_enabled=True, agent_enabled=True, agent_invoked=False
    ) == DictationRoute.CLEANUP
    assert resolve_dictation_route(
        cleanup_enabled=False, agent_enabled=True, agent_invoked=True
    ) == DictationRoute.AGENT
    assert agent_invoked("Sootak, create a task", "Sootak") is True
    assert agent_invoked("please ask Sootak to create a task", "Sootak") is False
