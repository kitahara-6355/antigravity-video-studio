/**
 * 字幕の朱入れ（info@ のウェブアプリ）。スマホで開き、2 人で同じ印を見て直す。
 *
 * - 動画: Drive の「_確認用_<版>_小分け」フォルダ（review_pack.json と seg_*.ts）を要る所だけ渡す
 * - 印: 同じフォルダのシート「朱入れの印」に 1 行 1 印。Claude はこのシートを読んで直しに使う
 * - 一緒に見る: 進める人の再生位置を CacheService に置き、もう片方が 1 秒ごとに読む
 * - 生の声: 同じシートの「生の声」タブに 1 操作 1 行で足す（消さない・書き換えない）。ひとことの感想もここに入る。
 *   Claude は backend/soul/voice_ledger.py で人ごと・お客様ごとの記録に足す（2026-12-16 北原さん）
 * - 選ぶ画面（?ui=pick・Pick.html）: 同じフォルダの choices.json の問い（サムネ・曲など）に答え、直したい場面を残す。
 *   答えはシートの「選んだもの」「直したい場面」タブに入り、どの操作も「生の声」にも 1 行足す（2026-12-16）
 *   文字の案（kind text）とスライダー（kind slider）の答えは saveAnswer。生の声には同じ「選んだ」で answer を付けて足す
 * どれも Business Standard の定額内（課金のある API は使わない）。
 * 正本: kitahara-6355/antigravity-video-studio の .claude/skills/caption-review/webapp/
 * 送るのはクラウドから python -m backend.gas_deploy push|deploy caption-review（決定0012・CLAUDE.md 第7条）。PC の clasp は予備
 */
var PACK = 'review_pack.json';
var SHEET_NAME = '朱入れの印';
var HEAD = ['id', '時刻', '字幕', '正しくは', 'メモ', '状態', '付けた人', '更新', 'json'];
var VOICE_SHEET = '生の声';
// backend/soul/voice_ledger.py の VOICE_HEAD と同じ順
var VOICE_HEAD = ['記録id', '日時', '人', 'お客様', '回', '種類', '字幕', '元の字', '選んだ字', 'ひとこと', 'json'];
var DEFAULT_CUSTOMER = '美麗書院';
var CHOICES = 'choices.json';
var PICK_SHEET = '選んだもの';
var PICK_HEAD = ['id', '問い', '選んだもの', 'ひとこと', '人', '更新', 'json'];
var SCENE_SHEET = '直したい場面';
var SCENE_HEAD = ['id', '時刻', '近くの字幕', 'してほしいこと', '人', '更新', 'json'];

function doGet(e) {
  // ?ui=pick は選ぶ画面（サムネ・曲・直したい場面）。それ以外は字幕の画面
  var pick = e && e.parameter && e.parameter.ui === 'pick';
  return HtmlService.createHtmlOutputFromFile(pick ? 'Pick' : 'Index')
    .setTitle(pick ? '選んでください' : '字幕の朱入れ')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, viewport-fit=cover');
}

/** Drive にある確認用の小分けの一覧（新しい順） */
function listPacks() {
  var url = ScriptApp.getService().getUrl();
  var it = DriveApp.searchFiles('title = "' + PACK + '" and trashed = false');
  var out = [];
  while (it.hasNext() && out.length < 30) {
    var f = it.next(), ps = f.getParents();
    if (!ps.hasNext()) continue;
    var folder = ps.next();
    var name = folder.getName();
    var up = folder.getParents();
    if (up.hasNext()) name = up.next().getName() + ' / ' + name;
    out.push({ id: folder.getId(), name: name, at: f.getLastUpdated().getTime(), url: url + '?pack=' + folder.getId() });
  }
  out.sort(function (a, b) { return b.at - a.at; });
  return out;
}

function packFile_(packId) {
  var it = DriveApp.getFolderById(packId).getFilesByName(PACK);
  if (!it.hasNext()) throw new Error('確認用の控え（' + PACK + '）がありません');
  return it.next();
}

/** 字幕の控えと小分けの一覧（JSON の文字列） */
function getPack(packId) {
  var text = packFile_(packId).getBlob().getDataAsString('UTF-8');
  var ids = JSON.parse(text).segments.map(function (s) { return s.id; }).join(',');
  CacheService.getScriptCache().put('ids_' + packId, ids, 21600);
  return text;
}

/** 小分け 1 つ（base64）。その回の小分け以外は渡さない */
function getSeg(packId, fileId) {
  var cache = CacheService.getScriptCache();
  var ids = cache.get('ids_' + packId);
  if (ids === null) { getPack(packId); ids = cache.get('ids_' + packId) || ''; }
  if ((',' + ids + ',').indexOf(',' + fileId + ',') < 0) throw new Error('この回の動画ではありません');
  return Utilities.base64Encode(DriveApp.getFileById(fileId).getBlob().getBytes());
}

/** 小分けをまとめて（base64 の配列）。1 回の往復で数個取って待ち時間を減らす */
function getSegs(packId, fileIds) {
  if (!fileIds || fileIds.length > 12) throw new Error('一度に取れるのは 12 個までです');
  return fileIds.map(function (id) { return getSeg(packId, id); });
}

function sheet_(packId) {
  var props = PropertiesService.getScriptProperties();
  var key = 'sheet_' + packId, id = props.getProperty(key);
  if (id) { try { return SpreadsheetApp.openById(id).getSheets()[0]; } catch (e) { /* 消されていたら作り直す */ } }
  var folder = DriveApp.getFolderById(packId);
  var it = folder.getFilesByName(SHEET_NAME);
  var ss;
  if (it.hasNext()) ss = SpreadsheetApp.openById(it.next().getId());
  else {
    ss = SpreadsheetApp.create(SHEET_NAME);
    ss.setSpreadsheetTimeZone('Asia/Tokyo');
    DriveApp.getFileById(ss.getId()).moveTo(folder);
    var sh = ss.getSheets()[0];
    sh.getRange(1, 1, 1, HEAD.length).setValues([HEAD]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  props.setProperty(key, ss.getId());
  return ss.getSheets()[0];
}

function readMarks_(packId) {
  var sh = sheet_(packId), n = sh.getLastRow() - 1, marks = {};
  if (n > 0) sh.getRange(2, 1, n, HEAD.length).getValues().forEach(function (r) {
    if (r[0] && r[8]) { try { marks[r[0]] = JSON.parse(r[8]); } catch (e) { /* 手で壊した行は飛ばす */ } }
  });
  return marks;
}

function version_(packId) {
  return Number(PropertiesService.getScriptProperties().getProperty('ver_' + packId) || 0);
}

/** 印（版が変わった時だけ）と、一緒に見る位置 */
function poll(packId, since, withLive) {
  var cache = CacheService.getScriptCache();
  var ver = version_(packId), out = { ver: ver };
  if (ver !== since) {
    var hit = cache.get('marks_' + packId + '_' + ver);
    out.marks = hit ? JSON.parse(hit) : readMarks_(packId);
    if (!hit) { var s = JSON.stringify(out.marks); if (s.length < 90000) cache.put('marks_' + packId + '_' + ver, s, 600); }
  }
  if (withLive) { var live = cache.get('live_' + packId); if (live) out.live = JSON.parse(live); }
  return out;
}

function clock_(t) { t = Math.max(0, t || 0); var m = Math.floor(t / 60), s = Math.floor(t % 60); return m + ':' + (s < 10 ? '0' : '') + s; }

/** 印を足す・変える・消す。kind は set / update / delete。新しい版の番号を返す */
function saveMark(packId, id, kind, json, by) {
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sh = sheet_(packId), n = sh.getLastRow() - 1, row = -1, cur = null;
    if (n > 0) {
      var ids = sh.getRange(2, 1, n, 1).getValues();
      for (var i = 0; i < n; i++) if (ids[i][0] === id) { row = i + 2; break; }
    }
    if (row > 0) { try { cur = JSON.parse(sh.getRange(row, 9).getValue()); } catch (e) { cur = null; } }
    var after = cur;
    if (kind === 'delete') { if (row > 0) sh.deleteRow(row); }
    else {
      var body = JSON.parse(json || '{}');
      var m = kind === 'update' && cur ? Object.assign(cur, body) : body;
      var vals = [id, clock_(m.t), String(m.text || '').replace(/\n/g, ' / '), String(m.fix || '').replace(/\n/g, ' / '),
        m.note || '', m.state || '', m.by || by || '', new Date(), JSON.stringify(m)];
      if (row > 0) sh.getRange(row, 1, 1, vals.length).setValues([vals]);
      else sh.appendRow(vals);
      after = m;
    }
    try { addVoice_(packId, { type: 'mark', op: kind, markId: id, mark: after || {} }, by || (after && after.by)); }
    catch (e) { console.error('生の声に足せませんでした: ' + e); }  // 声が足せなくても印の保存は止めない
    var ver = version_(packId) + 1;
    PropertiesService.getScriptProperties().setProperty('ver_' + packId, String(ver));
    return ver;
  } finally { lock.releaseLock(); }
}

/** 一緒に見る: 進める人の位置を置く（2 分で消える） */
function setLive(packId, json) {
  CacheService.getScriptCache().put('live_' + packId, json, 120);
  return true;
}

// ── 生の声（消さずに足すだけ）──────────────────────────────────────────

/** 声の種類（backend/soul/voice_ledger.py の classify と同じ決め方） */
function voiceKind_(op, m) {
  if (op === 'delete') return '取り消し';
  m = m || {};
  if (m.cut) return '切る';
  if (String(m.note || '').indexOf('カット候補を残す') === 0) return '残す';
  if (m.state === 'ok') return 'このまま';
  if (m.state === 'fixed' && String(m.fix || '').trim()) return '直した';
  return '印だけ';
}

function voiceSheet_(packId) {
  var ss = sheet_(packId).getParent();
  var sh = ss.getSheetByName(VOICE_SHEET);
  if (!sh) {
    sh = ss.insertSheet(VOICE_SHEET);
    sh.getRange(1, 1, 1, VOICE_HEAD.length).setValues([VOICE_HEAD]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  return sh;
}

/** お客様と回の名前（review_pack.json の customer・label。無ければ美麗書院） */
function packInfo_(packId) {
  var cache = CacheService.getScriptCache(), key = 'info_' + packId, hit = cache.get(key);
  if (hit) return JSON.parse(hit);
  var info = { customer: DEFAULT_CUSTOMER, episode: '' };
  try {
    var p = JSON.parse(packFile_(packId).getBlob().getDataAsString('UTF-8'));
    info.customer = p.customer || PropertiesService.getScriptProperties().getProperty('customer') || DEFAULT_CUSTOMER;
    info.episode = p.label || p.run || '';
  } catch (e) { /* 控えが読めなくても声は足す */ }
  cache.put(key, JSON.stringify(info), 21600);
  return info;
}

function addVoice_(packId, ev, by) {
  var info = packInfo_(packId);
  ev.id = Utilities.getUuid();
  ev.at = new Date().toISOString();
  ev.by = by || '';
  ev.customer = info.customer;
  ev.episode = info.episode;
  var flat = function (v) { return String(v || '').replace(/\n/g, ' / '); };
  var kind, cap = '', text = '', fix = '', note = '';
  if (ev.type === 'comment') { kind = 'ひとこと'; note = ev.text; }
  else if (ev.type === 'pick') { kind = '選んだ'; text = ev.qTitle || ev.q; fix = ev.optionLabel || ev.option; note = ev.note; }
  else if (ev.type === 'scene') {
    var sc = ev.scene || {};
    kind = ev.op === 'delete' ? '取り消し' : '直したい場面';
    cap = sc.cap != null ? sc.cap : ''; text = sc.text; note = sc.note;
  } else {
    var m = ev.mark || {};
    kind = voiceKind_(ev.op, m);
    cap = m.cap != null ? m.cap : ''; text = m.text; fix = m.fix; note = m.note;
  }
  voiceSheet_(packId).appendRow([ev.id, new Date(), ev.by, ev.customer, ev.episode, kind,
    cap, flat(text), flat(fix), flat(note), JSON.stringify(ev)]);
  return ev.id;
}

/** ひとことの感想（画面・仕上がり・音楽・サムネなど）。字幕に結び付かない声 */
function saveVoice(packId, text, by, about) {
  text = String(text || '').trim();
  if (!text) throw new Error('ひとことが空です');
  if (text.length > 2000) throw new Error('ひとことは 2000 字までです');
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try { return addVoice_(packId, { type: 'comment', text: text, about: String(about || '') }, by); }
  finally { lock.releaseLock(); }
}

// ── 選ぶ画面（サムネ・曲・直したい場面）────────────────────────────────

/** 問いの控え choices.json（JSON の文字列）。問いに出す絵と音だけを渡せるよう id を覚える */
function getChoices(packId) {
  var it = DriveApp.getFolderById(packId).getFilesByName(CHOICES);
  if (!it.hasNext()) throw new Error('選ぶものがまだ置かれていません（' + CHOICES + '）');
  var text = it.next().getBlob().getDataAsString('UTF-8');
  var ids = [];
  (JSON.parse(text).questions || []).forEach(function (q) {
    // 絵と音（file のある物）だけ。文字の案の id は案の名前で、Drive のファイルではない
    (q.options || []).forEach(function (o) { if (o.id && o.file) ids.push(o.id); });
  });
  CacheService.getScriptCache().put('assets_' + packId, ids.join(','), 21600);
  return text;
}

function choices_(packId) { return JSON.parse(getChoices(packId)); }

/** 問いの絵か音 1 つ（{mime, b64}）。choices.json に無いファイルは渡さない */
function getAsset(packId, fileId) {
  var cache = CacheService.getScriptCache();
  var ids = cache.get('assets_' + packId);
  if (ids === null) { getChoices(packId); ids = cache.get('assets_' + packId) || ''; }
  if ((',' + ids + ',').indexOf(',' + fileId + ',') < 0) throw new Error('この回の選ぶものではありません');
  var blob = DriveApp.getFileById(fileId).getBlob();
  return { mime: blob.getContentType(), b64: Utilities.base64Encode(blob.getBytes()) };
}

function tab_(packId, name, head) {
  var ss = sheet_(packId).getParent();
  var sh = ss.getSheetByName(name);
  if (!sh) {
    sh = ss.insertSheet(name);
    sh.getRange(1, 1, 1, head.length).setValues([head]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  return sh;
}

function readTab_(sh, width) {
  var n = sh.getLastRow() - 1, out = {};
  if (n > 0) sh.getRange(2, 1, n, width).getValues().forEach(function (r) {
    if (r[0] && r[width - 1]) { try { out[r[0]] = JSON.parse(r[width - 1]); } catch (e) { /* 手で壊した行は飛ばす */ } }
  });
  return out;
}

function upsert_(sh, id, vals) {
  var n = sh.getLastRow() - 1;
  if (n > 0) {
    var ids = sh.getRange(2, 1, n, 1).getValues();
    for (var i = 0; i < n; i++) if (ids[i][0] === id) {
      if (vals) sh.getRange(i + 2, 1, 1, vals.length).setValues([vals]); else sh.deleteRow(i + 2);
      return;
    }
  }
  if (vals) sh.appendRow(vals);
}

/** いまの答え（問いごと・人ごと）と直したい場面 */
function readPicks(packId) {
  return {
    picks: readTab_(tab_(packId, PICK_SHEET, PICK_HEAD), PICK_HEAD.length),
    scenes: readTab_(tab_(packId, SCENE_SHEET, SCENE_HEAD), SCENE_HEAD.length)
  };
}

/** 問いに答える（同じ人が答え直したら上書き。生の声には答えるたびに足す） */
function savePick(packId, qId, optionId, note, by) {
  by = String(by || '').trim();
  if (!by) throw new Error('名前が空です');
  note = String(note || '').trim().slice(0, 2000);
  var q = (choices_(packId).questions || []).filter(function (x) { return x.id === qId; })[0];
  if (!q) throw new Error('問いが見つかりません: ' + qId);
  var o = null;
  if (optionId) {
    o = (q.options || []).filter(function (x) { return x.key === optionId; })[0];
    if (!o) throw new Error('選んだものが問いにありません: ' + optionId);
  } else if (!note) throw new Error('選ぶか、ひとことを書いてください');
  var label = o ? (o.label || o.key) : 'ほかの案';
  var body = { q: qId, qTitle: q.title || qId, option: optionId || '', optionLabel: label, note: note, by: by, at: new Date().toISOString() };
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    upsert_(tab_(packId, PICK_SHEET, PICK_HEAD), qId + ':' + by,
      [qId + ':' + by, body.qTitle, label, note, by, new Date(), JSON.stringify(body)]);
    try { addVoice_(packId, { type: 'pick', q: qId, qTitle: body.qTitle, option: body.option, optionLabel: label, note: note }, by); }
    catch (e) { console.error('生の声に足せませんでした: ' + e); }
    return body;
  } finally { lock.releaseLock(); }
}

/** スライダーの値の言葉（例「60%（約18分になります）」）。preview は値以下で一番近い物 */
function sliderLabel_(q, v) {
  var label = String(v) + (q.unit || '');
  var named = (q.labels || {})[String(v)];
  var best = null;
  (q.preview || []).forEach(function (p) { if (p.at <= v && (!best || p.at > best.at)) best = p; });
  var words = [named, best && best.text].filter(function (x) { return x; });
  return words.length ? label + '（' + words.join('・') + '）' : label;
}

/**
 * 文字の案・スライダーの問いに答える。answerJson は {"pick": 案の id} か {"free": 自分で書いた文}、
 * スライダーは {"value": 数}。同じ人が答え直したら「選んだもの」は上書き、生の声には答えるたびに足す
 */
function saveAnswer(packId, qId, answerJson, by) {
  by = String(by || '').trim();
  if (!by) throw new Error('名前が空です');
  var q = (choices_(packId).questions || []).filter(function (x) { return x.id === qId; })[0];
  if (!q) throw new Error('問いが見つかりません: ' + qId);
  var a = JSON.parse(answerJson || '{}'), answer, option = '', label;
  if (q.kind === 'text') {
    if (a.pick) {
      var o = (q.options || []).filter(function (x) { return x.id === a.pick; })[0];
      if (!o) throw new Error('選んだ案が問いにありません: ' + a.pick);
      answer = { pick: o.id }; option = o.id; label = o.text;
    } else {
      var free = String(a.free || '').trim();
      if (!q.allow_free) throw new Error('この問いは案から選んでください');
      if (!free) throw new Error('自分で書く欄が空です');
      if (free.length > 2000) throw new Error('自分で書く欄は 2000 字までです');
      answer = { free: free }; label = free;
    }
  } else if (q.kind === 'slider') {
    var v = Number(a.value), k = (v - q.min) / q.step;
    if (a.value === null || a.value === '' || !isFinite(v) || v < q.min || v > q.max || Math.abs(k - Math.round(k)) > 1e-6) {
      throw new Error('スライダーの値が目盛りにありません: ' + a.value);
    }
    answer = { value: v }; label = sliderLabel_(q, v);
  } else throw new Error('この問いは文字の案かスライダーではありません: ' + qId);
  var body = { q: qId, qTitle: q.title || qId, kind: q.kind, answer: answer, option: option, optionLabel: label,
    note: '', by: by, at: new Date().toISOString() };
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    upsert_(tab_(packId, PICK_SHEET, PICK_HEAD), qId + ':' + by,
      [qId + ':' + by, body.qTitle, String(label).replace(/\n/g, ' / '), '', by, new Date(), JSON.stringify(body)]);
    try { addVoice_(packId, { type: 'pick', q: qId, qTitle: body.qTitle, option: option, optionLabel: label, note: '', answer: answer }, by); }
    catch (e) { console.error('生の声に足せませんでした: ' + e); }
    return body;
  } finally { lock.releaseLock(); }
}

/** 直したい場面を足す・書き直す・消す。kind は set / delete */
function saveScene(packId, id, kind, json, by) {
  if (!/^s[0-9a-z]{4,24}$/.test(String(id || ''))) throw new Error('場面の id が正しくありません');
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sh = tab_(packId, SCENE_SHEET, SCENE_HEAD), sc;
    if (kind === 'delete') { sc = readTab_(sh, SCENE_HEAD.length)[id] || {}; upsert_(sh, id, null); }
    else {
      sc = JSON.parse(json || '{}');
      sc.note = String(sc.note || '').trim().slice(0, 2000);
      if (!sc.note) throw new Error('してほしいことを書いてください');
      sc.by = by || sc.by || '';
      sc.at = new Date().toISOString();
      upsert_(sh, id, [id, clock_(sc.t), String(sc.text || '').replace(/\n/g, ' / '), sc.note, sc.by, new Date(), JSON.stringify(sc)]);
    }
    try { addVoice_(packId, { type: 'scene', op: kind, sceneId: id, scene: sc }, by || sc.by); }
    catch (e) { console.error('生の声に足せませんでした: ' + e); }
    return sc;
  } finally { lock.releaseLock(); }
}
