(function () {
  'use strict';
  var say = function (t) { document.getElementById('s').textContent = t; };
  var frame = document.getElementById('app');
  var query = new URLSearchParams(location.search);
  var name = query.get('a') || '';
  var key = query.get('k') || '';

  var tg = window.Telegram && window.Telegram.WebApp;
  var initData = tg && tg.initData;
  if (!initData) { say('Open this from the Telegram button'); return; }

  try { tg.ready(); tg.expand(); } catch (e) {}

  fetch('/session', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({ name: name, key: key, init_data: initData }) })
    .then(function (r) {
      return r.text().then(function (body) { return { status: r.status, body: body }; });
    })
    .then(function (res) {
      var page, error;
      if (res.status === 200) {
        try { page = JSON.parse(res.body).page; } catch (e) { page = undefined; }
      } else {
        try { error = JSON.parse(res.body).error; } catch (e) { error = undefined; }
      }
      if (res.status === 200 && typeof page === 'string') {
        frame.src = '/app/page?t=' + encodeURIComponent(page);
        frame.hidden = false;
        say('Signed in.');
      } else if (res.status === 401 && error === 'init_expired') {
        say('This screen is too old. Close it and tap the button again.');
      } else if (res.status === 404) {
        say('This page is no longer stored. Ask the agent for it again.');
      } else if (res.status === 403) {
        say('This device is not allowed to open the viewer.');
      } else if (res.status === 503) {
        say('Not ready. Tap the button again in a moment.');
      } else {
        say('Denied. Ask for a new button.');
      }
    })
    .catch(function () { say('Denied. Ask for a new button.'); });
})();
