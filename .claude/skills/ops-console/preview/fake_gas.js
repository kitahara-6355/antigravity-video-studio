/**
 * Apps Script の代わり（試験と手元の下見用）。webapp/Code.js をそのまま読み、シートと Drive だけ偽物にする。
 *   node preview/fake_gas.js call <world.json> <関数> [引数の JSON 配列]   … 1回呼んで、返りとシートの中身を出す
 *   node preview/fake_gas.js serve <world.json> [port]                     … 画面を手元で開く（?ui=publish なども可）
 * world.json: { now, webapp, sheets: { id: { タブ: [[...]] } }, files: [{ id, name, parent, json }], folders: [{ id, name, parent }] }
 * セルの { "$d": "2026-01-05T09:00:00+09:00" } は日付になる。
 */
const fs = require('fs'), path = require('path'), vm = require('vm'), http = require('http');

function load(worldPath) {
  const world = JSON.parse(fs.readFileSync(worldPath, 'utf8'), (k, v) => (v && v.$d ? new Date(v.$d) : v));
  const dir = world.webapp || path.join(__dirname, '..', 'webapp');
  const jst = (d, f) => {
    const p = {};
    new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tokyo', hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
      .formatToParts(d).forEach(x => { p[x.type] = x.value; });
    return f.replace(/'T'/, '\u0001').replace('yyyy', p.year).replace('MM', p.month).replace('dd', p.day).replace('HH', p.hour).replace('mm', p.minute).replace('ss', p.second).replace('\u0001', 'T');
  };
  const sheet = (tabs, name) => ({
    getName: () => name, getLastRow: () => tabs[name].length,
    getDataRange: () => ({ getValues: () => tabs[name].map(r => r.slice()), getDisplayValues: () => tabs[name].map(r => r.map(String)) }),
    getRange: (row, col) => { const g = { setFontWeight: () => g, setNumberFormat: () => g, setValues: v => { v.forEach((r, i) => { const t = tabs[name][row - 1 + i] = tabs[name][row - 1 + i] || []; r.forEach((c, j) => { t[col - 1 + j] = c; }); }); return g; } }; return g; },
    appendRow: r => tabs[name].push(r), setFrozenRows() {}
  });
  const book = id => {
    const tabs = (world.sheets || {})[id];
    if (!tabs) throw new Error('シートが開けません: ' + id);
    return { getId: () => id, getUrl: () => 'https://docs.google.com/spreadsheets/d/' + id + '/edit', getSheets: () => Object.keys(tabs).map(n => sheet(tabs, n)),
      getSheetByName: n => (tabs[n] ? sheet(tabs, n) : null), insertSheet: n => { tabs[n] = []; return sheet(tabs, n); }, setSpreadsheetTimeZone() {} };
  };
  const iter = a => { let i = 0; return { hasNext: () => i < a.length, next: () => a[i++] }; };
  world.files = world.files || []; world.folders = world.folders || [];
  const file = f => ({ getId: () => f.id, getName: () => f.name, getUrl: () => 'https://drive.google.com/file/d/' + f.id + '/view',
    getBlob: () => ({ getDataAsString: () => (f.text != null ? f.text : JSON.stringify(f.json)) }), setContent: t => { f.text = t; }, moveTo: d => { f.parent = d.getId(); },
    getParents: () => iter(world.folders.filter(d => d.id === f.parent).map(folder)) });
  const folder = d => ({ getId: () => d.id, getName: () => d.name, getUrl: () => 'https://drive.google.com/drive/folders/' + d.id,
    getFiles: () => iter(world.files.filter(f => f.parent === d.id).map(file)), getFilesByName: n => iter(world.files.filter(f => f.parent === d.id && f.name === n).map(file)),
    getFolders: () => iter(world.folders.filter(x => x.parent === d.id).map(folder)), createFile: (n, t) => { world.files.push({ id: 'new' + world.files.length, name: n, parent: d.id, text: t }); } });
  const cache = {};
  const RealDate = Date;
  class FakeDate extends RealDate { constructor(...a) { if (a.length || !world.now) super(...a); else super(world.now); } static [Symbol.hasInstance](x) { return Object.prototype.toString.call(x) === '[object Date]'; } static now() { return world.now ? RealDate.parse(world.now) : RealDate.now(); } }
  const html = name => {
    const t = fs.readFileSync(path.join(dir, name + '.html'), 'utf8').replace(/<\?!=\s*include_\('(\w+)'\)\s*\?>/g, (_, n) => html(n));
    return t;
  };
  const out = c => ({ getContent: () => c, setTitle() { return this; }, addMetaTag() { return this; } });
  const ctx = vm.createContext({ console, Date: FakeDate,
    HtmlService: { createHtmlOutputFromFile: n => out(html(n)), createTemplateFromFile: n => ({ evaluate: () => out(html(n)) }) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => (world.props || {})[k] || null, setProperty() {} }) },
    CacheService: { getScriptCache: () => ({ get: k => cache[k] || null, put: (k, v) => { cache[k] = v; }, remove: k => { delete cache[k]; } }) },
    LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
    ScriptApp: { getService: () => ({ getUrl: () => world.url || 'https://script.google.com/macros/s/TEST/exec' }) },
    Utilities: { formatDate: (d, tz, f) => jst(d, f) },
    SpreadsheetApp: { openById: book, create: n => { const id = 'book' + Object.keys(world.sheets).length; world.sheets[id] = { [n]: [] }; world.files.push({ id, name: n }); return book(id); } },
    DriveApp: { getFolderById: id => { const d = world.folders.find(x => x.id === id); if (!d) throw new Error('フォルダがありません'); return folder(d); },
      getFileById: id => file(world.files.find(f => f.id === id)),
      getFilesByName: n => iter(world.files.filter(f => f.name === n).map(file)),
      searchFiles: s => { const n = /title = "([^"]+)"/.exec(s)[1]; return iter(world.files.filter(f => f.name === n).map(file)); } } });
  vm.runInContext(fs.readFileSync(path.join(dir, 'Code.js'), 'utf8'), ctx);
  return { world, ctx, html };
}

const CLIENT = `<script>window.google={script:{url:{getLocation:function(f){var p={};new URLSearchParams(location.search).forEach(function(v,k){p[k]=v});f({parameter:p})}},run:(function mk(ok,ng){return new Proxy({},{get:function(_,k){
if(k==='withSuccessHandler')return function(f){return mk(f,ng)};if(k==='withFailureHandler')return function(f){return mk(ok,f)};
return function(){fetch('/rpc',{method:'POST',body:JSON.stringify([k,[].slice.call(arguments)])}).then(function(r){return r.json()}).then(function(r){if(r.error){if(ng)ng(new Error(r.error))}else if(ok)ok(r.value)},function(e){if(ng)ng(e)})}}})})()}};</script>`;

if (require.main === module) {
  const [mode, worldPath, a, b] = process.argv.slice(2);
  const { world, ctx, html } = load(worldPath);
  if (mode === 'call') {
    let res;
    try { res = { value: ctx[a](...JSON.parse(b || '[]')) }; } catch (e) { res = { error: e.message }; }
    console.log(JSON.stringify({ ...res, sheets: world.sheets }));
  } else {
    http.createServer((q, r) => {
      const u = new URL(q.url, 'http://x');
      if (u.pathname === '/rpc') {
        let t = '';
        q.on('data', c => { t += c; }).on('end', () => {
          const [fn, args] = JSON.parse(t);
          let res;
          try { res = { value: ctx[fn](...args) }; } catch (e) { res = { error: e.message }; }
          setTimeout(() => { r.setHeader('content-type', 'application/json'); r.end(JSON.stringify(res)); }, Number(process.env.DELAY || 150));
        });
        return;
      }
      if (u.pathname !== '/') { r.statusCode = 404; r.end(); return; }
      const page = { publish: 'Publish', monthly: 'Monthly' }[u.searchParams.get('ui')] || 'Index';
      r.setHeader('content-type', 'text/html; charset=utf-8');
      r.end(html(page).replace('<base target="_top">', '<base target="_top"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">' + CLIENT));
    }).listen(Number(a || 8123), () => console.log('http://localhost:' + (a || 8123)));
  }
}
module.exports = { load };
