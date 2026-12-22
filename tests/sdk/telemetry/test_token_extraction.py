"""Tests for provider-agnostic token usage extraction."""

from rhesis.telemetry.token_extraction import extract_cache_tokens, extract_token_usage


class TestExtractTokenUsage:
    def test_openai_format(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
        assert extract_token_usage(usage) == (10, 20, 30)

    def test_anthropic_format_with_cache_tokens(self):
        usage = {
            "input_tokens": 50,
            "output_tokens": 20,
            "cache_creation_input_tokens": 1000,
            "cache_read_input_tokens": 4000,
        }
        input_tk, output_tk, total_tk = extract_token_usage(usage)
        assert input_tk == 50
        assert output_tk == 20
        assert total_tk == 50 + 20 + 1000 + 4000

    def test_anthropic_format_without_cache_tokens(self):
        usage = {"input_tokens": 50, "output_tokens": 20}
        assert extract_token_usage(usage) == (50, 20, 70)

    def test_anthropic_usage_object_keeps_cache_tokens(self):
        """A native Usage object goes through attribute extraction; cache keys must survive it."""

        class Usage:
            input_tokens = 50
            output_tokens = 20
            total_tokens = None
            cache_creation_input_tokens = 1000
            cache_read_input_tokens = 4000

        # Pre-fix, common_attrs dropped the cache keys while input/output made
        # usage_dict truthy, so the object never reached model_dump().
        assert extract_token_usage(Usage()) == (50, 20, 5070)

    def test_explicit_total_is_honored_with_cache_tokens(self):
        """An explicit provider total is used as-is: cache tokens are already inside it."""
        usage = {
            "input_tokens": 50,
            "output_tokens": 20,
            "total_tokens": 70,
            "cache_creation_input_tokens": 1000,
            "cache_read_input_tokens": 4000,
        }
        # Recomputing here would double-count cache tokens (5150 != 70).
        assert extract_token_usage(usage) == (50, 20, 70)

    def test_gemini_format(self):
        usage = {"prompt_token_count": 15, "candidates_token_count": 25}
        assert extract_token_usage(usage) == (15, 25, 40)

    def test_none_returns_zeroes(self):
        assert extract_token_usage(None) == (0, 0, 0)

    def test_cache_only_tokens(self):
        usage = {"cache_creation_input_tokens": 1000, "cache_read_input_tokens": 4000}
        assert extract_token_usage(usage) == (0, 0, 5000)


class TestRealProviderUsageObjects:
    """The usage types each provider's own client returns.

    Hand-written dicts cannot catch the bug these guard: a dict skips the
    object-flattening path entirely, which is where the counts were being dropped.
    Building the real type costs nothing at test time, needs no API key and makes no
    network call, and it fails the day a provider changes the shape underneath us.
    """

    def test_openai(self):
        from openai.types import CompletionUsage

        usage = CompletionUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30)

        assert extract_token_usage(usage) == (10, 20, 30)

    def test_anthropic(self):
        from anthropic.types import Usage

        usage = Usage(input_tokens=50, output_tokens=20)

        assert extract_token_usage(usage) == (50, 20, 70)

    def test_anthropic_keeps_cache_tokens_alongside_the_plain_ones(self):
        """Anthropic bills cache reads and writes, so they belong in the total.

        This held before the flattening rewrite too, but only because the two cache
        names had been added to the copied list by hand after they went missing once.
        It is pinned against the real type so the next Anthropic release cannot quietly
        rename them.
        """
        from anthropic.types import Usage

        usage = Usage(
            input_tokens=50,
            output_tokens=20,
            cache_creation_input_tokens=1000,
            cache_read_input_tokens=4000,
        )

        assert extract_token_usage(usage) == (50, 20, 5070)

    def test_mistral(self):
        from mistralai.models import UsageInfo

        usage = UsageInfo(prompt_tokens=11, completion_tokens=22, total_tokens=33)

        assert extract_token_usage(usage) == (11, 22, 33)

    def test_cohere_reads_the_billed_figure_not_the_raw_one(self):
        """Cohere nests its counts, and reports two of them.

        Billed is what the invoice charges, and cost is what these numbers feed. Before
        the nesting was handled at all, a Cohere call reported (0, 0, 0).
        """
        from cohere.types import Usage, UsageBilledUnits, UsageTokens

        usage = Usage(
            billed_units=UsageBilledUnits(input_tokens=7, output_tokens=3),
            tokens=UsageTokens(input_tokens=9, output_tokens=4),
        )

        assert extract_token_usage(usage) == (7, 3, 10)

    def test_google(self):
        from google.genai.types import GenerateContentResponseUsageMetadata

        usage = GenerateContentResponseUsageMetadata(
            prompt_token_count=15, candidates_token_count=25, total_token_count=40
        )

        assert extract_token_usage(usage) == (15, 25, 40)


class TestFlatteningKeepsEverything:
    """One recognised name must not hide the rest of the payload.

    This is the shape of the old bug, independent of any one provider: the copy was
    keyed off a hardcoded list, so a payload mixing a listed name with an unlisted one
    lost the second silently.
    """

    def test_a_listed_name_does_not_discard_an_unlisted_one(self):
        class Usage:
            input_tokens = 50
            output_tokens = 20
            cacheReadInputTokens = 4000  # the provider's own spelling

        assert extract_token_usage(Usage()) == (50, 20, 4070)

    def test_camel_case_keys_are_read(self):
        usage = {
            "promptTokenCount": 15,
            "candidatesTokenCount": 25,
            "totalTokenCount": 40,
        }

        assert extract_token_usage(usage) == (15, 25, 40)

    def test_a_top_level_count_beats_a_nested_one(self):
        usage = {"input_tokens": 99, "billed_units": {"input_tokens": 7, "output_tokens": 3}}

        input_tokens, output_tokens, _ = extract_token_usage(usage)

        assert (input_tokens, output_tokens) == (99, 3)

    def test_an_explicit_zero_is_reported_as_zero(self):
        assert extract_token_usage({"prompt_tokens": 7, "completion_tokens": 0}) == (7, 0, 7)

    def test_an_empty_payload_is_zeroes(self):
        assert extract_token_usage({}) == (0, 0, 0)

    def test_an_object_that_cannot_be_flattened_is_zeroes(self):
        assert extract_token_usage(object()) == (0, 0, 0)

    def test_an_attribute_that_raises_is_skipped_not_propagated(self):
        """Telemetry must not take the caller's request down with it.

        Reading an attribute can run arbitrary code, and getattr's default only
        swallows AttributeError, so a lazy property that fails for its own reasons
        used to escape into the request that was only trying to be traced.
        """

        class Usage:
            input_tokens = 50
            output_tokens = 20

            @property
            def total_tokens(self):
                raise RuntimeError("lazy load failed")

        assert extract_token_usage(Usage()) == (50, 20, 70)


class TestExtractCacheTokens:
    """Cached prompt tokens, kept apart because they are billed at their own rates.

    Writing a cache costs more than an ordinary input token and reading one costs far
    less, so they cannot be folded into the input count and priced there.
    """

    def test_anthropic_reports_both(self):
        from anthropic.types import Usage

        usage = Usage(
            input_tokens=50,
            output_tokens=20,
            cache_creation_input_tokens=1000,
            cache_read_input_tokens=4000,
        )

        assert extract_cache_tokens(usage) == (1000, 4000)

    def test_camel_case_keys_are_read(self):
        usage = {"cacheCreationInputTokens": 7, "cacheReadInputTokens": 9}

        assert extract_cache_tokens(usage) == (7, 9)

    def test_a_call_that_used_no_cache_reports_none_of_it(self):
        assert extract_cache_tokens({"prompt_tokens": 10, "completion_tokens": 5}) == (0, 0)

    def test_nothing_in_means_nothing_out(self):
        assert extract_cache_tokens(None) == (0, 0)
        assert extract_cache_tokens({}) == (0, 0)

    def test_it_agrees_with_the_total_the_other_reader_derives(self):
        """input + output + cache is what the total adds up to, by construction."""
        usage = {
            "input_tokens": 50,
            "output_tokens": 20,
            "cache_creation_input_tokens": 1000,
            "cache_read_input_tokens": 4000,
        }

        input_tokens, output_tokens, total = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert input_tokens + output_tokens + cache_write + cache_read == total


class TestOpenAICachedTokens:
    """OpenAI's prompt count includes cached tokens; its input count here does not."""

    def usage(self):
        from openai.types import CompletionUsage
        from openai.types.completion_usage import PromptTokensDetails

        return CompletionUsage(
            prompt_tokens=1000,
            completion_tokens=20,
            total_tokens=1020,
            prompt_tokens_details=PromptTokensDetails(cached_tokens=800),
        )

    def test_the_cached_count_is_reported_separately(self):
        assert extract_cache_tokens(self.usage()) == (0, 800)

    def test_real_openai_usage_normalizes_input_without_changing_total(self):
        usage = self.usage()

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert input_tokens == 200
        assert output_tokens == 20
        assert total_tokens == 1020
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_openai_dict_shape_reads_nested_cached_tokens(self):
        usage = {
            "prompt_tokens": 1000,
            "completion_tokens": 20,
            "total_tokens": 1020,
            "prompt_tokens_details": {"cached_tokens": 800},
        }

        assert extract_token_usage(usage) == (200, 20, 1020)
        assert extract_cache_tokens(usage) == (0, 800)

    def test_openai_flattened_shape_reads_top_level_cached_tokens(self):
        usage = {
            "prompt_tokens": 1000,
            "completion_tokens": 20,
            "total_tokens": 1020,
            "cached_tokens": 800,
        }

        assert extract_token_usage(usage) == (200, 20, 1020)
        assert extract_cache_tokens(usage) == (0, 800)

    def test_litellm_anthropic_shape_does_not_double_count_cache_writes(self):
        usage = {
            "prompt_tokens": 5050,
            "completion_tokens": 20,
            "total_tokens": 5070,
            "cache_creation_input_tokens": 1000,
            "cache_read_input_tokens": 4000,
            "prompt_tokens_details": {
                "cached_tokens": 4000,
                "cache_creation_tokens": 1000,
            },
        }

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, cache_write, cache_read) == (50, 1000, 4000)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_nested_usage_details_are_shared_by_both_extractors(self):
        usage = {
            "usage": {
                "prompt_tokens": 5050,
                "completion_tokens": 20,
                "total_tokens": 5070,
                "prompt_tokens_details": {
                    "cached_tokens": 4000,
                    "cache_creation_tokens": 1000,
                },
            }
        }

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, output_tokens, cache_write, cache_read) == (50, 20, 1000, 4000)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_cyclic_usage_container_does_not_recurse_forever(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 5}
        usage["usage"] = usage

        assert extract_token_usage(usage) == (10, 5, 15)


class TestLangChainUsageMetadata:
    """LangChain's input_tokens includes cached tokens, which it reports in input_token_details.

    These are the shapes langchain-openai and langchain-anthropic put on a message's
    usage_metadata, the only usage a streamed call carries.
    """

    def test_openai_cache_read_is_taken_out_of_the_input_count(self):
        usage = {
            "input_tokens": 1000,
            "output_tokens": 20,
            "total_tokens": 1020,
            "input_token_details": {"audio": 0, "cache_read": 800},
            "output_token_details": {"audio": 0, "reasoning": 0},
        }

        assert extract_token_usage(usage) == (200, 20, 1020)
        assert extract_cache_tokens(usage) == (0, 800)

    def test_anthropic_cache_write_and_read_are_both_taken_out(self):
        usage = {
            "input_tokens": 5050,
            "output_tokens": 20,
            "total_tokens": 5070,
            "input_token_details": {"cache_creation": 1000, "cache_read": 4000},
        }

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, output_tokens, total_tokens) == (50, 20, 5070)
        assert (cache_write, cache_read) == (1000, 4000)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_anthropic_writes_split_by_ttl_are_summed(self):
        # langchain-anthropic zeroes cache_creation when the API breaks writes down by TTL.
        usage = {
            "input_tokens": 5050,
            "output_tokens": 20,
            "total_tokens": 5070,
            "input_token_details": {
                "cache_read": 4000,
                "cache_creation": 0,
                "ephemeral_5m_input_tokens": 600,
                "ephemeral_1h_input_tokens": 400,
            },
        }

        assert extract_token_usage(usage) == (50, 20, 5070)
        assert extract_cache_tokens(usage) == (1000, 4000)

    def test_a_call_that_used_no_cache_is_unchanged(self):
        usage = {
            "input_tokens": 12,
            "output_tokens": 8,
            "total_tokens": 20,
            "input_token_details": {"audio": 0},
        }

        assert extract_token_usage(usage) == (12, 8, 20)
        assert extract_cache_tokens(usage) == (0, 0)

    def test_anthropic_native_usage_with_a_ttl_breakdown_is_unchanged(self):
        """Anthropic's own input_tokens excludes cached tokens, so nothing is subtracted."""
        from anthropic.types import CacheCreation, Usage

        usage = Usage(
            input_tokens=50,
            output_tokens=20,
            cache_creation_input_tokens=1000,
            cache_read_input_tokens=4000,
            cache_creation=CacheCreation(
                ephemeral_5m_input_tokens=1000, ephemeral_1h_input_tokens=0
            ),
        )

        assert extract_token_usage(usage) == (50, 20, 5070)
        assert extract_cache_tokens(usage) == (1000, 4000)


class TestGeminiCachedAndThinkingTokens:
    """Gemini's prompt_token_count includes cached_content_token_count, while
    thoughts_token_count is reported separately from candidates_token_count.
    """

    def test_real_gemini_cached_tokens_are_separated_from_input(self):
        from google.genai.types import GenerateContentResponseUsageMetadata

        usage = GenerateContentResponseUsageMetadata(
            prompt_token_count=1000,
            cached_content_token_count=800,
            candidates_token_count=20,
            total_token_count=1020,
        )

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, output_tokens, total_tokens) == (200, 20, 1020)
        assert (cache_write, cache_read) == (0, 800)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_real_gemini_thoughts_tokens_are_folded_into_output(self):
        from google.genai.types import GenerateContentResponseUsageMetadata

        usage = GenerateContentResponseUsageMetadata(
            prompt_token_count=100,
            candidates_token_count=20,
            thoughts_token_count=50,
            total_token_count=170,
        )

        assert extract_token_usage(usage) == (100, 70, 170)

    def test_real_gemini_cached_and_thoughts_tokens_together(self):
        from google.genai.types import GenerateContentResponseUsageMetadata

        usage = GenerateContentResponseUsageMetadata(
            prompt_token_count=1000,
            cached_content_token_count=600,
            candidates_token_count=20,
            thoughts_token_count=50,
            total_token_count=1070,
        )

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, output_tokens, total_tokens) == (400, 70, 1070)
        assert (cache_write, cache_read) == (0, 600)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_camel_case_gemini_dict_without_explicit_total(self):
        usage = {
            "promptTokenCount": 1000,
            "cachedContentTokenCount": 600,
            "candidatesTokenCount": 20,
            "thoughtsTokenCount": 50,
        }

        assert extract_token_usage(usage) == (400, 70, 1070)
        assert extract_cache_tokens(usage) == (0, 600)

    def test_gemini_thoughts_only_output(self):
        usage = {
            "prompt_token_count": 100,
            "candidates_token_count": 0,
            "thoughts_token_count": 50,
        }

        assert extract_token_usage(usage) == (100, 50, 150)


class TestGeminiToolUsePromptTokens:
    """Gemini's prompt_token_count omits tool_use_prompt_token_count.

    Those tokens are results from tool executions fed back as input. Google's
    total_token_count is prompt + candidates + tool-use prompt + thoughts, so
    leaving the tool-use count out shortens input and any total we compute.
    """

    def test_real_gemini_tool_use_prompt_tokens_count_as_input(self):
        from google.genai.types import GenerateContentResponseUsageMetadata

        usage = GenerateContentResponseUsageMetadata(
            prompt_token_count=100,
            candidates_token_count=20,
            tool_use_prompt_token_count=30,
            total_token_count=150,
        )

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)

        assert (input_tokens, output_tokens, total_tokens) == (130, 20, 150)
        assert input_tokens + output_tokens == total_tokens

    def test_camel_case_tool_use_without_explicit_total(self):
        usage = {
            "promptTokenCount": 100,
            "candidatesTokenCount": 20,
            "toolUsePromptTokenCount": 30,
        }

        assert extract_token_usage(usage) == (130, 20, 150)

    def test_tool_use_with_cache_and_thoughts_reconciles(self):
        usage = {
            "prompt_token_count": 1000,
            "cached_content_token_count": 600,
            "candidates_token_count": 20,
            "thoughts_token_count": 50,
            "tool_use_prompt_token_count": 40,
            "total_token_count": 1110,
        }

        input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
        cache_write, cache_read = extract_cache_tokens(usage)

        assert (input_tokens, output_tokens, total_tokens) == (440, 70, 1110)
        assert (cache_write, cache_read) == (0, 600)
        assert input_tokens + output_tokens + cache_write + cache_read == total_tokens

    def test_attribute_object_folds_tool_use_prompt_tokens(self):
        class Usage:
            prompt_token_count = 100
            candidates_token_count = 20
            tool_use_prompt_token_count = 30
            total_token_count = 150

        assert extract_token_usage(Usage()) == (130, 20, 150)

    def test_tool_use_prompt_tokens_when_prompt_count_is_zero(self):
        usage = {
            "prompt_token_count": 0,
            "candidates_token_count": 10,
            "tool_use_prompt_token_count": 30,
        }

        assert extract_token_usage(usage) == (30, 10, 40)

    def test_normalized_input_tokens_are_not_increased_by_tool_use(self):
        """A payload that already reports input_tokens has folded these, or does not use them."""
        usage = {
            "input_tokens": 130,
            "output_tokens": 20,
            "total_tokens": 150,
            "tool_use_prompt_token_count": 30,
        }

        assert extract_token_usage(usage) == (130, 20, 150)


class TestOpenAIResponsesCachedTokens:
    """The Responses API counts cached tokens inside ``input_tokens``."""

    def test_cached_tokens_are_taken_out_of_input(self):
        usage = {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 800},
            "output_tokens": 50,
        }

        assert extract_token_usage(usage) == (200, 50, 1050)
        assert extract_cache_tokens(usage) == (0, 800)

    def test_real_response_usage_object(self):
        from openai.types.responses import ResponseUsage

        usage = ResponseUsage.model_validate(
            {
                "input_tokens": 1000,
                "input_tokens_details": {"cached_tokens": 800, "cache_write_tokens": 0},
                "output_tokens": 50,
                "output_tokens_details": {"reasoning_tokens": 10},
                "total_tokens": 1050,
            }
        )

        assert extract_token_usage(usage) == (200, 50, 1050)
        assert extract_cache_tokens(usage) == (0, 800)
