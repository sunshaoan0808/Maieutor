from app.ai.model_profile import resolve_profile, compute_budget


def test_unknown_defaults_and_token_envelope():
    profile = resolve_profile('https://relay.example/v1', 'unknown')
    assert profile.context_window == 258_000
    assert profile.max_output == 128_000
    budget = compute_budget(profile, input_tokens=180_000, tool_tokens=2_000)
    assert budget.compress_at == 206_400
    assert budget.compact_to == 129_000
    assert budget.output_limit + 180_000 + budget.safety_margin <= budget.effective_context


def test_precedence_and_url_is_hashed():
    profile = resolve_profile('https://relay.example/v1', 'gpt-5',
                              vendor={'context_window': 300_000},
                              learned={'context_window': 100_000},
                              user={'context_window': 80_000})
    assert profile.context_window == 80_000
    assert profile.sources['context_window'] == 'user'
    assert 'relay' not in profile.base_url_hash
    assert compute_budget(profile, configured_context=120_000).effective_context == 80_000


def test_known_model_families():
    assert resolve_profile('', 'claude-sonnet-4-5-20250929').max_output == 64_000
    assert resolve_profile('', 'claude-sonnet-5').context_window == 1_000_000
    assert resolve_profile('', 'gpt-5').context_window == 400_000


def test_unknown_model_user_can_expand_to_two_million():
    profile = resolve_profile('https://unknown.example', 'relay-custom',
                              user={'context_window': 2_000_000, 'max_output': 1_000_000})
    assert compute_budget(profile).effective_context == 2_000_000
    assert compute_budget(profile).output_limit == 1_000_000


def test_user_cannot_inflate_known_model_hard_limit():
    profile = resolve_profile('https://relay.example', 'claude-sonnet-4-5',
                              user={'context_window': 2_000_000, 'max_output': 1_000_000})
    budget = compute_budget(profile)
    assert budget.effective_context == 200_000
    assert budget.output_limit == 64_000


def test_default_uses_258k_even_for_large_context_model():
    assert compute_budget(resolve_profile('', 'claude-sonnet-5')).effective_context == 258_000


def test_2026_claude_55_family_catalog():
    for name in ('claude-sonnet-5-5', 'claude-opus-5.5', 'claude-haiku-5-5', 'claude-opus-4-8'):
        profile = resolve_profile('', name)
        assert profile.model_window == 1_000_000
        assert profile.model_output == 128_000


def test_openrouter_and_google_model_catalog_metadata():
    from app.ai.model_catalog import parse_vendor_capabilities
    got = parse_vendor_capabilities([
        {'id': 'deepseek/deepseek-v4', 'context_length': 131072,
         'top_provider': {'max_completion_tokens': 32768}},
        {'name': 'gemini-3.8', 'input_token_limit': 1000000, 'output_token_limit': 65536},
        {'id': 'malformed', 'context_length': '999999999', 'output_token_limit': -1},
    ])
    assert got == {'deepseek/deepseek-v4': {'context_window': 131072, 'max_output': 32768},
                   'gemini-3.8': {'context_window': 1000000, 'max_output': 65536}}
