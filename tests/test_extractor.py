"""Tests for core/extractor.py (knowledge card)."""
from unittest.mock import patch, MagicMock
from core.extractor import (
    generate_knowledge_card, MAX_INPUT_CHARS, MIN_OUTPUT_TOKENS,
)


class TestGenerateKnowledgeCard:
    def test_returns_markdown_string(self):
        with patch('core.extractor.LLMClient') as mock_client_class:
            mock_client = MagicMock()
            mock_client.chat.return_value = "# 1. 一句话总结\n\n这篇论文..."
            mock_client_class.return_value = mock_client
            result = generate_knowledge_card("Paper text here.")
        assert isinstance(result, str)
        assert "# 1." in result
        mock_client.chat.assert_called_once()

    def test_truncates_long_input_to_max(self):
        with patch('core.extractor.LLMClient') as mock_client_class:
            with patch('core.prompts.KNOWLEDGE_CARD_PROMPT', 'PROMPT'):
                mock_client = MagicMock()
                mock_client.chat.return_value = "# 1. ok"
                mock_client_class.return_value = mock_client
                long = "x" * (MAX_INPUT_CHARS + 5000)
                generate_knowledge_card(long)
        call_prompt = mock_client.chat.call_args[0][0]
        assert call_prompt == "PROMPT\n\n[论文正文]\n" + ("x" * MAX_INPUT_CHARS)

    def test_empty_input_returns_empty(self):
        assert generate_knowledge_card("") == ""


class TestMaxTokens:
    def test_uses_config_value_when_above_floor(self):
        with patch('core.extractor.LLMClient') as mock_client_class:
            with patch('core.extractor.get_llm_config',
                       return_value={'max_tokens': 16000}):
                mock_client = MagicMock()
                mock_client.chat.return_value = "# 1. ok"
                mock_client_class.return_value = mock_client
                generate_knowledge_card("paper text")
        sent = mock_client.chat.call_args.kwargs['max_tokens']
        assert sent == 16000

    def test_floors_to_min_when_config_below_floor(self):
        with patch('core.extractor.LLMClient') as mock_client_class:
            with patch('core.extractor.get_llm_config',
                       return_value={'max_tokens': 4096}):
                mock_client = MagicMock()
                mock_client.chat.return_value = "# 1. ok"
                mock_client_class.return_value = mock_client
                generate_knowledge_card("paper text")
        sent = mock_client.chat.call_args.kwargs['max_tokens']
        assert sent == MIN_OUTPUT_TOKENS  # 8192 floor

    def test_defaults_to_floor_when_missing(self):
        with patch('core.extractor.LLMClient') as mock_client_class:
            with patch('core.extractor.get_llm_config',
                       return_value={}):
                mock_client = MagicMock()
                mock_client.chat.return_value = "# 1. ok"
                mock_client_class.return_value = mock_client
                generate_knowledge_card("paper text")
        sent = mock_client.chat.call_args.kwargs['max_tokens']
        assert sent == MIN_OUTPUT_TOKENS  # default 4096 falls below floor
