(function () {
  'use strict';
  var q = new URLSearchParams(location.search);
  var $s = document.getElementById('s'), $r = document.getElementById('r'), frame = document.getElementById('app');
  var session = null, page = false, limiter = ShellValidate.makeLimiter(function () { return Date.now(); });
  function say(t) { $s.textContent = t; }              // textContent only: no HTML from any source is ever interpreted

  var tg = window.Telegram && window.Telegram.WebApp;
  var init = tg && tg.initData;
  if (!init) { say('Open this from the Telegram button (no Telegram data found).'); return; }
  try { tg.ready(); tg.expand(); } catch (e) {}

  fetch('/session', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({ launch: q.get('lt') || '', init_data: init }) })
    .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
    .then(function (j) {
      if (typeof j.page === 'string') {           // a handed-over page: load it by its one-use ticket; it is never listened to
        page = true; say('Signed in.');
        frame.src = '/app/game?t=' + encodeURIComponent(j.page);
      } else {
        session = j.session; say('Signed in. Play!');
        frame.src = '/app/game#shell=' + encodeURIComponent(location.origin) + (q.get('probe') === '1' ? '&probe' : '');
      }
      frame.hidden = false;
    })
    .catch(function () { say('Denied. Ask for a new button.'); });

  window.addEventListener('message', function (ev) {
    if (page) return;
    var v = ShellValidate.validate(ev, frame.contentWindow);
    if (!v.ok || !limiter()) return;
    var m = v.msg;
    if (m.type === 'score' && session) {
      fetch('/api/score', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + session },
                            body: JSON.stringify({ value: m.value }) })
        .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
        .then(function (j) { say('Score ' + m.value + ' saved. Best: ' + j.best); })
        .catch(function () { say('Score not saved.'); });
    } else if (m.type === 'probe') {
      $r.textContent = 'Sandbox probe (blocked = good):\n' + Object.keys(m.results).sort().map(function (k) { return '  ' + k + ': ' + m.results[k]; }).join('\n');
    }
  });
})();
