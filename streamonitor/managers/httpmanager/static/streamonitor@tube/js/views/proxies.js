// The proxy panel: the pool of servers, their tests, the assignments of the
// channels and the import of a pasted list.
//
// proxies.json is the source of truth: the view reads everything through the
// API and writes the whole file back atomically.

import { api } from '../api.js';
import { bytes, clear, el, emptyState, icon, svgUse } from '../dom.js';
import { t } from '../i18n.js';
import { confirmAction, toast } from '../ui.js';
import { navigate } from '../router.js';
import { settings } from '../settings.js';

let state = { pool: [], meta: {}, rules: {}, accounts: [], room: '' };

export function title() {
    return t('proxyTitle');
}

/** The toolbar of the view. */
export function toolbar(container) {
    const urlInput = el('input', {
        type: 'text',
        placeholder: t('proxyUrlPlaceholder'),
        'aria-label': t('proxyAddServer'),
        size: 28,
    });
    const room = el('input', {
        type: 'text',
        placeholder: t('proxyRoomHint'),
        'aria-label': t('proxyRoomHint'),
        size: 16,
        value: state.room,
        oninput: (event) => { state.room = event.target.value.trim(); },
    });

    container.append(el('div', { class: 'toolbar' }, [
        el('label', { class: 'field' }, [urlInput]),
        el('button', {
            class: 'btn btn-primary',
            type: 'button',
            onclick: async () => {
                const url = urlInput.value.trim();
                if (!url) { toast(t('proxyNeedUrl'), 'error'); return; }
                if (state.pool.includes(url)) { toast(t('proxyNeedUrl'), 'error'); return; }
                // The server enters the pool right away: even a temporarily
                // dead one is worth keeping, its card shows the test result.
                state.pool.push(url);
                await save();
                const result = await api.testProxy(url, state.room);
                toast(`${result.country || '?'} · ${result.latency ?? '—'} s`,
                    result.ok ? 'success' : 'error');
                load();
            },
        }, [icon('plus'), t('proxyAddServer')]),
        el('button', {
            class: 'btn',
            type: 'button',
            onclick: async () => {
                toast(t('proxyTesting'), 'info');
                for (const server of state.pool) {
                    await api.testProxy(server, state.room);
                }
                toast(t('proxyTested'), 'success');
                load();
            },
        }, [icon('refresh'), t('proxyTestAll')]),
    ]));
}

export async function render(container) {
    const layout = el('div', { class: 'proxy-layout' });
    const poolCard = el('div', { class: 'card proxy-pool' });
    const assignCard = el('div', { class: 'card proxy-assign' });
    const importCard = el('div', { class: 'card proxy-import' });
    const right = el('div', {});
    container.append(layout);
    right.append(assignCard, importCard);
    layout.append(poolCard, right);
    await load();
}

async function load() {
    let data;
    try {
        data = await api.proxies();
    } catch (error) {
        toast(t('failedToLoad', error.message), 'error');
        return;
    }
    state = { ...state, ...data };
    renderPool();
    renderAssignments();
    renderImport();
}

/** One server card of the pool. */
function serverRow(server) {
    const meta = state.meta[server] || {};
    const country = meta.country || '??';
    const status = meta.ok === true
        ? el('span', { class: 'pill ok' }, [svgUse(`flag-${countryCodeToId(country)}`, 'flag-svg', '0 0 24 16') || null, t('proxyOk')])
        : meta.ok === false
            ? el('span', { class: 'pill bad' }, [t('proxyBad')])
            : el('span', { class: 'pill unknown' }, [t('proxyUntested')]);
    const channels = countChannels(server);

    const masked = maskUrl(server);
    return el('div', { class: 'proxy-server' }, [
        el('div', { class: 'proxy-server-url' }, [
            el('div', { class: 'mono', text: masked }),
            el('div', { class: 'proxy-server-meta' }, [
                el('span', { text: `${meta.country || '—'} · ${meta.latency ?? '—'} s · ${t('proxyLastTest', meta.tested_at ? new Date(meta.tested_at * 1000).toLocaleTimeString() : '—')} · ${t('proxyChannels', channels)}` }),
            ]),
        ]),
        status,
        el('div', { class: 'proxy-server-actions' }, [
            el('button', {
                class: 'btn btn-sm',
                type: 'button',
                onclick: async () => {
                    toast(t('proxyTesting'), 'info');
                    await api.testProxy(server, state.room);
                    load();
                },
            }, t('proxyTest')),
            el('button', {
                class: 'btn btn-sm btn-ghost',
                type: 'button',
                'aria-label': t('delete'),
                onclick: async () => {
                    const confirmed = await confirmAction(
                        t('proxyDeleteTitle', server),
                        t('proxyDeleteBody'),
                        t('delete'),
                    );
                    if (!confirmed) return;
                    state.pool = state.pool.filter((x) => x !== server);
                    await save();
                    load();
                },
            }, [icon('trash')]),
        ]),
    ]);
}

/** Mask the credentials of a proxy URL. */
function maskUrl(url) {
    return url.replace(/(\/\/)([^@/]+)@/, '$1***@');
}

/** How many channels use this server (through the resolved assignments). */
function countChannels(server) {
    let count = 0;
    for (const account of state.accounts) {
        if ((account.proxy || '') === server) count += 1;
    }
    return count;
}

function countryCodeToId(code) {
    // The flags are drawn for the codes of the language switcher.
    const map = { GB: 'en', PL: 'pl', DE: 'de', FR: 'fr', ES: 'es', PT: 'pt',
                  CZ: 'cs', SK: 'sk', GR: 'el', UA: 'uk', RU: 'ru', SE: 'sv',
                  DK: 'da', NL: 'nl', NO: 'no' };
    return map[code] || null;
}

function renderPool() {
    const card = document.querySelector('.proxy-pool');
    if (!card) return;
    const head = el('h2', {}, [
        t('proxyPool', state.pool.length),
        el('span', { class: 'faint', text: ` · ${t('proxyChannels', countAssigned())}` }),
    ]);
    clear(card).append(head);
    if (!state.pool.length) {
        card.append(emptyState('empty-folders', t('proxyEmptyPool'), t('proxyPoolHint')));
        return;
    }
    for (const server of state.pool) card.append(serverRow(server));
}

function countAssigned() {
    return state.accounts.filter((a) => a.proxy).length;
}

/** The assignment table: one account, its dropdown and the result. */
function renderAssignments() {
    const card = document.querySelector('.proxy-assign');
    if (!card) return;
    clear(card).append(el('h2', { text: t('proxyAssignments') }));

    const table = el('table', { class: 'grid' }, [
        el('thead', {}, [el('tr', {}, [
            el('th', { text: t('thAccount') }),
            el('th', { text: t('thSite') }),
            el('th', { text: t('proxyEffective') }),
        ])]),
    ]);
    const body = el('tbody');
    for (const account of state.accounts) {
        const select = el('select', {
            'aria-label': `${t('proxyEffective')}: ${account.username}`,
            onchange: () => assign(account, select.value),
        }, [
            el('option', { value: 'auto', text: t('proxyAuto') }),
            ...state.pool.map((server) => el('option', {
                value: server, text: maskUrl(server),
            })),
            el('option', { value: 'none', text: t('proxyNoProxy') }),
        ]);
        const assigned = ruleFor(account);
        select.value = assigned ?? 'auto';
        const effective = account.proxy
            ? el('span', { class: 'pill ok' }, [t('proxyThroughServer')])
            : el('span', { class: 'pill unknown' }, [t('proxyNoProxy')]);
        body.append(el('tr', {}, [
            el('td', {}, [el('a', {
                class: 'name',
                href: `#/library/${encodeURIComponent(account.username)}/${encodeURIComponent(account.siteslug)}`,
                text: account.username,
            })]),
            el('td', { text: account.site }),
            el('td', {}, [select]),
            el('td', {}, [effective]),
        ]));
    }
    table.append(body);
    card.append(table);
    card.append(el('div', { class: 'hint', text: t('proxyAssignHint') }));
}

/** The key of the file that holds the assignment of one account. */
function keyFor(account) {
    return `${account.siteslug}/${account.username}`;
}

/** The explicit assignment of one account, or null for "auto". */
function ruleFor(account) {
    const key = keyFor(account);
    const value = state.rules[key];
    if (value === null) return 'none';
    if (Array.isArray(value) && value.length) return value[0];
    if (typeof value === 'string') return value;
    if (state.pool.length === 1) return 'auto';
    return 'auto';
}

/** Change the assignment of one account and save the file. */
async function assign(account, value) {
    const key = keyFor(account);
    if (value === 'auto') {
        delete state.rules[key];
    } else if (value === 'none') {
        state.rules[key] = null;
    } else {
        state.rules[key] = [value];
    }
    await save();
    load();
}

/** The import card: paste a list, test it, keep the working ones. */
function renderImport() {
    const card = document.querySelector('.proxy-import');
    if (!card) return;
    clear(card).append(el('h2', { text: t('proxyImportTitle') }));
    const area = el('textarea', {
        placeholder: 'http://1.2.3.4:8080\nhttp://5.6.7.8:3128',
    });
    const room = el('input', {
        type: 'text',
        placeholder: t('proxyRoomHint'),
        'aria-label': t('proxyRoomHint'),
        value: state.room,
        oninput: (event) => { state.room = event.target.value.trim(); },
    });
    const button = el('button', {
        class: 'btn btn-primary',
        type: 'button',
        onclick: async () => {
            const urls = area.value.split('\n').map((l) => l.trim()).filter(Boolean);
            if (!urls.length) { toast(t('proxyNeedUrl'), 'error'); return; }
            toast(t('proxyTesting'), 'info');
            const result = await api.importProxies(urls, state.room);
            toast(t('proxyImported', result.added, result.tested),
                result.added ? 'success' : 'error');
            load();
        },
    }, t('proxyImportBtn'));
    card.append(el('div', { class: 'proxy-import-body' }, [
        area,
        el('div', { class: 'toolbar' }, [
            el('label', { class: 'field' }, [room]),
            button,
        ]),
        el('div', { class: 'hint', text: t('proxyImportHint') }),
    ]));
}

/** Write the whole file back. */
async function save() {
    await api.saveProxies({ rules: state.rules, pool: state.pool, meta: state.meta });
}

/** The empty pool hint. */
export function startAutoRefresh(seconds) {
    // The tests take seconds; a refresh would only fight with them.
    if (seconds) return;
}
