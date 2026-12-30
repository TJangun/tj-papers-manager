"""
设置页：AI 服务配置（支持 Anthropic / 火山方舟 / OpenAI / 自定义）
"""
import dash
from dash import html, dcc, callback, Input, Output, State, ctx, no_update
import dash_bootstrap_components as dbc

from core.config import PROVIDERS, load_config, save_config

dash.register_page(__name__, path='/settings', name='设置', order=99)


# ──────────────────────────── 布局 ──────────────────────────────

def layout(**kwargs):
    # 查询串会作为关键字参数传进来（见 pages/reader.py 的说明），**kwargs 不能删。
    cfg = load_config()
    llm = cfg.get('llm', {})

    return html.Div([
        html.H4('系统设置', className='mb-4 fw-bold'),

        dbc.Card([
            dbc.CardHeader(html.Strong('论文元数据服务配置')),
            dbc.CardBody([
                dbc.Row([
                    dbc.Col(dbc.Label('Semantic Scholar API Key'), width=3),
                    dbc.Col(
                        dbc.Input(
                            id='cfg-s2-key',
                            placeholder='可选，不填则匿名访问（有限速）',
                            value=cfg.get('s2_api_key', ''),
                            type='password',
                            autocomplete='off',
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        html.Small([
                            '免费申请：',
                            html.A('semanticscholar.org/product/api',
                                   href='https://www.semanticscholar.org/product/api#api-key-form',
                                   target='_blank'),
                        ], className='text-muted'),
                        width=3,
                    ),
                ], className='mb-3 align-items-center'),
                dbc.Row([
                    dbc.Col(width=3),
                    dbc.Col(
                        dbc.Button('保存', id='cfg-s2-save-btn', color='primary', size='sm'),
                        width='auto',
                    ),
                    dbc.Col(html.Div(id='cfg-s2-save-result'), className='d-flex align-items-center'),
                ], className='align-items-center mb-4'),

                dbc.Row([
                    dbc.Col(dbc.Label('Unpaywall 联系邮箱'), width=3),
                    dbc.Col(
                        dbc.Input(
                            id='cfg-unpaywall-email',
                            placeholder='你的真实邮箱，用于 Unpaywall / Crossref 礼貌调用',
                            value=cfg.get('unpaywall_email', ''),
                            type='email',
                            autocomplete='off',
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        html.Small(
                            'Unpaywall 要求填写真实邮箱，占位地址会被直接拒绝'
                            '（HTTP 422），因此不填就无法通过 DOI 获取开放获取 PDF。',
                            className='text-muted',
                        ),
                        width=3,
                    ),
                ], className='mb-3 align-items-center'),
                dbc.Row([
                    dbc.Col(width=3),
                    dbc.Col(
                        dbc.Button('保存', id='cfg-unpaywall-save-btn',
                                   color='primary', size='sm'),
                        width='auto',
                    ),
                    dbc.Col(html.Div(id='cfg-unpaywall-save-result'),
                            className='d-flex align-items-center'),
                ], className='align-items-center'),
            ]),
        ], className='mb-4'),

        dbc.Card([
            dbc.CardHeader(html.Strong('AI 翻译服务配置')),
            dbc.CardBody([

                # ── 供应商选择 ────────────────────────────────────
                dbc.Row([
                    dbc.Col(dbc.Label('AI 供应商'), width=3),
                    dbc.Col(
                        dbc.Select(
                            id='cfg-provider',
                            options=[
                                {'label': v['label'], 'value': k}
                                for k, v in PROVIDERS.items()
                            ],
                            value=llm.get('provider', 'anthropic'),
                        ),
                        width=6,
                    ),
                ], className='mb-3 align-items-center'),

                # ── Base URL（自定义时可编辑）────────────────────
                dbc.Row([
                    dbc.Col(dbc.Label('Base URL'), width=3),
                    dbc.Col(
                        dbc.Input(
                            id='cfg-base-url',
                            placeholder='https://…/v1',
                            value=llm.get('base_url', ''),
                            type='text',
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        html.Small(id='cfg-base-url-hint', className='text-muted'),
                        width=3,
                    ),
                ], className='mb-3 align-items-center'),

                # ── API Key ───────────────────────────────────────
                dbc.Row([
                    dbc.Col(dbc.Label('API Key'), width=3),
                    dbc.Col(
                        dbc.InputGroup([
                            dbc.Input(
                                id='cfg-api-key',
                                placeholder='sk-…',
                                value=llm.get('api_key', ''),
                                type='password',
                                autocomplete='off',
                            ),
                            dbc.Button('👁', id='cfg-key-toggle',
                                       color='outline-secondary', n_clicks=0),
                        ]),
                        width=6,
                    ),
                ], className='mb-3 align-items-center'),

                # ── 模型 ─────────────────────────────────────────
                dbc.Row([
                    dbc.Col(dbc.Label('模型'), width=3),
                    dbc.Col([
                        dbc.Input(
                            id='cfg-model',
                            placeholder='模型名称或端点 ID',
                            value=llm.get('model', ''),
                            type='text',
                            className='mb-1',
                        ),
                        html.Div(id='cfg-model-presets'),
                    ], width=6),
                ], className='mb-3 align-items-center'),

                # ── Max Tokens ───────────────────────────────────
                dbc.Row([
                    dbc.Col(dbc.Label('Max Tokens'), width=3),
                    dbc.Col(
                        dbc.Input(
                            id='cfg-max-tokens',
                            value=llm.get('max_tokens', 4096),
                            type='number', min=256, max=131072, step=256,
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        html.Small('建议 8192 ~ 32000（14 节知识卡片需要较大输出预算）', className='text-muted'),
                        width=3,
                    ),
                ], className='mb-3 align-items-center'),

                html.Hr(),

                # ── 操作按钮 ─────────────────────────────────────
                dbc.Row([
                    dbc.Col([
                        dbc.Button('保存配置', id='cfg-save-btn',
                                   color='primary', className='me-2'),
                        dbc.Button('测试连接', id='cfg-test-btn',
                                   color='outline-success'),
                    ], width='auto'),
                    dbc.Col(
                        dbc.Spinner(
                            html.Div(id='cfg-test-result'),
                            size='sm', color='success',
                        ),
                        className='d-flex align-items-center',
                    ),
                ], className='align-items-center'),

                html.Div(id='cfg-save-result', className='mt-3'),

            ]),
        ], className='mb-4'),

        # 键盘快捷键文档
        dbc.Card([
            dbc.CardHeader(html.Strong('使用说明')),
            dbc.CardBody(
                dcc.Markdown("""
**Supported AI Providers:**

| Provider | Description |
|----------|-------------|
| Anthropic (Claude) | Uses Anthropic SDK, requires API Key |
| Volcengine (ByteDance) | OpenAI-compatible endpoint, model = endpoint ID (ep-xxx) |
| OpenAI | Standard OpenAI API |
| DeepSeek | DeepSeek API |
| Custom | Any OpenAI-compatible endpoint, requires Base URL |

**Paper Processing:**
- **Overview** — Add a paper by DOI/arXiv ID. Metadata is auto-fetched.
- **Browse** — Upgrade to download PDF. AI generates a structured 14-section knowledge card (one-line summary, core idea, innovations, method overview, evidence, transferable ideas, etc.).
- **Deep Read** — Upgrade for close reading. Manually add per-page translation and notes.
                """, style={'fontSize': '0.9rem'}),
            ),
        ]),

    ], className='p-4', style={'maxWidth': '860px'})


# ──────────────────────────── Callbacks ─────────────────────────

# 供应商切换：更新 Base URL 和模型预设
@callback(
    Output('cfg-base-url',      'value'),
    Output('cfg-base-url',      'disabled'),
    Output('cfg-base-url-hint', 'children'),
    Output('cfg-model-presets', 'children'),
    Output('cfg-model',         'placeholder'),
    Input('cfg-provider',       'value'),
)
def on_provider_change(provider):
    if not provider or provider not in PROVIDERS:
        return no_update, no_update, no_update, no_update, no_update

    p = PROVIDERS[provider]
    base_url  = p['base_url']
    editable  = p['base_url_editable']
    hint      = '' if editable else ('（固定）' if base_url else '（使用 SDK，无需填写）')
    presets   = _preset_badges(p['preset_models'])
    placeholder = p['model_placeholder']

    return base_url, not editable, hint, presets, placeholder


def _preset_badges(models):
    if not models:
        return html.Small('请手动填写模型名称', className='text-muted')
    return html.Div([
        html.Small('快速选择：', className='text-muted me-1'),
        *[
            dbc.Badge(
                m, id={'type': 'model-preset', 'index': m},
                color='light', text_color='dark',
                className='me-1', style={'cursor': 'pointer'},
                n_clicks=0,
            )
            for m in models
        ],
    ])


# 点击预设模型 badge → 填入输入框
from dash import ALL
@callback(
    Output('cfg-model', 'value'),
    Input({'type': 'model-preset', 'index': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def pick_preset_model(n_clicks_list):
    if not any(n_clicks_list):
        return no_update
    triggered = ctx.triggered_id
    if triggered:
        return triggered['index']
    return no_update


# 保存 S2 API Key
@callback(
    Output('cfg-s2-save-result', 'children'),
    Input('cfg-s2-save-btn',     'n_clicks'),
    State('cfg-s2-key',          'value'),
    prevent_initial_call=True,
)
def save_s2_key(n, s2_key):
    if not n:
        return no_update
    cfg = load_config()
    cfg['s2_api_key'] = (s2_key or '').strip()
    save_config(cfg)
    return dbc.Alert('✓ 已保存', color='success', duration=3000)


# 保存 Unpaywall 联系邮箱
@callback(
    Output('cfg-unpaywall-save-result', 'children'),
    Input('cfg-unpaywall-save-btn',     'n_clicks'),
    State('cfg-unpaywall-email',        'value'),
    prevent_initial_call=True,
)
def save_unpaywall_email(n, email):
    if not n:
        return no_update
    cfg = load_config()
    cfg['unpaywall_email'] = (email or '').strip()
    save_config(cfg)
    return dbc.Alert('✓ 已保存', color='success', duration=3000)


# 切换 API Key 显示/隐藏
@callback(
    Output('cfg-api-key', 'type'),
    Input('cfg-key-toggle', 'n_clicks'),
    prevent_initial_call=True,
)
def toggle_key_visibility(n):
    return 'text' if n % 2 == 1 else 'password'


# 保存配置
@callback(
    Output('cfg-save-result', 'children'),
    Input('cfg-save-btn',     'n_clicks'),
    State('cfg-provider',     'value'),
    State('cfg-api-key',      'value'),
    State('cfg-model',        'value'),
    State('cfg-base-url',     'value'),
    State('cfg-max-tokens',   'value'),
    prevent_initial_call=True,
)
def save_cfg(n, provider, api_key, model, base_url, max_tokens):
    if not n:
        return no_update

    if not api_key or not api_key.strip():
        return dbc.Alert('API Key 不能为空', color='danger', duration=3000)
    if not model or not model.strip():
        return dbc.Alert('模型名称不能为空', color='danger', duration=3000)

    cfg = load_config()
    cfg['llm'] = {
        'provider':   provider,
        'api_key':    api_key.strip(),
        'model':      model.strip(),
        'base_url':   (base_url or '').strip(),
        'max_tokens': int(max_tokens) if max_tokens else 4096,
    }
    save_config(cfg)
    return dbc.Alert('✓ 配置已保存', color='success', duration=3000)


# 测试连接
@callback(
    Output('cfg-test-result', 'children'),
    Input('cfg-test-btn',     'n_clicks'),
    State('cfg-provider',     'value'),
    State('cfg-api-key',      'value'),
    State('cfg-model',        'value'),
    State('cfg-base-url',     'value'),
    State('cfg-max-tokens',   'value'),
    prevent_initial_call=True,
    background=False,
)
def test_connection(n, provider, api_key, model, base_url, max_tokens):
    if not n:
        return no_update
    if not api_key or not model:
        return dbc.Alert('请先填写 API Key 和模型', color='warning', duration=4000)

    from core.config import LLMClient
    test_cfg = {
        'provider':   provider,
        'api_key':    (api_key or '').strip(),
        'model':      (model or '').strip(),
        'base_url':   (base_url or '').strip(),
        'max_tokens': int(max_tokens) if max_tokens else 4096,
    }
    try:
        client = LLMClient(test_cfg)
        reply  = client.test()
        return dbc.Alert(f'✓ 连接成功：{reply[:60]}', color='success', duration=5000)
    except Exception as e:
        return dbc.Alert(f'✗ 连接失败：{e}', color='danger', duration=8000)
