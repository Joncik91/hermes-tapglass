(function () {
  'use strict';
  var say = function (t) { document.getElementById('s').textContent = t; };
  var frame = document.getElementById('app');
  var list = document.getElementById('list');
  var all = document.getElementById('all');
  var query = new URLSearchParams(location.search);
  var name = query.get('a') || '';
  var key = query.get('k') || '';
  var menu = query.has('m') ? query.get('m') : null;

  var tg = window.Telegram && window.Telegram.WebApp;
  var initData = tg && tg.initData;
  if (!initData) { say('Open this from the Telegram button'); return; }

  var NAME = /^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$/;
  var HEX = /^[0-9a-f]{32}$/;

  var hideFrame = function () { if (frame.getAttribute('src')) frame.src = ''; frame.hidden = true; };
  var showList = function () { list.hidden = false; frame.hidden = true; all.hidden = true; };
  var newest = 0;

  var post = function (path, body, done) {
    fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify(body) })
      .then(function (r) {
        return r.text().then(function (text) { done({ status: r.status, body: text }); });
      })
      .catch(function () { done({ status: 0, body: '' }); });
  };

  // ---- /pages: the answer's shape is checked item by item; one wrong item refuses it all
  var goodItem = function (it) {
    if (!it || typeof it !== 'object') return false;
    var ks = Object.keys(it);
    if (ks.length !== 3 || ks.indexOf('name') < 0 || ks.indexOf('key') < 0 || ks.indexOf('date') < 0) return false;
    if (typeof it.name !== 'string' || !NAME.test(it.name)) return false;
    if (it.key !== null && (typeof it.key !== 'string' || !HEX.test(it.key))) return false;
    if (typeof it.date !== 'number' || it.date < 0 || it.date > 253402300799 || it.date % 1 !== 0) return false;
    return true;
  };

  var goodList = function (body) {
    var obj;
    try { obj = JSON.parse(body); } catch (e) { return null; }
    if (!obj || typeof obj !== 'object') return null;
    var ks = Object.keys(obj);
    if (ks.length !== 1 || ks[0] !== 'pages') return null;
    if (!Array.isArray(obj.pages) || obj.pages.length > 100) return null;
    for (var i = 0; i < obj.pages.length; i++) {
      if (!goodItem(obj.pages[i])) return null;
    }
    return obj.pages;
  };

  var addRows = function (pages) {
    while (list.firstChild) { list.removeChild(list.firstChild); }
    pages.forEach(function (p) {
      var row;
      if (p.key === null) {
        row = document.createElement('div');
        row.textContent = p.name + ' (damaged)';
      } else {
        row = document.createElement('button');
        row.textContent = p.name + ', ' + new Date(p.date * 1000).toISOString().slice(0, 10);
        row.onclick = function () { signIn(p.name, p.key); };
      }
      list.appendChild(row);
    });
  };

  // ---- answer of /pages to status text
  var pagesAnswer = function (res) {
    if (res.status === 0) {
      say('The viewer did not answer. Check the connection, then tap the button again.'); return;
    }
    var pages = res.status === 200 ? goodList(res.body) : null;
    if (res.status === 200 && pages !== null) {
      if (pages.length === 0) {
        say('No pages yet. Ask the agent for one.'); return;
      }
      addRows(pages);
      showList();
      say('');
      return;
    }
    if (res.status === 400) {
      say("This button's link is not valid. Send /tapglass menu on."); return;
    }
    var error;
    try { error = JSON.parse(res.body).error; } catch (e) { error = undefined; }
    if (res.status === 401 && error === 'init_expired') {
      say('This screen is too old. Close it and tap the button again.'); return;
    }
    if (res.status === 401) {
      say('Denied. Only the allowed Telegram user can open this.'); return;
    }
    if (res.status === 403) {
      say('This device is not allowed to open the viewer.'); return;
    }
    if (res.status === 404) {
      say("This button's link is no longer valid. Send /tapglass menu on."); return;
    }
    if (res.status === 429) {
      say('Too many tries. Wait a moment, then tap the button again.'); return;
    }
    if (res.status === 503) {
      say('Not ready. Tap the button again in a moment.'); return;
    }
    say('Something went wrong (' + res.status + '). Close this and tap the button again.');
  };

  var loadPages = function () {
    post('/pages', { menu: menu, init_data: initData }, pagesAnswer);
  };

  // ---- /session: sign in with one page of the list, or with a and k from the address
  var sessionAnswer = function (res) {
    var page, error;
    if (res.status === 200) {
      try { page = JSON.parse(res.body).page; } catch (e) { page = undefined; }
    } else {
      try { error = JSON.parse(res.body).error; } catch (e) { error = undefined; }
    }
    if (res.status === 200 && typeof page === 'string') {
      frame.src = '/app/page?t=' + encodeURIComponent(page);
      frame.hidden = false;
      list.hidden = true;
      if (menu !== null) { all.hidden = false; }
      say('Signed in.');
      return;
    } else if (res.status === 401 && error === 'init_expired') {
      say('This screen is too old. Close it and tap the button again.');
    } else if (res.status === 404) {
      say('This page is no longer stored. Ask the agent for it again.');
    } else if (res.status === 403) {
      say('This device is not allowed to open the viewer.');
    } else if (res.status === 503) {
      say('Not ready. Tap the button again in a moment.');
    } else if (res.status === 0 && menu !== null) {
      say('The viewer did not answer. Check the connection, then tap the button again.');
    } else {
      say('Denied. Ask for a new button.');
    }
    if (menu !== null) { showList(); }
  };

  var signIn = function (n, k) {
    hideFrame();
    var mine = ++newest;
    post('/session', { name: n, key: k, init_data: initData }, function (res) {
      if (mine !== newest) { return; }
      sessionAnswer(res);
    });
  };

  all.onclick = function () {
    hideFrame();
    all.hidden = true;
    list.hidden = false;
    say('');
  };

  try { tg.ready(); tg.expand(); } catch (e) {}

  if (menu !== null) {
    showList();
    loadPages();
  } else {
    signIn(name, key);
  }
})();
