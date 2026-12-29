// The page shell's loader (scripts/emit.mjs puts it in src/u1control/ui/app.html). OrcaSlicer shows a plugin page with
// SetPage, which WebView2 caps at about 2 MB, so the app's script and styles (app.js, app.css) come from the plugin in
// parts: {type: "__asset", id, name, part} -> {type: "reply", id, result: {text, parts, sha256}}. Inside OrcaSlicer
// through window.orca; in the Device tab (the print bridge's page, no window.orca yet) through the bridge's channel
// (POST /orca/message, POST /orca/poll; the app's own channel starts later). Each asset is checked against the
// sha256 and size the build writes into ASSETS, with a small SHA-256 of its own: crypto.subtle is missing
// outside a secure context (OrcaSlicer's SetPage page). The inserted <style> and <script> carry this script's nonce
// (the Device tab's CSP allows only scripts with it).
(function () {
  var ASSETS = __ASSETS__;
  var WAIT = window.__u1AssetWait || 15000;   // ms a part may take; asked once more, then the error shows
  var TEXTS = {
    en: ['Loading U1 Control…', 'U1 Control couldn’t load', 'Close this window or tab and open it again. If it keeps happening, reinstall U1 Control.',
      'This page only works in OrcaSlicer', 'Open it from OrcaSlicer’s Device tab, or use the U1 Control tab. In the Device tab, select the printer preset again so OrcaSlicer reloads it.'],
    pt: ['Carregando o U1 Control…', 'Não foi possível carregar o U1 Control', 'Feche esta janela ou aba e abra de novo. Se continuar acontecendo, reinstale o U1 Control.',
      'Esta página só funciona no OrcaSlicer', 'Abra pela aba Dispositivo do OrcaSlicer ou use a aba U1 Control. Na aba Dispositivo, selecione o perfil da impressora de novo para o OrcaSlicer recarregá-la.'],
    es: ['Cargando U1 Control…', 'No se pudo cargar U1 Control', 'Cierre esta ventana o pestaña y vuelva a abrirla. Si sigue pasando, reinstale U1 Control.',
      'Esta página solo funciona en OrcaSlicer', 'Ábrala desde la pestaña Dispositivo de OrcaSlicer o use la pestaña U1 Control. En la pestaña Dispositivo, vuelva a elegir el perfil de la impresora para que OrcaSlicer la recargue.'],
    de: ['U1 Control wird geladen…', 'U1 Control konnte nicht geladen werden', 'Schließen Sie dieses Fenster oder diesen Tab und öffnen Sie es erneut. Passiert das weiterhin, installieren Sie U1 Control neu.',
      'Diese Seite funktioniert nur in OrcaSlicer', 'Öffnen Sie sie über den Geräte-Tab von OrcaSlicer oder nutzen Sie den Tab U1 Control. Wählen Sie im Geräte-Tab das Druckerprofil erneut, damit OrcaSlicer sie neu lädt.'],
    zh: ['正在加载 U1 Control…', 'U1 Control 无法加载', '请关闭此窗口或标签页后重新打开。如果仍然出现，请重新安装 U1 Control。',
      '此页面只能在 OrcaSlicer 中使用', '请从 OrcaSlicer 的设备标签页打开，或使用 U1 Control 标签页。如果已在设备标签页中，请重新选择打印机预设，让 OrcaSlicer 重新加载页面。'],
    pl: ['Wczytywanie U1 Control…', 'Nie udało się wczytać U1 Control', 'Zamknij to okno lub kartę i otwórz je ponownie. Jeśli to się powtarza, zainstaluj U1 Control ponownie.',
      'Ta strona działa tylko w OrcaSlicer', 'Otwórz ją z karty Urządzenie w OrcaSlicer albo użyj karty U1 Control. W karcie Urządzenie wybierz ponownie profil drukarki, aby OrcaSlicer ją przeładował.'],
    cs: ['Načítání U1 Control…', 'U1 Control se nepodařilo načíst', 'Zavři toto okno nebo kartu a otevři je znovu. Pokud se to opakuje, přeinstaluj U1 Control.',
      'Tato stránka funguje jen v OrcaSliceru', 'Otevři ji z karty Zařízení v OrcaSliceru, nebo použij kartu U1 Control. Na kartě Zařízení znovu vyber profil tiskárny, ať ji OrcaSlicer načte znovu.'],
    ru: ['Загрузка U1 Control…', 'Не удалось загрузить U1 Control', 'Закройте это окно или вкладку и откройте снова. Если это повторяется, переустановите U1 Control.',
      'Эта страница работает только в OrcaSlicer', 'Откройте её на вкладке «Устройство» в OrcaSlicer или используйте вкладку U1 Control. На вкладке «Устройство» заново выберите профиль принтера, чтобы OrcaSlicer перезагрузил её.'],
    fr: ['Chargement de U1 Control…', 'Impossible de charger U1 Control', 'Fermez cette fenêtre ou cet onglet et rouvrez-le. Si le problème persiste, réinstallez U1 Control.',
      'Cette page ne fonctionne que dans OrcaSlicer', 'Ouvrez-la depuis l’onglet Appareil d’OrcaSlicer, ou utilisez l’onglet U1 Control. Dans l’onglet Appareil, sélectionnez à nouveau le profil d’imprimante pour qu’OrcaSlicer la recharge.'],
  };
  var nonce = (document.currentScript && document.currentScript.nonce) || '';
  // In the head, so the page's text (body.textContent) holds none of this; it starts once the body is there.
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', main); else main();

  function main() {
  var box = document.getElementById('u1-load');

  // The language as the app picks it (src/core/i18n.ts): the choice in Settings, OrcaSlicer's, then the browser's.
  var boot = {};
  try { boot = JSON.parse(document.getElementById('u1-boot').textContent) || {}; } catch (e) { /* the defaults */ }
  var pick = function (v) { return typeof v === 'string' ? TEXTS[v.trim().replace(/_/g, '-').toLowerCase().split('-')[0]] : undefined; };
  var pref = boot.pref;
  if (!pick(pref) && pref !== 'auto') { try { pref = localStorage.getItem('u1control.lang'); } catch (e) { pref = null; } }
  var T = pick(pref) || pick(boot.lang) || (navigator.languages || [navigator.language]).map(pick).filter(Boolean)[0] || TEXTS.en;
  var lang = T === TEXTS.zh ? 'zh-CN' : T === TEXTS.pt ? 'pt-BR' : Object.keys(TEXTS).filter(function (k) { return TEXTS[k] === T; })[0];
  document.documentElement.lang = lang;
  box.textContent = T[0];

  // What watches the app start (armed once its script is in): torn down by fail() and once the app shows.
  var app = document.getElementById('app'), seen = null, timer = null, failed = false;
  var broke = function (e) { fail('app.js: ' + (e && e.message || 'error')); };
  function disarm() { clearTimeout(timer); removeEventListener('error', broke); }

  function fail(detail, refused) {
    disarm();
    if (failed) return;   // the first reason stands
    failed = true;
    box.textContent = '';
    box.setAttribute('role', 'alert');
    if (refused) box.setAttribute('data-test', 'devicetab-refused');
    var lines = refused ? [T[3], T[4]] : [T[1], T[2], detail];
    lines.forEach(function (text, i) {
      var el = document.createElement(i ? 'p' : 'strong');
      el.textContent = text;
      if (i === 2) el.style.opacity = '.7';
      box.appendChild(el);
    });
  }

  function sha256(text) {
    var K = [], H = [], n = 0, c, j;
    var frac = function (x) { return (x - Math.floor(x)) * 4294967296 | 0; };
    for (c = 2; n < 64; c++) {
      for (j = 2; j * j <= c && c % j; j++);
      if (j * j > c) { if (n < 8) H[n] = frac(Math.sqrt(c)); K[n++] = frac(Math.cbrt(c)); }
    }
    var b = new TextEncoder().encode(text), len = b.length, w = new Int32Array(((len + 8 >> 6) + 1) << 4), W = new Int32Array(64), i;
    for (i = 0; i < len; i++) w[i >> 2] |= b[i] << (24 - (i & 3) * 8);
    w[len >> 2] |= 0x80 << (24 - (len & 3) * 8);
    w[w.length - 1] = len * 8;
    for (i = 0; i < w.length; i += 16) {
      var A = H[0], B = H[1], C = H[2], D = H[3], E = H[4], F = H[5], G = H[6], X = H[7];
      for (j = 0; j < 64; j++) {
        if (j < 16) W[j] = w[i + j];
        else {
          var p = W[j - 15], q = W[j - 2];
          W[j] = W[j - 16] + ((p >>> 7 | p << 25) ^ (p >>> 18 | p << 14) ^ (p >>> 3)) + W[j - 7] + ((q >>> 17 | q << 15) ^ (q >>> 19 | q << 13) ^ (q >>> 10)) | 0;
        }
        var t1 = X + ((E >>> 6 | E << 26) ^ (E >>> 11 | E << 21) ^ (E >>> 25 | E << 7)) + (E & F ^ ~E & G) + K[j] + W[j] | 0;
        var t2 = ((A >>> 2 | A << 30) ^ (A >>> 13 | A << 19) ^ (A >>> 22 | A << 10)) + (A & B ^ A & C ^ B & C) | 0;
        X = G; G = F; F = E; E = D + t1 | 0; D = C; C = B; B = A; A = t1 + t2 | 0;
      }
      H = [H[0] + A | 0, H[1] + B | 0, H[2] + C | 0, H[3] + D | 0, H[4] + E | 0, H[5] + F | 0, H[6] + G | 0, H[7] + X | 0];
    }
    return H.map(function (v) { return ('0000000' + (v >>> 0).toString(16)).slice(-8); }).join('');
  }

  // The way to the plugin: OrcaSlicer's window.orca, or the print bridge's channel for the Device tab's page.
  var waiting = {};   // id -> reply handler
  var receive = function (m) {
    var done = m && m.type === 'reply' && waiting[m.id];
    if (done) { delete waiting[m.id]; done(m); }
  };
  // Picked at the first message, not when the shell starts: OrcaSlicer may inject window.orca a little later.
  var route = null, stop = function () {};
  function orcaRoute() {
    window.orca.onMessage(receive);
    return function (m) { window.orca.postMessage(m); return Promise.resolve(); };
  }
  function channelRoute() {
    var session = Array.prototype.map.call(crypto.getRandomValues(new Uint8Array(16)), function (x) { return (x + 256).toString(16).slice(1); }).join('');
    var polling = true, aborter = window.AbortController ? new AbortController() : null;
    var call = function (path, body, signal) {
      return fetch(path, { method: 'POST', cache: 'no-store', credentials: 'same-origin', body: JSON.stringify(body), signal: signal,
        headers: { 'Content-Type': 'application/json', 'X-Orca-Session': session } }).then(function (r) {
        if (r.status === 401 || r.status === 403) throw new Error('refused');
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r;
      });
    };
    // The poll's slot at the plugin (two at once) is given back at once: the app's own channel and a reload need it.
    stop = function () { polling = false; if (aborter) aborter.abort(); };
    (function poll() {
      if (!polling) return;
      call('/orca/poll', {}, aborter && aborter.signal).then(function (r) { return r.json(); }).then(function (data) {
        (data && data.messages || []).forEach(receive);
        poll();
      }, function () { if (polling) setTimeout(poll, 1000); });
    })();
    return function (m) { return call('/orca/message', m); };
  }
  function bridge() {
    if (!route) {
      route = new Promise(function (resolve, reject) {
        var end = Date.now() + 2000;
        (function look() {
          if (window.orca) resolve(orcaRoute());
          else if (/^https?:$/.test(location.protocol)) resolve(channelRoute());   // the Device tab: the print bridge's page
          else if (Date.now() > end) reject(new Error('no OrcaSlicer bridge'));
          else setTimeout(look, 50);
        })();
      });
    }
    return route;
  }
  var send = function (m) { return bridge().then(function (post) { return post(m); }); };

  var seq = 0;
  function ask(name, part, tries) {
    return new Promise(function (resolve, reject) {
      var id = '__asset:' + name + ':' + part + ':' + (++seq);
      var timedOut = false;
      var timer = setTimeout(function () {
        timedOut = true;
        delete waiting[id];
        if (tries > 1) ask(name, part, tries - 1).then(resolve, reject);
        else reject(new Error(name + ' part ' + (part + 1) + ': no answer'));
      }, WAIT);
      waiting[id] = function (m) {
        clearTimeout(timer);
        if ('error' in m) reject(new Error(name + ': ' + m.error));
        else resolve(m.result || {});
      };
      send({ type: '__asset', id: id, name: name, part: part }).catch(function (e) {
        if (timedOut) return;   // this attempt is over: the retry (or its own "no answer") decides
        clearTimeout(timer);
        delete waiting[id];
        reject(e);
      });
    });
  }

  function load(name) {
    var want = ASSETS[name], texts = [];
    var next = function (part) {
      return ask(name, part, 2).then(function (r) {
        if (typeof r.text !== 'string' || typeof r.parts !== 'number') throw new Error(name + ' part ' + (part + 1) + ': missing');
        if (r.sha256 !== want[0]) throw new Error(name + ': another version of U1 Control answered');
        texts.push(r.text);
        return part + 1 < r.parts ? next(part + 1) : texts.join('');
      });
    };
    return next(0).then(function (text) {
      if (new TextEncoder().encode(text).length !== want[1] || sha256(text) !== want[0]) throw new Error(name + ': damaged');
      return text;
    });
  }

  Promise.all([load('app.css'), load('app.js')]).then(function (got) {
    stop();
    var style = document.createElement('style');
    style.textContent = got[0];
    if (nonce) style.setAttribute('nonce', nonce);
    document.head.appendChild(style);
    // The loading line (or an error shown meanwhile: a host script's error, a slow start) goes once the app shows
    // something (Vue fills #app when it mounts). An error before that, or no app after WAIT, shows the error.
    seen = new MutationObserver(function () {
      if (!app.firstChild) return;
      seen.disconnect();
      disarm();
      box.remove();
    });
    seen.observe(app, { childList: true });
    timer = setTimeout(function () { broke({ message: 'did not start' }); }, WAIT);
    addEventListener('error', broke);
    var script = document.createElement('script');
    script.type = 'module';
    if (nonce) script.setAttribute('nonce', nonce);
    script.textContent = got[1];
    document.head.appendChild(script);
  }).catch(function (e) {
    stop();
    fail(String(e && e.message || e), e && e.message === 'refused');
  });
  }
})();
