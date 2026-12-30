"""
配置管理：读写 storage/config.json，提供统一 LLM 调用客户端
"""
import json
import os
import logging
from typing import Iterator, List, Optional
import httpx

logger = logging.getLogger(__name__)

BASE_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, 'storage', 'config.json')

# ──────────────────────────── 预设供应商 ────────────────────────

PROVIDERS = {
    'anthropic': {
        'label':             'Anthropic (Claude)',
        'base_url':          '',
        'base_url_editable': False,
        'model_placeholder': 'claude-sonnet-4-6',
        'preset_models': [
            'claude-opus-4-6',
            'claude-sonnet-4-6',
            'claude-haiku-4-5-20251001',
        ],
    },
    'volcengine': {
        'label':             '火山方舟（字节跳动）',
        'base_url':          'https://ark.cn-beijing.volces.com/api/v3',
        'base_url_editable': False,
        'model_placeholder': 'ep-xxxxxxxx-xxxxx（端点 ID）',
        'preset_models':     [],
    },
    'openai': {
        'label':             'OpenAI',
        'base_url':          'https://api.openai.com/v1',
        'base_url_editable': False,
        'model_placeholder': 'gpt-4o',
        'preset_models':     ['gpt-4o', 'gpt-4o-mini', 'gpt-4-turbo'],
    },
    'deepseek': {
        'label':             'DeepSeek',
        'base_url':          'https://api.deepseek.com/v1',
        'base_url_editable': False,
        'model_placeholder': 'deepseek-v4-flash',
        'preset_models':     ['deepseek-v4-flash', 'deepseek-v4-pro'],
    },
    'custom': {
        'label':             '自定义（OpenAI 兼容接口）',
        'base_url':          '',
        'base_url_editable': True,
        'model_placeholder': '填写模型名称',
        'preset_models':     [],
    },
}

DEFAULT_CONFIG = {
    'llm': {
        'provider':   'anthropic',
        'api_key':    '',
        'model':      'claude-sonnet-4-6',
        'base_url':   '',
        'max_tokens': 4096,
    }
}


# ──────────────────────────── 读写 ──────────────────────────────

def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        return DEFAULT_CONFIG.copy()
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # 补全缺失字段
        for k, v in DEFAULT_CONFIG['llm'].items():
            data.setdefault('llm', {}).setdefault(k, v)
        return data
    except Exception:
        return DEFAULT_CONFIG.copy()


def save_config(cfg: dict) -> None:
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def get_llm_config() -> dict:
    return load_config().get('llm', DEFAULT_CONFIG['llm'])


def get_s2_api_key() -> Optional[str]:
    return load_config().get('s2_api_key') or None


def get_unpaywall_email() -> Optional[str]:
    """Contact address for the Unpaywall/Crossref polite APIs.

    Unpaywall rejects placeholder addresses with HTTP 422
    ("Please use your own email address in API calls"), so this must be a real
    address the user configured — there is no usable default.
    """
    return (load_config().get('unpaywall_email') or '').strip() or None


# ──────────────────────────── LLM 客户端 ────────────────────────

class LLMClient:
    """统一封装 Anthropic SDK 与 OpenAI 兼容接口。"""

    def __init__(self, cfg: Optional[dict] = None):
        self.cfg = cfg or get_llm_config()

    def chat(self, prompt: str, system: str = '',
             max_tokens: Optional[int] = None) -> str:
        """单轮调用。chat_messages() 的薄包装，保持既有调用方不变。"""
        return self.chat_messages([{'role': 'user', 'content': prompt}],
                                  system=system, max_tokens=max_tokens)

    def chat_messages(self, messages: List[dict], system: str = '',
                      max_tokens: Optional[int] = None) -> str:
        """多轮调用。messages 为 [{'role': 'user'|'assistant', 'content': str}]。"""
        mt = max_tokens or self.cfg.get('max_tokens', 4096)
        if self.cfg['provider'] == 'anthropic':
            return self._anthropic_messages(messages, system, mt)
        return self._openai_messages(messages, system, mt)

    def chat_messages_stream(self, messages: List[dict], system: str = '',
                             max_tokens: Optional[int] = None) -> Iterator[str]:
        """流式调用，逐段 yield 文本增量。"""
        mt = max_tokens or self.cfg.get('max_tokens', 4096)
        if self.cfg['provider'] == 'anthropic':
            return self._anthropic_stream(messages, system, mt)
        return self._openai_stream(messages, system, mt)

    # ── Anthropic ────────────────────────────────────────────────
    def _anthropic_messages(self, messages: List[dict], system: str,
                            max_tokens: int) -> str:
        import anthropic
        client = anthropic.Anthropic(api_key=self.cfg['api_key'])
        kwargs = dict(model=self.cfg['model'], max_tokens=max_tokens,
                      messages=messages)
        if system:
            kwargs['system'] = system
        msg = client.messages.create(**kwargs)
        return msg.content[0].text

    def _anthropic_stream(self, messages: List[dict], system: str,
                          max_tokens: int) -> Iterator[str]:
        import anthropic
        client = anthropic.Anthropic(api_key=self.cfg['api_key'])
        kwargs = dict(model=self.cfg['model'], max_tokens=max_tokens,
                      messages=messages)
        if system:
            kwargs['system'] = system
        with client.messages.stream(**kwargs) as stream:
            for text in stream.text_stream:
                yield text

    # ── OpenAI 兼容（火山方舟 / OpenAI / DeepSeek / 自定义）────────
    def _base_url(self) -> str:
        provider = self.cfg['provider']
        if provider == 'custom':
            base_url = self.cfg.get('base_url', '').rstrip('/')
        else:
            base_url = PROVIDERS[provider]['base_url'].rstrip('/')
        if not base_url:
            raise ValueError('OpenAI 兼容模式下 base_url 不能为空')
        return base_url

    def _headers(self) -> dict:
        return {
            'Authorization': f'Bearer {self.cfg["api_key"]}',
            'Content-Type':  'application/json',
        }

    def _openai_payload(self, messages: List[dict], system: str,
                        max_tokens: int, stream: bool = False) -> dict:
        payload = []
        if system:
            payload.append({'role': 'system', 'content': system})
        payload.extend(messages)
        body = {'model': self.cfg['model'], 'messages': payload,
                'max_tokens': max_tokens}
        if stream:
            body['stream'] = True
        return body

    def _openai_messages(self, messages: List[dict], system: str,
                         max_tokens: int) -> str:
        resp = httpx.post(
            f'{self._base_url()}/chat/completions',
            headers=self._headers(),
            json=self._openai_payload(messages, system, max_tokens),
            timeout=90,
        )
        resp.raise_for_status()
        return resp.json()['choices'][0]['message']['content']

    def _openai_stream(self, messages: List[dict], system: str,
                       max_tokens: int) -> Iterator[str]:
        with httpx.stream(
            'POST', f'{self._base_url()}/chat/completions',
            headers=self._headers(),
            json=self._openai_payload(messages, system, max_tokens, stream=True),
            timeout=90,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith('data:'):
                    continue
                data = line[len('data:'):].strip()
                if data == '[DONE]':
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    logger.warning('Unparseable SSE chunk from provider: %r', data)
                    continue
                error = chunk.get('error')
                if error:
                    # 供应商可能在流中途报错（这种事件没有 choices）。静默丢弃会把
                    # 截断的回答伪装成完整回答，所以必须抛出，由上层落 status=error。
                    # 常见形状是 {"message": ...} 对象，但裸字符串也要兜住；
                    # 没有 message 键的 dict（如 {"code": 500}）也必须给出非空文案，
                    # 否则用户会看到「生成失败：None」。
                    message = (error.get('message') if isinstance(error, dict)
                               else str(error))
                    raise RuntimeError(message or str(error))
                choices = chunk.get('choices') or []
                if not choices:
                    # 合法情况：OpenAI 的 usage 收尾 chunk 就没有 choices。
                    continue
                text = (choices[0].get('delta') or {}).get('content')
                if text:
                    yield text

    def test(self) -> str:
        """发送一条简单消息验证配置是否可用，返回模型回复内容。"""
        return self.chat('请回复"连接成功"四个字。', max_tokens=20)
