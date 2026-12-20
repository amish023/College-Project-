/* NOVA — Persistent Floating AI Learning Assistant Client */
(function () {
    if (window.__novaWidgetLoaded) return;
    window.__novaWidgetLoaded = true;

    document.addEventListener('DOMContentLoaded', function () {
        const root = document.getElementById('novaWidgetRoot');
        if (!root) return;

        const initUrl = root.dataset.initUrl;
        const chatUrl = root.dataset.chatUrl;
        const clearUrl = root.dataset.clearUrl;
        const csrfToken = root.dataset.csrf || '';
        const isAuthenticated = root.dataset.auth === '1';

        const launcher = document.getElementById('novaLauncherBtn');
        const panel = document.getElementById('novaChatPanel');
        const closeBtn = document.getElementById('novaCloseBtn');
        const minBtn = document.getElementById('novaMinBtn');
        const clearBtn = document.getElementById('novaClearBtn');
        const feed = document.getElementById('novaMessagesFeed');
        const suggestionsRow = document.getElementById('novaSuggestionsRow');
        const input = document.getElementById('novaMessageInput');
        const sendBtn = document.getElementById('novaSendBtn');
        const statusEl = document.getElementById('novaStatusIndicator');
        const engineEl = document.getElementById('novaEngineLabel');
        const onlineDot = document.getElementById('novaOnlineDot');
        const errorBar = document.getElementById('novaErrorBar');
        const errorText = document.getElementById('novaErrorText');
        const retryBtn = document.getElementById('novaRetryBtn');

        const OPEN_STATE_KEY = 'nova_panel_open';
        const PUBLIC_HIST_KEY = 'nova_public_history_v1';

        let welcomeMessage = "Hi! I'm NOVA, your AI Learning Assistant.";
        let defaultSuggestions = [];
        let lastFailedMessage = '';
        let isBusy = false;
        let initialized = false;

        function nowLabel() {
            const d = new Date();
            return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        }

        function escapeHtml(str) {
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function formatMessageHtml(rawText) {
            let safe = escapeHtml(rawText || '');
            safe = safe.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
            safe = safe.replace(/`([^`]+)`/g, '<code>$1</code>');
            safe = safe.replace(/\n/g, '<br>');
            return safe;
        }

        function scrollToBottom() {
            if (feed) {
                feed.scrollTop = feed.scrollHeight;
            }
        }

        function appendBubble(role, text, timeStr) {
            const row = document.createElement('div');
            row.className = `nova-msg-row ${role === 'user' ? 'is-user' : 'is-assistant'}`;

            const bubble = document.createElement('div');
            bubble.className = 'nova-bubble';
            bubble.innerHTML = formatMessageHtml(text);
            row.appendChild(bubble);

            const meta = document.createElement('div');
            meta.className = 'nova-msg-meta';
            const ts = document.createElement('span');
            ts.textContent = timeStr || nowLabel();
            meta.appendChild(ts);

            if (role === 'assistant') {
                const copyBtn = document.createElement('button');
                copyBtn.type = 'button';
                copyBtn.className = 'nova-copy-btn';
                copyBtn.innerHTML = '<i class="bi bi-clipboard"></i><span>Copy</span>';
                copyBtn.addEventListener('click', function () {
                    if (navigator.clipboard) {
                        navigator.clipboard.writeText(text || '').then(() => {
                            copyBtn.innerHTML = '<i class="bi bi-check2"></i><span>Copied</span>';
                            setTimeout(() => {
                                copyBtn.innerHTML = '<i class="bi bi-clipboard"></i><span>Copy</span>';
                            }, 1600);
                        });
                    }
                });
                meta.appendChild(copyBtn);
            }

            row.appendChild(meta);
            feed.appendChild(row);
            scrollToBottom();
        }

        function renderSuggestions(items) {
            suggestionsRow.innerHTML = '';
            (items || []).forEach(prompt => {
                const chip = document.createElement('button');
                chip.type = 'button';
                chip.className = 'nova-chip';
                chip.textContent = prompt;
                chip.addEventListener('click', () => sendMessage(prompt));
                suggestionsRow.appendChild(chip);
            });
        }

        function showTyping() {
            removeTyping();
            const typing = document.createElement('div');
            typing.id = 'novaTypingIndicator';
            typing.className = 'nova-typing';
            typing.innerHTML = '<span class="nova-typing-dot"></span><span class="nova-typing-dot"></span><span class="nova-typing-dot"></span>';
            feed.appendChild(typing);
            scrollToBottom();
        }

        function removeTyping() {
            const existing = document.getElementById('novaTypingIndicator');
            if (existing) existing.remove();
        }

        function showError(msg, retryMsg) {
            lastFailedMessage = retryMsg || '';
            if (errorText) errorText.textContent = msg || 'Unable to reach NOVA right now.';
            if (retryBtn) retryBtn.classList.toggle('d-none', !lastFailedMessage);
            if (errorBar) errorBar.classList.remove('d-none');
        }

        function hideError() {
            if (errorBar) errorBar.classList.add('d-none');
        }

        function loadPublicHistory() {
            try {
                const raw = sessionStorage.getItem(PUBLIC_HIST_KEY);
                return raw ? JSON.parse(raw) : [];
            } catch (e) {
                return [];
            }
        }

        function pushPublicHistory(role, text, timeStr) {
            if (isAuthenticated) return;
            try {
                const list = loadPublicHistory();
                list.push({ role, text, time: timeStr });
                sessionStorage.setItem(PUBLIC_HIST_KEY, JSON.stringify(list.slice(-30)));
            } catch (e) {}
        }

        async function bootstrapNova() {
            if (initialized) return;
            initialized = true;
            try {
                const resp = await fetch(`${initUrl}?path=${encodeURIComponent(window.location.pathname)}`, {
                    headers: { 'Accept': 'application/json' }
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) throw new Error('Init failed');

                welcomeMessage = data.welcome_message || welcomeMessage;
                defaultSuggestions = data.suggestions || [];

                if (statusEl) {
                    statusEl.textContent = data.meta && data.meta.online ? 'Available' : 'Offline';
                }
                if (engineEl && data.meta) {
                    engineEl.textContent = data.meta.engine_label || '';
                }
                if (onlineDot) {
                    onlineDot.classList.toggle('is-offline', !(data.meta && data.meta.online));
                }

                feed.innerHTML = '';
                appendBubble('assistant', welcomeMessage, 'Now');

                // Hydrate persisted conversation
                const hist = isAuthenticated ? (data.history || []) : loadPublicHistory();
                if (isAuthenticated) {
                    // Wipe any prior anonymous public session history once logged in
                    try { sessionStorage.removeItem(PUBLIC_HIST_KEY); } catch (e) {}
                }
                hist.forEach(item => appendBubble(item.role, item.text, item.time));
                renderSuggestions(defaultSuggestions);
            } catch (err) {
                if (statusEl) statusEl.textContent = 'Unavailable';
                if (engineEl) engineEl.textContent = 'Connection error';
                if (onlineDot) onlineDot.classList.add('is-offline');
                feed.innerHTML = '';
                appendBubble('assistant', welcomeMessage, nowLabel());
                showError('Could not load NOVA assistant status.', '');
            }
        }

        function setOpen(openState) {
            root.classList.toggle('is-open', openState);
            launcher.setAttribute('aria-expanded', openState ? 'true' : 'false');
            panel.setAttribute('aria-hidden', openState ? 'false' : 'true');
            try { sessionStorage.setItem(OPEN_STATE_KEY, openState ? '1' : '0'); } catch (e) {}
            if (openState) {
                bootstrapNova();
                setTimeout(() => { if (input) input.focus(); scrollToBottom(); }, 120);
            }
        }

        async function sendMessage(overrideText) {
            if (isBusy) return;
            const raw = overrideText !== undefined ? overrideText : input.value;
            const clean = (raw || '').trim();
            if (!clean) return;

            hideError();
            if (overrideText === undefined) {
                input.value = '';
                input.style.height = 'auto';
            }

            const tsUser = nowLabel();
            appendBubble('user', clean, tsUser);
            pushPublicHistory('user', clean, tsUser);

            isBusy = true;
            sendBtn.disabled = true;
            showTyping();

            try {
                const resp = await fetch(chatUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': csrfToken,
                        'Accept': 'application/json'
                    },
                    body: JSON.stringify({
                        message: clean,
                        path: window.location.pathname
                    })
                });
                const data = await resp.json();
                removeTyping();
                if (!resp.ok || !data.ok) {
                    showError(data.error || 'Request failed.', clean);
                    return;
                }
                const tsBot = nowLabel();
                appendBubble('assistant', data.reply, tsBot);
                pushPublicHistory('assistant', data.reply, tsBot);
                if (data.followups && data.followups.length) {
                    renderSuggestions(data.followups);
                }
            } catch (err) {
                removeTyping();
                showError('Network error while contacting NOVA.', clean);
            } finally {
                isBusy = false;
                sendBtn.disabled = false;
            }
        }

        async function clearConversation() {
            hideError();
            try { sessionStorage.removeItem(PUBLIC_HIST_KEY); } catch (e) {}
            try {
                await fetch(clearUrl, {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': csrfToken, 'Accept': 'application/json' }
                });
            } catch (e) {}
            feed.innerHTML = '';
            appendBubble('assistant', welcomeMessage, nowLabel());
            renderSuggestions(defaultSuggestions);
        }

        launcher.addEventListener('click', () => setOpen(!root.classList.contains('is-open')));
        closeBtn.addEventListener('click', () => setOpen(false));
        minBtn.addEventListener('click', () => setOpen(false));
        clearBtn.addEventListener('click', clearConversation);
        sendBtn.addEventListener('click', () => sendMessage());
        if (retryBtn) {
            retryBtn.addEventListener('click', () => {
                if (lastFailedMessage) sendMessage(lastFailedMessage);
            });
        }

        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });

        input.addEventListener('input', function () {
            this.style.height = 'auto';
            this.style.height = Math.min(this.scrollHeight, 92) + 'px';
        });

        // Hydrate status indicator silently on page load; restore open state across navigation
        bootstrapNova();
        try {
            if (sessionStorage.getItem(OPEN_STATE_KEY) === '1') {
                setOpen(true);
            }
        } catch (e) {}
    });
})();
