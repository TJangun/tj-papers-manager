/* Custom AG Grid cell renderers for Papers Manager */

var dagcomponentfuncs = window.dashAgGridComponentFunctions =
    window.dashAgGridComponentFunctions || {};

dagcomponentfuncs.BilingualTitle = function (props) {
    const title = props.value || '';
    const titleZh = props.data.title_zh || '';
    const children = [
        React.createElement('div', {
            key: 'en',
            className: 'paper-title-en',
            title: title
        }, title)
    ];
    if (titleZh) {
        children.push(
            React.createElement('div', {
                key: 'zh',
                className: 'paper-title-zh',
                title: titleZh
            }, titleZh)
        );
    }
    // 书目元数据行：arXiv 号 · 来源 · 年份（等宽字体）
    const metaParts = [];
    if (props.data.arxiv_id) metaParts.push('arXiv:' + props.data.arxiv_id);
    if (props.data.source) metaParts.push(props.data.source);
    if (props.data.year) metaParts.push(String(props.data.year));
    if (metaParts.length) {
        children.push(
            React.createElement('div', {
                key: 'meta',
                className: 'paper-title-meta'
            }, metaParts.join(' · '))
        );
    }
    return React.createElement('div', {
        className: 'paper-title-cell'
    }, children);
};

dagcomponentfuncs.StatusBadge = function (props) {
    const status = props.value;
    const statusMeta = {
        'idle':       ['待处理', 'secondary'],
        'processing': ['处理中', 'info'],
        'done':       ['完成', 'success'],
        'error':      ['出错', 'dark'],
    };
    const levelMeta = {
        'overview':   ['概览级', 'secondary'],
        'browse':     ['粗读级', 'primary'],
        'deep_read':  ['精读级', 'danger'],
    };
    // Check if this is a level column or status column
    const isLevel = props.colDef.field === 'level';
    const meta = isLevel ? levelMeta : statusMeta;
    const [label, color] = meta[status] || [status, 'secondary'];
    const prefix = (status === 'processing') ? '⏳ ' : '';
    const tooltip = props.data.error_msg ? 'Error: ' + props.data.error_msg : null;

    return React.createElement('span', {
        className: 'badge bg-' + color,
        title: tooltip || '',
        style: { fontSize: '0.8rem' }
    }, prefix + label);
};

dagcomponentfuncs.LevelBadge = function (props) {
    const level = props.value;
    const meta = {
        'overview':   ['Overview', 'secondary'],
        'browse':     ['Browse', 'primary'],
        'deep_read':  ['Deep Read', 'danger'],
    };
    const [label, color] = meta[level] || [level, 'secondary'];
    return React.createElement('span', {
        className: 'badge bg-' + color,
        style: { fontSize: '0.8rem' }
    }, label);
};

dagcomponentfuncs.ActionButtons = function (props) {
    const paperId = props.data.id;
    const level = props.data.level;
    const status = props.data.status;

    const buttons = [];

    // View button (always)
    buttons.push(
        React.createElement('button', {
            key: 'view',
            className: 'btn btn-note btn-outline-secondary btn-sm me-1 py-0 px-1',
            title: 'View details',
            onClick: function (e) {
                e.stopPropagation();
                props.setData({ action: 'view', id: paperId });
            }
        }, '👁')
    );

    // Upgrade button (level-dependent)
    if (level === 'overview' && status !== 'processing') {
        buttons.push(
            React.createElement('button', {
                key: 'upgrade-browse',
                className: 'btn btn-note btn-outline-primary btn-sm me-1 py-0 px-1',
                title: 'Upgrade to Browse',
                onClick: function (e) {
                    e.stopPropagation();
                    props.setData({ action: 'upgrade-browse', id: paperId });
                }
            }, '⬆')
        );
    }
    if (level === 'browse' && status !== 'processing') {
        buttons.push(
            React.createElement('button', {
                key: 'upgrade-deep',
                className: 'btn btn-note btn-outline-danger btn-sm me-1 py-0 px-1',
                title: 'Upgrade to Deep Read',
                onClick: function (e) {
                    e.stopPropagation();
                    props.setData({ action: 'upgrade-deep', id: paperId });
                }
            }, '⬆')
        );
    }

    // Delete button (always)
    buttons.push(
        React.createElement('button', {
            key: 'delete',
            className: 'btn btn-note btn-outline-danger btn-sm py-0 px-1',
            title: 'Delete',
            onClick: function (e) {
                e.stopPropagation();
                props.setData({ action: 'delete', id: paperId });
            }
        }, '🗑')
    );

    return React.createElement('span', {}, buttons);
};

dagcomponentfuncs.TrackingStatusBadge = function (props) {
    const status = props.value;
    const meta = {
        'completed': ['已完成', 'success'],
        'skipped':   ['已跳过', 'secondary'],
    };
    const [label, color] = meta[status] || [status, 'secondary'];
    return React.createElement('span', {
        className: 'badge bg-' + color,
        style: { fontSize: '0.8rem' }
    }, label);
};

dagcomponentfuncs.SourceLink = function (props) {
    const url = props.value;
    if (!url) return null;
    return React.createElement('a', {
        href: url,
        target: '_blank',
        rel: 'noopener noreferrer',
        style: { fontSize: '0.8rem' }
    }, '打开外链');
};
