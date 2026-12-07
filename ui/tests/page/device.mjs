// The U1 Control page in OrcaSlicer's Device tab, through a real print bridge (tests/test_device_tab.py starts the
// plugin, its bridge and a fake U1, then runs this): node ui/tests/page/device.mjs <bridge URL> <API key>
// The page is loaded the way PrinterWebView loads it: from the bridge's URL, with the fetch() wrapper OrcaSlicer 2.5.3
// adds once the page loaded (PrinterWebView::SendAPIKey, copied below) and no window.orca. Then once without the key,
// as in a browser outside OrcaSlicer. Prints one JSON line: what the page showed.
import { launch } from '@orca-plugins/ui-foundation/testing/chrome.mjs';

const [url, key] = process.argv.slice(2);
if (!url || !key) throw new Error('usage: device.mjs <bridge URL> <API key>');

// OrcaSlicer's own user script (src/slic3r/GUI/PrinterWebView.cpp, SendAPIKey), the key in place of its %s.
const ORCA_KEY_SCRIPT = `
    if (window.fetch) {
        const originalFetch = window.fetch;
        window.fetch = function(input, init = {}) {
            init.headers = init.headers || {};
            init.headers['X-API-Key'] = ${JSON.stringify(key)};
            return originalFetch(input, init);
        };
    }`;
const PROBES = `window.__t = { violations: [], errors: [], rejections: [] };
  document.addEventListener('securitypolicyviolation', e => __t.violations.push(e.violatedDirective + ' ' + e.blockedURI));
  window.addEventListener('error', e => __t.errors.push(String(e.message)));
  window.addEventListener('unhandledrejection', e => __t.rejections.push(String(e.reason)));
  // Each session's last poll: the shell's loader must abort its own when it is done, so it gives its slot at the
  // plugin back at once (pagehost lets two polls wait, up to 25 s each) instead of when the plugin next answers.
  __t.polls = {};
  { const f = window.fetch; window.fetch = function (input, init = {}) {
    const sid = init.headers && init.headers['X-Orca-Session'];
    if (String(input).endsWith('/orca/poll') && sid) __t.polls[sid] = init.signal || null;
    return f.call(this, input, init);
  }; }`;

const until = `async function until(fn, what, ms = 20000) {
  const end = Date.now() + ms;
  for (;;) { const v = fn(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise(r => setTimeout(r, 50)); }
}`;
const text = sel => `(document.querySelector(${JSON.stringify(sel)})?.textContent ?? '').trim()`;

const browser = await launch();
const out = {};
try {
  const p = await browser.newPage();
  await p.size(1280, 900);
  await p.init(PROBES + ORCA_KEY_SCRIPT);
  await p.goto(url);
  out.withKey = await p.evaluate(`(async () => { ${until}
    await until(() => document.querySelector('#app > *'), 'app mounted');
    await until(() => /firmware/i.test(${text('[data-test="firmware"]')}), 'connected to the U1');
    const sync = await until(() => document.querySelector('[data-test="sync"]'), 'Apply to project filaments');
    return { orca: typeof window.orca, firmware: ${text('[data-test="firmware"]')}, state: ${text('[data-test="conn-state"]')},
      syncDisabled: sync.disabled, syncTitle: sync.title, refused: !!document.querySelector('[data-test="devicetab-refused"]'),
      violations: __t.violations, errors: __t.errors, rejections: __t.rejections,
      // The shell's loader put the app's script and styles in under the response's nonce CSP: they ran, nothing blocked.
      polls: { sessions: Object.keys(__t.polls).length, aborted: Object.values(__t.polls).filter(s => s && s.aborted).length },
      shell: { loading: !!document.querySelector('#u1-load'), loader: !!document.querySelector('script:not([type])')?.nonce,
        module: [...document.querySelectorAll('script[type=module]')].map(s => !!s.nonce && s.text.length > 100000),
        styles: [...document.querySelectorAll('style')].some(s => s.textContent.length > 100000) } };
  })()`);
  await p.close();

  const q = await browser.newPage();
  await q.init(PROBES);
  await q.goto(url);
  out.withoutKey = await q.evaluate(`(async () => { ${until}
    await until(() => document.querySelector('[data-test="devicetab-refused"]'), 'refused banner');
    return { refused: ${text('[data-test="devicetab-refused"]')}, fromShell: !!document.querySelector('#u1-load[role=alert][data-test="devicetab-refused"]'), app: !!document.querySelector('#app > *'), violations: __t.violations, errors: __t.errors, rejections: __t.rejections };
  })()`);
  await q.close();
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
