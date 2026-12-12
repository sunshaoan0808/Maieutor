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
    assert resolve_profile('', 'gpt-5').context_window == 500_000
    assert resolve_profile('', 'gpt-5').max_output == 128_000
    assert resolve_profile('', 'gpt-4o').context_window == 500_000
    assert resolve_profile('', 'gpt-4o').max_output == 128_000
    assert resolve_profile('', 'gpt-4.1-mini').context_window == 500_000
    assert resolve_profile('', 'gpt-4.1-mini').max_output == 128_000
    assert resolve_profile('', 'gemini-2.5-pro').context_window == 1_048_576
    assert resolve_profile('', 'gemini-2.5-pro').max_output == 65_536
    assert resolve_profile('', 'deepseek-v4.1-flash').context_window == 1_048_576
    assert resolve_profile('', 'deepseek-v4.1-flash').max_output == 393_216


def test_unknown_model_user_can_expand_to_two_million():
    profile = resolve_profile('https://unknown.example', 'relay-custom',
                              user={'context_window': 2_000_000, 'max_output': 1_000_000})
    assert compute_budget(profile).effective_context == 2_000_000
    assert compute_budget(profile).output_limit == 1_000_000


def test_user_cannot_inflate_observed_vendor_or_learned_hard_limit():
    profile = resolve_profile('https://relay.example', 'claude-sonnet-4-5',
                              learned={'context_window': 200_000, 'max_output': 64_000},
                              user={'context_window': 2_000_000, 'max_output': 1_000_000})
    budget = compute_budget(profile)
    assert budget.effective_context == 200_000
    assert budget.output_limit == 64_000


def test_catalog_default_applies_to_budget_and_allows_explicit_user_override():
    gpt_budget = compute_budget(resolve_profile('', 'gpt-5'))
    assert gpt_budget.effective_context == 500_000
    assert gpt_budget.output_limit == 128_000
    gemini_budget = compute_budget(resolve_profile('', 'gemini-2.5-pro'))
    assert gemini_budget.effective_context == 1_048_576
    assert gemini_budget.output_limit == 65_536
    deepseek_budget = compute_budget(resolve_profile('', 'deepseek-v4-pro'))
    assert deepseek_budget.effective_context == 1_048_576
    assert deepseek_budget.output_limit == 393_216
    custom_gpt = compute_budget(resolve_profile('', 'gpt-4.1', user={'context_window': 1_000_000, 'max_output': 65_536}))
    assert custom_gpt.effective_context == 1_000_000
    assert custom_gpt.output_limit == 65_536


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


def test_model_supports_images_covers_vision_models_and_not_text_models():
    """视觉能力判定：自研/免费视觉模型要能接图，纯文本模型必须仍被拦下。"""
    from app.ai.model_profile import model_supports_images

    vision_models = [
        'mimo-v2.6-flash-free',
        'nemotron-3.5-super-vl-free',
        'openrouter/nvidia/nemotron-3.5-super-vl:free',
        'nvidia/nemotron-3.5-super-vl-120b-a12b',
        'qwen2.5-vl-72b-instruct',
        'gpt-4o-mini',
        'claude-sonnet-4',
        'gemini-2.5-pro',
    ]
    text_models = [
        'deepseek-v4.1-flash',
        'gpt-3.5-turbo',
        'nemotron-3-nano-30b',
        'llama-3.3-70b-instruct',
    ]
    assert all(model_supports_images(m) for m in vision_models), [
        m for m in vision_models if not model_supports_images(m)
    ]
    assert not any(model_supports_images(m) for m in text_models), [
        m for m in text_models if model_supports_images(m)
    ]
