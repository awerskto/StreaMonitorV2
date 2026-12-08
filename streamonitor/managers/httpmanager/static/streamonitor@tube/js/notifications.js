// The bell in the top bar.
//
// It shows the events of the channels the user follows and the channels
// that are being recorded right now. The list opens downwards, the way
// the notification list of a video platform does, and a red dot marks
// the notifications that were not read yet.

import { api } from './api.js';
import { clear, el, icon, relativeTime } from './dom.js';
import { t } from './i18n.js';

const POLL_SECONDS = 15;

let panel = null;
let button = null;
let dot = null;
let timer = null;
let open = false;
let lastUnread = -1;

// The icon of the kind of an event.
function kindIcon(kind) {
    switch (kind) {
        case 'live': return 'eye';
        case 'recording_ready': return 'filmstrip';
        case 'recording_ended': return 'video';
        case 'error': return 'alert';
        case 'update': return 'refresh';
        default: return 'bell';
    }
}

/** Build the panel that holds the list. */
function buildPanel(host) {
    panel = el('div', { class: 'bell-panel', id: 'bell-panel', hidden: true, role: 'dialog',
                        'aria-label': t('notifications') });
    (host || document.body).append(panel);
    return panel;
}

/** Draw the list of the notifications and the active recordings. */
function renderPanel(data, active) {
    if (!panel) return;
    clear(panel);

    const head = el('div', { class: 'bell-head' }, [
        el('strong', { text: t('notifications') }),
        el('span', { class: 'spacer' }),
        el('button', {
            class: 'btn btn-sm btn-ghost',
            type: 'button',
            onclick: async () => {
                try {
                    await api.markNotificationsRead();
                    await refresh(true);
                } catch (error) {
                    /* the next refresh shows the state anyway */
                }
            },
        }, t('markAllRead')),
    ]);
    panel.append(head);

    // The channels that are being recorded right now: the processes of
    // the application, in a short form.
    if (active && active.length) {
        panel.append(el('div', { class: 'bell-section' }, [
            el('div', { class: 'bell-section-title', text: t('recordingNow') }),
            el('div', { class: 'bell-active' }, active.map((item) => el('a', {
                class: 'bell-active-item',
                href: `#/library/${encodeURIComponent(item.username)}/${encodeURIComponent(item.site)}`,
                onclick: () => closePanel(),
            }, [
                el('span', { class: 'dot' }),
                el('span', { class: 'bell-active-name', text: item.username }),
                el('span', { class: 'faint', text: item.site }),
                item.proxy ? el('span', { class: 'faint mono', text: 'proxy' }) : null,
            ]))),
        ]));
    }

    const items = (data && data.notifications) || [];
    if (!items.length) {
        panel.append(el('div', { class: 'bell-empty', text: t('noNotifications') }));
        return;
    }

    const list = el('div', { class: 'bell-list' });
    for (const item of items) {
        const link = item.username && item.site
            ? `#/library/${encodeURIComponent(item.username)}/${encodeURIComponent(item.site)}`
            : '#';
        list.append(el('a', {
            class: `bell-item ${item.read ? '' : 'unread'}`,
            href: link,
            onclick: async () => {
                if (!item.read) {
                    try {
                        await api.markNotificationsRead(item.id);
                    } catch (error) {
                        /* the next refresh shows the state anyway */
                    }
                }
                closePanel();
            },
        }, [
            el('span', { class: 'bell-item-icon' }, [icon(kindIcon(item.kind))]),
            el('span', { class: 'bell-item-body' }, [
                el('span', { class: 'bell-item-title', text: item.title }),
                item.body ? el('span', { class: 'bell-item-text', text: item.body }) : null,
                el('span', { class: 'bell-item-time', text: relativeTime(item.created_at) }),
            ]),
        ]));
    }
    panel.append(list);
}

/** Load the notifications and draw them. */
async function refresh(force = false) {
    let data = null;
    let active = null;
    try {
        [data, active] = await Promise.all([
            api.notifications({ limit: 30 }),
            api.active(),
        ]);
    } catch (error) {
        return;
    }
    updateDot(data ? data.unread : 0);
    if (open || force) renderPanel(data, active ? active.active : []);
}

/** The red dot on the bell. */
function updateDot(unread) {
    if (!dot) return;
    const show = unread > 0;
    dot.hidden = !show;
    if (show) {
        dot.textContent = unread > 99 ? '99+' : String(unread);
    }
    if (button) {
        button.setAttribute('aria-label', show
            ? t('notificationsUnread', unread)
            : t('notifications'));
    }
    lastUnread = unread;
}

/** Open the list. */
function openPanel() {
    if (!panel) buildPanel(button.parentElement);
    open = true;
    panel.hidden = false;
    if (button) button.setAttribute('aria-expanded', 'true');
    refresh(true);
}

/** Close the list. */
export function closePanel() {
    if (!panel) return;
    open = false;
    panel.hidden = true;
    if (button) button.setAttribute('aria-expanded', 'false');
}

/** Build the button of the bell and put it into the top bar. */
export function mount(container) {
    if (!container) return;
    dot = el('span', { class: 'bell-dot', hidden: true });
    button = el('button', {
        class: 'icon-btn bell-btn',
        id: 'bell-btn',
        type: 'button',
        'aria-haspopup': 'true',
        'aria-expanded': 'false',
        'aria-label': t('notifications'),
        onclick: (event) => {
            event.stopPropagation();
            if (open) closePanel();
            else openPanel();
        },
    }, [icon('bell'), dot]);

    clear(container).append(button);
    buildPanel(container);

    // Clicking outside of the list closes it.
    document.addEventListener('click', (event) => {
        if (!open) return;
        if (panel.contains(event.target) || button.contains(event.target)) return;
        closePanel();
    });
    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && open) closePanel();
    });

    startPolling();
}

/** Poll the notifications, so the dot appears without a reload. */
function startPolling() {
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
        if (document.hidden) return;
        refresh();
    }, POLL_SECONDS * 1000);
    refresh();
}

/** The number of the notifications that were not read yet. */
export function unreadCount() {
    return lastUnread < 0 ? 0 : lastUnread;
}
