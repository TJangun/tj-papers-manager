"""LLMClient 多轮与流式负载。"""
from unittest.mock import MagicMock, patch

import pytest

from core.config import LLMClient


def _openai_client():
    return LLMClient({'provider': 'openai', 'api_key': 'k', 'model': 'gpt-4o',
                      'base_url': '', 'max_tokens': 4096})


def _anthropic_client():
    return LLMClient({'provider': 'anthropic', 'api_key': 'k',
                      'model': 'claude-sonnet-4-6', 'max_tokens': 4096})


class _FakeStreamResponse:
    """httpx.stream() 的上下文管理器替身。"""

    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        return iter(self._lines)


class TestChatMessages:
    def test_openai_puts_system_first_then_history_in_order(self):
        client = _openai_client()
        response = MagicMock()
        response.json.return_value = {'choices': [{'message': {'content': 'ok'}}]}
        with patch('core.config.httpx.post', return_value=response) as post:
            out = client.chat_messages(
                [{'role': 'user', 'content': 'Q1'},
                 {'role': 'assistant', 'content': 'A1'},
                 {'role': 'user', 'content': 'Q2'}],
                system='SYS', max_tokens=1234,
            )

        assert out == 'ok'
        body = post.call_args.kwargs['json']
        assert body['messages'] == [
            {'role': 'system', 'content': 'SYS'},
            {'role': 'user', 'content': 'Q1'},
            {'role': 'assistant', 'content': 'A1'},
            {'role': 'user', 'content': 'Q2'},
        ]
        assert body['max_tokens'] == 1234

    def test_anthropic_keeps_system_out_of_messages(self):
        client = _anthropic_client()
        fake = MagicMock()
        fake.messages.create.return_value = MagicMock(
            content=[MagicMock(text='ok')])
        with patch('anthropic.Anthropic', return_value=fake):
            out = client.chat_messages([{'role': 'user', 'content': 'Q'}],
                                       system='SYS', max_tokens=77)

        assert out == 'ok'
        kwargs = fake.messages.create.call_args.kwargs
        assert kwargs['system'] == 'SYS'
        assert kwargs['messages'] == [{'role': 'user', 'content': 'Q'}]
        assert kwargs['max_tokens'] == 77

    def test_chat_still_delegates_as_a_single_user_message(self):
        """回归：extractor 等现有调用方只传 prompt，必须继续工作。"""
        client = _openai_client()
        with patch.object(LLMClient, 'chat_messages', return_value='ok') as cm:
            assert client.chat('PROMPT', system='SYS', max_tokens=99) == 'ok'

        cm.assert_called_once_with([{'role': 'user', 'content': 'PROMPT'}],
                                   system='SYS', max_tokens=99)


class TestChatMessagesStream:
    def test_openai_parses_sse_deltas_and_stops_at_done(self):
        client = _openai_client()
        lines = [
            'data: {"choices":[{"delta":{"content":"你"}}]}',
            'data: {"choices":[{"delta":{"content":"好"}}]}',
            'data: {"choices":[{"delta":{}}]}',
            '',
            'data: [DONE]',
            'data: {"choices":[{"delta":{"content":"不应出现"}}]}',
        ]
        with patch('core.config.httpx.stream',
                   return_value=_FakeStreamResponse(lines)) as stream:
            chunks = list(client.chat_messages_stream(
                [{'role': 'user', 'content': 'Q'}], system='SYS', max_tokens=10))

        assert chunks == ['你', '好']
        assert stream.call_args.kwargs['json']['stream'] is True

    def test_openai_surfaces_a_provider_error_event(self):
        """供应商在流中途报错时不能静默截断——必须抛出去，让上层落 status=error。"""
        client = _openai_client()
        lines = [
            'data: {"choices":[{"delta":{"content":"前半"}}]}',
            'data: {"error":{"message":"rate limited"}}',
        ]
        with patch('core.config.httpx.stream',
                   return_value=_FakeStreamResponse(lines)):
            chunks = []
            with pytest.raises(RuntimeError, match='rate limited'):
                for chunk in client.chat_messages_stream(
                        [{'role': 'user', 'content': 'Q'}], system='SYS'):
                    chunks.append(chunk)

        assert chunks == ['前半']   # 已产出的部分仍然可见

    def test_openai_ignores_a_usage_only_chunk(self):
        """没有 choices 的合法 chunk（OpenAI 的 usage 收尾）不得被当成错误。"""
        client = _openai_client()
        lines = [
            'data: {"choices":[{"delta":{"content":"答"}}]}',
            'data: {"choices":[],"usage":{"total_tokens":7}}',
        ]
        with patch('core.config.httpx.stream',
                   return_value=_FakeStreamResponse(lines)):
            chunks = list(client.chat_messages_stream(
                [{'role': 'user', 'content': 'Q'}], system='SYS'))

        assert chunks == ['答']

    def test_openai_surfaces_a_string_shaped_error_event(self):
        """有的网关把 error 发成裸字符串，同样不能被静默跳过。"""
        client = _openai_client()
        lines = ['data: {"error":"upstream timeout"}']
        with patch('core.config.httpx.stream',
                   return_value=_FakeStreamResponse(lines)):
            with pytest.raises(RuntimeError, match='upstream timeout'):
                list(client.chat_messages_stream(
                    [{'role': 'user', 'content': 'Q'}], system='SYS'))

    def test_openai_message_less_dict_error_still_carries_a_message(self):
        """没有 message 键的 dict error 不能变成 RuntimeError(None)。

        否则上层把 str(exc) 落到 error_msg，用户看到的是「生成失败：None」。
        """
        client = _openai_client()
        lines = ['data: {"error":{"code":500}}']
        with patch('core.config.httpx.stream',
                   return_value=_FakeStreamResponse(lines)):
            with pytest.raises(RuntimeError) as excinfo:
                list(client.chat_messages_stream(
                    [{'role': 'user', 'content': 'Q'}], system='SYS'))

        assert str(excinfo.value).strip()
        assert str(excinfo.value) != 'None'

    def test_anthropic_uses_text_stream(self):
        client = _anthropic_client()
        fake_stream = MagicMock()
        fake_stream.__enter__ = MagicMock(return_value=fake_stream)
        fake_stream.__exit__ = MagicMock(return_value=False)
        fake_stream.text_stream = iter(['a', 'b'])
        fake = MagicMock()
        fake.messages.stream.return_value = fake_stream

        with patch('anthropic.Anthropic', return_value=fake):
            chunks = list(client.chat_messages_stream(
                [{'role': 'user', 'content': 'Q'}], system='SYS', max_tokens=10))

        assert chunks == ['a', 'b']
        assert fake.messages.stream.call_args.kwargs['system'] == 'SYS'
