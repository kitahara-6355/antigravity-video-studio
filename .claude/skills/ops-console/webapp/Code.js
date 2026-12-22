/**
 * 運用の画面（info@ のウェブアプリ・段取り10・2026-12-16、2026-12-23 に毎日の入口へ作り直し）。スマホで開き、「今日やること」を1つずつ片付ける。
 *
 * - 今日（既定）: 美麗さんの案件・SNS の投稿・事務の受付・対談の回を1つにまとめて出す（home）。
 *   読む先は Drive の「運用の画面_設定.json」に書く（このリポジトリは公開なので id を書かない）。
 *   押した答えは案件のシートのタブ「画面からの返事」に足すだけ（元の行は書き換えない）
 * - 対談の回: 回のフォルダの ops_state.json（backend/ops_state.py が作る）か、案件台帳のシートを読む
 * - 投稿の表（?ui=publish&ep=<回のフォルダ id>）: publish_plan.json を見て、北原さんが OK か直しを押す。
 *   押した記録を publish_ok.json（今の答え）とシート「運用の記録」（消さずに足す）に残すだけ。投稿・予約はしない
 * - 月1の報告（?ui=monthly）: backend/soul/monthly.py が書き出した growth_<月>.html と monthly_<月>.json を出す
 * どれも Business Standard の定額内（課金のある API は使わない）。
 * 設定はスクリプトのプロパティ（backend/config/ops_console.json の script_properties に一覧）。
 * 正本: kitahara-6355/antigravity-video-studio の .claude/skills/ops-console/webapp/（python -m backend.gas_deploy push ops-console）
 */
var STATE = 'ops_state.json';
var PLAN = 'publish_plan.json';
var OK_FILE = 'publish_ok.json';
var LOG_SHEET = '運用の記録';
var LOG_HEAD = ['日時', '回', '表の id', '答え', 'ひとこと', '人', 'json'];
// backend/config/ops_console.json の columns と同じ（テストで確かめる）
var DEFAULT_COLUMNS = { episode: '回', stage: '今の工程', turn: '誰の番', due: '締切', detail: 'ひとこと', updated: '更新' };
var STAGE_NAMES = { caption: '字幕の確認', pick: '選ぶ画面', finish: '仕上げの確認', publish: '投稿の表', upload: '予約投稿' };
var UIS = { list: ['Index', '今日やること'], publish: ['Publish', '投稿の表の確認'], monthly: ['Monthly', '月1の報告'] };

function doGet(e) {
  var ui = (e && e.parameter && e.parameter.ui) || 'list';
  var page = UIS[ui] || UIS.list;
  return HtmlService.createTemplateFromFile(page[0]).evaluate()
    .setTitle(page[1])
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, viewport-fit=cover');
}

/** 画面どうしで同じ見た目（Style.html）を差し込む */
function include_(name) { return HtmlService.createHtmlOutputFromFile(name).getContent(); }

function props_() { return PropertiesService.getScriptProperties(); }

/** 画面から: 入口のアドレス */
function homeUrl() { return appUrl_(); }

function appUrl_() { return ScriptApp.getService().getUrl(); }

function readJson_(file) {
  return JSON.parse(file.getBlob().getDataAsString('UTF-8'));
}

function fileIn_(folder, name) {
  var it = folder.getFilesByName(name);
  return it.hasNext() ? it.next() : null;
}

/** 列の名前（設定 LEDGER_COLUMNS で書いた所だけ上書き） */
function columns_() {
  var cols = {}, k;
  for (k in DEFAULT_COLUMNS) cols[k] = DEFAULT_COLUMNS[k];
  var raw = props_().getProperty('LEDGER_COLUMNS');
  if (raw) {
    var over = JSON.parse(raw);
    for (k in over) if (cols.hasOwnProperty(k)) cols[k] = String(over[k]);
  }
  return cols;
}

// ── 一覧 ─────────────────────────────────────────────────────────────

/** 回の一覧（締切の近い順・済みは後ろ）。SOURCE が sheet なら案件台帳から */
function listEpisodes() {
  var out = props_().getProperty('SOURCE') === 'sheet' ? fromSheet_() : fromFiles_();
  out.sort(function (a, b) {
    if (a.allDone !== b.allDone) return a.allDone ? 1 : -1;
    return (a.due || '9999') < (b.due || '9999') ? -1 : (a.due || '9999') > (b.due || '9999') ? 1 : 0;
  });
  return { episodes: out, monthlyUrl: appUrl_() + '?ui=monthly', source: props_().getProperty('SOURCE') || 'files' };
}

function fromFiles_() {
  var it = DriveApp.searchFiles('title = "' + STATE + '" and trashed = false');
  var out = [];
  while (it.hasNext() && out.length < 40) {
    var f = it.next(), ps = f.getParents();
    if (!ps.hasNext()) continue;
    var folder = ps.next(), st;
    try { st = readJson_(f); } catch (err) { continue; }  // 手で壊したファイルは飛ばす
    if (st.kind !== 'avs.ops_state') continue;
    overlayPublish_(folder, st);
    out.push(summarize_(st, folder));
  }
  return out;
}

/** 投稿の表の OK は押したその場で一覧に出す（ops_state.json の作り直しを待たない） */
function overlayPublish_(folder, st) {
  var okFile = fileIn_(folder, OK_FILE), planFile = fileIn_(folder, PLAN);
  if (!okFile || !planFile) return;
  try {
    var ok = readJson_(okFile), plan = readJson_(planFile);
    if (ok.plan_id !== plan.plan_id) return;
    (st.stages || []).forEach(function (s) {
      if (s.id !== 'publish' || s.status === '済み' || s.status === 'まだ') return;
      if (ok.decision === 'ok') { s.status = '済み'; s.who = ''; s.detail = person_(ok.by || '克洋') + 'さんが OK'; }
      else { s.status = '用意中'; s.who = 'Claude'; s.detail = '直しの依頼があります'; }
    });
  } catch (err) { /* 読めなければ ops_state.json のまま */ }
}

function summarize_(st, folder) {
  var stages = st.stages || [], cur = null;
  for (var i = 0; i < stages.length; i++) if (stages[i].status !== '済み') { cur = stages[i]; break; }
  var turn = {};
  stages.forEach(function (s) {
    if ((s.status === '番' || s.status === '用意中') && s.who) person_(s.who).split('・').forEach(function (w) { if (w) turn[w] = 1; });
  });
  var due = '';
  stages.forEach(function (s) { if (s.status !== '済み' && s.due && (!due || s.due < due)) due = s.due; });
  return {
    id: folder ? folder.getId() : '', name: st.recording || (folder ? folder.getName() : ''),
    stage: cur ? cur.name : 'すべて済み', stageId: cur ? cur.id : '', allDone: !cur,
    turn: Object.keys(turn).join('・'), due: due, detail: cur ? cur.detail : '',
    updated: st.updated_at || '',
    stages: stages.map(function (s) {
      return { id: s.id, name: s.name, status: s.status, who: s.who || '', due: s.due || '', detail: s.detail || '',
               link: folder && s.status === '番' ? link_(folder, s.id) : '' };  // 番の工程だけ（Drive を読む回数を減らす）
    })
  };
}

/** 次の画面へのリンク。字幕と選ぶ画面は caption-review のウェブアプリ（CAPTION_URL）に小分けのフォルダを付ける */
function link_(folder, stageId) {
  var cap = props_().getProperty('CAPTION_URL') || '';
  if (stageId === 'caption' || stageId === 'pick') {
    var pack = packWith_(folder, stageId === 'pick' ? 'choices.json' : 'review_pack.json');
    if (!pack || !cap) return '';
    return cap + '?pack=' + pack + (stageId === 'pick' ? '&ui=pick' : '');
  }
  if (stageId === 'finish') {
    var it = folder.getFiles();
    while (it.hasNext()) { var f = it.next(); if (/確認用.*\.mp4$/.test(f.getName())) return f.getUrl(); }
    return folder.getUrl();
  }
  if (stageId === 'publish') return appUrl_() + '?ui=publish&ep=' + folder.getId();
  return '';
}

/** 回のフォルダの直下か1つ下で、name のファイルがあるフォルダの id */
function packWith_(folder, name) {
  if (fileIn_(folder, name)) return folder.getId();
  var subs = folder.getFolders();
  while (subs.hasNext()) { var s = subs.next(); if (fileIn_(s, name)) return s.getId(); }
  return '';
}

function fromSheet_() {
  var id = props_().getProperty('LEDGER_SHEET_ID');
  if (!id) throw new Error('案件台帳のシートの id（LEDGER_SHEET_ID）が設定されていません');
  var ss = SpreadsheetApp.openById(id);
  var tab = props_().getProperty('LEDGER_TAB');
  var sh = tab ? ss.getSheetByName(tab) : ss.getSheets()[0];
  if (!sh) throw new Error('案件台帳にタブ「' + tab + '」がありません');
  var values = sh.getDataRange().getDisplayValues();
  if (values.length < 2) return [];
  var head = values[0], cols = columns_(), at = {};
  for (var k in cols) at[k] = head.indexOf(cols[k]);
  if (at.episode < 0) throw new Error('案件台帳に列「' + cols.episode + '」がありません（LEDGER_COLUMNS で列の名前を合わせる）');
  var get = function (row, key) { return at[key] >= 0 ? String(row[at[key]] || '') : ''; };
  return values.slice(1).filter(function (r) { return get(r, 'episode'); }).map(function (r) {
    var stage = get(r, 'stage');
    return { id: '', name: get(r, 'episode'), stage: stage, stageId: '', allDone: stage === 'すべて済み',
             turn: get(r, 'turn'), due: get(r, 'due'), detail: get(r, 'detail'), updated: get(r, 'updated'), stages: [] };
  });
}

// ── 投稿の表の確認 ─────────────────────────────────────────────────────

function epFolder_(folderId) {
  if (!/^[A-Za-z0-9_-]{10,}$/.test(String(folderId || ''))) throw new Error('回のフォルダの id が正しくありません');
  var folder = DriveApp.getFolderById(folderId);
  if (!fileIn_(folder, STATE) && !fileIn_(folder, PLAN)) throw new Error('このフォルダは運用の回のフォルダではありません');
  return folder;
}

/** 投稿の表と、いまの答え（JSON の文字列） */
function getPublishPlan(folderId) {
  var folder = epFolder_(folderId);
  var planFile = fileIn_(folder, PLAN);
  if (!planFile) throw new Error('投稿の表（' + PLAN + '）がまだありません');
  var okFile = fileIn_(folder, OK_FILE), ok = null;
  if (okFile) { try { ok = readJson_(okFile); } catch (err) { ok = null; } }
  if (ok) ok.by = person_(ok.by);
  return JSON.stringify({ name: folder.getName(), plan: readJson_(planFile), ok: ok, approvers: approvers_() });
}

function approvers_() {
  var raw = props_().getProperty('APPROVERS') || '克洋';
  return person_(raw).split(/[、,]/).map(function (s) { return s.trim(); }).filter(String);
}

/** OK か直しを押す。decision は ok / fix。投稿も予約もしない（記録を残すだけ） */
function savePublishDecision(folderId, planId, decision, note, by) {
  if (decision !== 'ok' && decision !== 'fix') throw new Error('答えは ok か fix です');
  by = person_(by).trim();
  if (approvers_().indexOf(by) < 0) throw new Error('投稿の表の OK を押せるのは ' + approvers_().join('・') + ' さんです');
  note = String(note || '').trim().slice(0, 2000);
  if (decision === 'fix' && !note) throw new Error('どこを直すかを書いてください');
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var folder = epFolder_(folderId);
    var planFile = fileIn_(folder, PLAN);
    if (!planFile) throw new Error('投稿の表がありません');
    var plan = readJson_(planFile);
    if (plan.plan_id !== planId) throw new Error('表が作り直されています。開き直してから押してください');
    if (decision === 'ok' && plan.errors && plan.errors.length) throw new Error('表に直す所があるので OK にできません');
    var rec = { kind: 'avs.publish_ok', version: 1, plan_id: planId, decision: decision, note: note, by: by,
                at: new Date().toISOString(), items: (plan.items || []).length };
    var body = JSON.stringify(rec, null, 1);
    var okFile = fileIn_(folder, OK_FILE);
    if (okFile) okFile.setContent(body); else folder.createFile(OK_FILE, body, 'application/json');
    logSheet_(folder).appendRow([new Date(), folder.getName(), planId, decision === 'ok' ? 'OK' : '直し', note, by, body]);
    return rec;
  } finally { lock.releaseLock(); }
}

/** 押した記録（消さずに足す）。回のフォルダのシート「運用の記録」 */
function logSheet_(folder) {
  var f = fileIn_(folder, LOG_SHEET), ss;
  if (f) ss = SpreadsheetApp.openById(f.getId());
  else {
    ss = SpreadsheetApp.create(LOG_SHEET);
    ss.setSpreadsheetTimeZone('Asia/Tokyo');
    DriveApp.getFileById(ss.getId()).moveTo(folder);
    var sh0 = ss.getSheets()[0];
    sh0.getRange(1, 1, 1, LOG_HEAD.length).setValues([LOG_HEAD]).setFontWeight('bold');
    sh0.setFrozenRows(1);
  }
  return ss.getSheets()[0];
}

// ── 月1の報告 ──────────────────────────────────────────────────────────

function monthlyFolder_() {
  var id = props_().getProperty('MONTHLY_FOLDER_ID');
  if (!id) throw new Error('月1の報告のフォルダ（MONTHLY_FOLDER_ID）が設定されていません');
  return DriveApp.getFolderById(id);
}

/** 置いてある月の一覧（新しい順） */
function listMonths() {
  var it = monthlyFolder_().getFiles(), months = {};
  while (it.hasNext()) {
    var m = /^growth_(\d{4}-\d{2})(_\d+)?\.html$/.exec(it.next().getName());
    if (m) months[m[1]] = 1;
  }
  return Object.keys(months).sort().reverse();
}

/** その月の1枚（HTML）と数（monthly_<月>.json のうち画面に出す所）。番号つきの出し直しがあれば一番新しい物 */
function getMonthly(month) {
  if (!/^\d{4}-\d{2}$/.test(String(month || ''))) throw new Error('月は 2026-12 の形です');
  var folder = monthlyFolder_();
  var pick = function (prefix, ext) {
    var it = folder.getFiles(), best = null, bestN = 0;
    var re = new RegExp('^' + prefix + month + '(?:_(\\d+))?\\.' + ext + '$');
    while (it.hasNext()) {
      var f = it.next(), m = re.exec(f.getName());
      if (m) { var n = Number(m[1] || 1); if (n >= bestN) { best = f; bestN = n; } }
    }
    return best;
  };
  var htmlFile = pick('growth_', 'html'), jsonFile = pick('monthly_', 'json');
  if (!htmlFile) throw new Error(month + ' の報告がまだありません');
  var out = { month: month, html: htmlFile.getBlob().getDataAsString('UTF-8'), summary: null };
  if (jsonFile) {
    try {
      var rep = readJson_(jsonFile), ov = rep.overall || {};
      out.summary = { voices: ov.voices, people: ov.people, episodes: (ov.episodes || []).length,
                      within: ov.episodes_within_target, withMinutes: ov.episodes_with_minutes,
                      target: ov.target_minutes, proposals: (rep.proposals || []).length };
    } catch (err) { out.summary = null; }
  }
  return out;
}

// ── 今日（毎日の入口）────────────────────────────────────────────────────

var SETTINGS_FILE = '運用の画面_設定.json';
var REPLY_TAB = '画面からの返事';
var REPLY_HEAD = ['日時', '番号', '案件', '人', '返事', 'ひとこと', 'いつまで', 'しるし'];
var REPLIES = ['済んだ', 'あとで', 'ひとこと', '取り消し'];
var PEOPLE = '克洋 美麗'.split(' ');
var HOME_CACHE = 'home_v2';

/** 読む先の一覧（casesSheet・snsSheet・officeSheet・officeUrl・links）。無い物は、その欄を出さない */
function settings_() {
  var cache = CacheService.getScriptCache(), hit = cache.get('settings');
  if (hit) return JSON.parse(hit);
  var it = DriveApp.getFilesByName(SETTINGS_FILE);
  if (!it.hasNext()) return {};
  var s = readJson_(it.next());
  cache.put('settings', JSON.stringify(s), 600);
  return s;
}

/** 見出しつきの表を、見出しを名前にした行の並びにする */
function table_(sh) {
  var v = sh.getDataRange().getValues(), head = v.shift() || [];
  return v.map(function (r) {
    var o = {};
    head.forEach(function (h, i) { if (h !== '') o[String(h)] = r[i]; });
    return o;
  });
}

function day_(d) { return Utilities.formatDate(d, 'Asia/Tokyo', 'yyyy-MM-dd'); }
function stamp_(d) { return Utilities.formatDate(d, 'Asia/Tokyo', "yyyy-MM-dd'T'HH:mm"); }
/** 画面に出す名前（2026-12-23: 美麗さんも名字が北原なので「克洋」と出す）。前の記録や回の状態ファイルの「北原」もここでそろえる */
function person_(s) { return String(s || '').replace(/北原さん/g, '克洋さん').replace(/(^|[・:、,\s"])北原(?=$|[・:、,\s"])/g, '$1克洋'); }
function text_(v) { return v instanceof Date ? day_(v) : String(v == null ? '' : v).trim(); }
function plusDays_(day, n) { return day_(new Date(Date.parse(day + 'T00:00:00+09:00') + n * 86400000)); }

/** 文の中から期限を1つ選ぶ。曜日つきの「12/27（日）」→「2026-12-27」→「12/27」の順に信じる。年は受付日から決める */
function dueOf_(v, received) {
  if (v instanceof Date) return day_(v);
  var s = String(v || ''), base = text_(received) || day_(new Date());
  var md = function (m) {
    var y = Number(base.slice(0, 4)), out = '-' + ('0' + m[1]).slice(-2) + '-' + ('0' + m[2]).slice(-2);
    return y + out < base.slice(0, 10) ? (y + 1) + out : y + out;
  };
  var a = /(\d{1,2})\/(\d{1,2})[（(][月火水木金土日][）)]/.exec(s);
  if (a) return md(a);
  var b = /\d{4}-\d{2}-\d{2}/.exec(s);
  if (b) return b[0];
  var c = /(?:^|[^\d\/])(\d{1,2})\/(\d{1,2})(?![\d\/])/.exec(s);
  return c ? md(c) : '';
}

function urlIn_(s) { var m = /https?:\/\/[^\s）)」、。]+/.exec(String(s || '')); return m ? m[0] : ''; }
function noUrl_(s) { return String(s || '').replace(/https?:\/\/[^\s）)」、。]+/g, '').trim(); }
function nothing_(s) { return !s || /^(なし|無し|[—–ー-])/.test(s); }
/** 済んだ・あとでを押した時の中身のしるし。中身が変わったら、前の答えは使わずもう一度出す */
function mark_(s) {
  var h = 5381, t = String(s);
  for (var i = 0; i < t.length; i++) h = ((h * 33) ^ t.charCodeAt(i)) >>> 0;
  return h.toString(36);
}

function caseTasks_(rows) {
  var tasks = [], moving = [];
  rows.forEach(function (r) {
    var id = text_(r['番号']), state = text_(r['状態']), title = text_(r['案件']);
    if (!id || !title || /^(完了|中止)/.test(state)) return;
    var due = dueOf_(r['完了日'], r['受付日']), next = text_(r['次の一手（誰が）']), wait = /^(保留|待ち)/.test(state);
    var own = {
      '美麗': text_(r['美麗さんのやること']),
      '克洋': r.hasOwnProperty('克洋さんのやること') ? text_(r['克洋さんのやること']) : r.hasOwnProperty('北原さんのやること') ? text_(r['北原さんのやること']) : (/北原さん|克洋さん/.test(next) ? next : '')
    };
    var any = false;
    if (!wait) PEOPLE.forEach(function (who) {
      var body = own[who];
      if (nothing_(body)) return;
      any = true;
      tasks.push({ key: id + ':' + who, who: who, title: title, body: noUrl_(body), due: due, reply: true, mark: mark_(body + due),
                   url: urlIn_(body) || (who === '美麗' ? urlIn_(next) : ''), label: '開く', from: '案件' });
    });
    if (!any) moving.push({ title: title, state: state, body: noUrl_(next), due: due, wait: wait });
  });
  return { tasks: tasks, moving: moving };
}

/** 画面で押した答えを重ねる。済んだ＝終わった所へ、あとで＝その日まで出さない */
function applyReplies_(tasks, replies, today) {
  var last = {}, notes = {};
  replies.forEach(function (r) {
    var k = person_(r['番号']), what = text_(r['返事']);
    if (what === 'ひとこと') { notes[k + '|' + text_(r['しるし'])] = text_(r['ひとこと']); return; }
    last[k] = { what: what, mark: text_(r['しるし']), until: text_(r['いつまで']) };
  });
  var open = [], done = [], later = [];
  tasks.forEach(function (t) {
    var a = last[t.key];
    t.note = notes[t.key + '|' + t.mark] || '';
    if (a && a.mark === t.mark && a.what === '済んだ') done.push(t);
    else if (a && a.mark === t.mark && a.what === 'あとで' && a.until > today) { t.until = a.until; later.push(t); }
    else open.push(t);
  });
  return { open: open, done: done, later: later };
}

/** 事務の受付（office-automation の事務台帳）の待っている数。1件ずつの中身はここには出さない */
function officeTasks_(set, today) {
  var ss = SpreadsheetApp.openById(set.officeSheet), sh = ss.getSheetByName(set.officeTab || '受付台帳'), out = [];
  if (!sh) return out;
  var from = plusDays_(today, -14), n = { ask: 0, check: 0 };
  table_(sh).forEach(function (r) {
    if (!text_(r['受付番号'])) return;
    var st = text_(r['状態']), kind = text_(r['区分']), ok = text_(r['確認']), furikae = text_(r['件']).indexOf('口座振替') === 0;
    if (furikae && st === '美麗さん確認待ち' && ok !== 'OK') n.ask++;
    if (furikae && st === '直し待ち') n.check++;
    if (furikae) return;
    var unsure = st === '予約' && (kind === 'K99' || text_(r['行き先案']) === '90_要確認' || ok === '外して' || ok === '聞く');
    var near = r['期限'] && ['済', '確定', '古い版'].indexOf(st) < 0 && text_(r['期限']) <= plusDays_(today, 3);
    var mail = text_(r['入口']) === 'メール' && (kind === 'K99' || text_(r['確からしさ']) === '低') && !ok && text_(r['受付日時']).slice(0, 10) >= from;
    if (unsure || near || mail) n.check++;
  });
  // 事務の画面の鍵はシート「画面の鍵」だけに置き、開くたびに読む（写しを作らない）
  var keys = {}, ks = ss.getSheetByName('画面の鍵');
  if (ks) table_(ks).forEach(function (r) { keys[text_(r['人'])] = text_(r['鍵']); });
  var link = function (name) { return set.officeUrl && keys[name] ? set.officeUrl + '?k=' + encodeURIComponent(keys[name]) : ''; };
  if (n.check) out.push({ key: 'office:克洋', who: '克洋', title: '届いた書類・メールを見る', body: n.check + ' 件、しまう先や中身の確認を待っています', due: '',
                          count: n.check, url: link('克洋さん'), label: '片付ける', from: '事務' });
  if (n.ask) out.push({ key: 'office:美麗', who: '美麗', title: '口座振替の書類を見る', body: n.ask + ' 件、確認を待っています', due: '',
                        count: n.ask, url: link('美麗さん'), label: '見る', from: '事務' });
  return out;
}

/** 投稿: これからの予定・最近の数字・今月の本数・チャンネルの目安 */
function posts_(set, now) {
  var ss = SpreadsheetApp.openById(set.snsSheet), today = day_(now), month = today.slice(0, 7);
  var views = {}, likes = {};
  table_(ss.getSheetByName('実績')).forEach(function (r) {
    var id = text_(r['投稿ID']);
    if (id && r['再生・表示'] !== '') { views[id] = Number(r['再生・表示']) || 0; likes[id] = Number(r['いいね']) || 0; }  // 下の行ほど新しい
  });
  var quota = 0, active = {};
  table_(ss.getSheetByName('顧客')).forEach(function (r) {
    if (text_(r['顧客ID']) && text_(r['状態']) !== '停止') { active[text_(r['顧客ID'])] = 1; quota += Number(r['月の投稿本数（契約）']) || 0; }
  });
  var up = [], done = [], posted = 0;
  table_(ss.getSheetByName('投稿予定')).forEach(function (r) {
    var id = text_(r['投稿ID']), st = text_(r['状態']);
    var at = st === '投稿済み' && r['投稿日時（実際）'] instanceof Date ? r['投稿日時（実際）'] : r['予定日時'];
    if (!id || !active[text_(r['顧客ID'])] || st === '中止' || !(at instanceof Date)) return;
    var full = text_(r['タイトル']) || text_(r['本文']).slice(0, 30);
    var item = { id: id, title: full.replace(/\s*[｜|].*$/, '').replace(/\s*#\S+/g, '') || full, sns: text_(r['SNS']), at: stamp_(at), status: st, url: urlIn_(r['投稿URL']) };
    if (st === '投稿済み') {
      if (item.at.slice(0, 7) === month) posted++;
      item.views = views.hasOwnProperty(id) ? views[id] : null;
      item.likes = likes[id] || 0;
      done.push(item);
    } else if (item.at.slice(0, 10) >= plusDays_(today, -7)) {
      item.late = at.getTime() < now.getTime();
      up.push(item);
    }
  });
  up.sort(function (a, b) { return a.at < b.at ? -1 : 1; });
  done.sort(function (a, b) { return a.at < b.at ? 1 : -1; });
  var ch = null;
  var sh = ss.getSheetByName('チャンネル');
  if (sh) table_(sh).forEach(function (r) {
    if (r['計測日'] instanceof Date) ch = { day: day_(r['計測日']), subs: Number(r['登録者']) || 0, hours: Number(r['長尺の総再生時間（365日・時間）']) || 0,
                                           shorts: Number(r['Shortsの再生（90日）']) || 0 };
  });
  return { up: up.slice(0, 20), recent: done.slice(0, 8), posted: posted, quota: quota, channel: ch, sheet: ss.getUrl() };
}

function stageTasks_(eps) {
  var out = [];
  eps.forEach(function (ep) {
    ep.stages.forEach(function (s) {
      if (s.status !== '番') return;
      person_(s.who).split('・').forEach(function (who) {
        if (PEOPLE.indexOf(who) < 0) return;
        out.push({ key: 'ep:' + ep.id + ':' + s.id + ':' + who, who: who, title: s.name, sub: ep.name, body: s.detail, due: s.due, url: s.link, label: '開く', from: '対談' });
      });
    });
  });
  return out;
}

/** 今日の画面の中身をまとめて返す（JSON の文字列）。1つ読めなくても、ほかは出す */
function home(fresh) {
  var cache = CacheService.getScriptCache(), hit = fresh ? null : cache.get(HOME_CACHE);
  if (hit) return hit;
  var now = new Date(), today = day_(now), set = settings_(), problems = [];
  var part = function (name, on, fn, empty) {
    if (!on) return empty;
    try { return fn(); } catch (err) { console.error(name + ': ' + err); problems.push(name); return empty; }
  };
  var cases = part('お願いごと', set.casesSheet, function () {
    var ss = SpreadsheetApp.openById(set.casesSheet), rs = ss.getSheetByName(REPLY_TAB);
    var c = caseTasks_(table_(ss.getSheetByName('案件')));
    c.replies = rs ? table_(rs) : [];
    return c;
  }, { tasks: [], moving: [], replies: [] });
  var eps = part('対談の回', true, function () { return listEpisodes().episodes; }, []);
  var office = part('事務', set.officeSheet, function () { return officeTasks_(set, today); }, []);
  var posts = part('投稿', set.snsSheet, function () { return posts_(set, now); }, null);
  var a = applyReplies_(cases.tasks, cases.replies, today);
  var open = a.open.concat(stageTasks_(eps), office);
  open.sort(function (x, y) { return (x.due || '9999') < (y.due || '9999') ? -1 : (x.due || '9999') > (y.due || '9999') ? 1 : 0; });
  var out = person_(JSON.stringify({ today: today, at: stamp_(now), people: PEOPLE, tasks: open, done: a.done, later: a.later, moving: cases.moving,
                             posts: posts, episodes: eps, links: set.links || [], monthlyUrl: appUrl_() + '?ui=monthly',
                             ready: !!set.casesSheet, problems: problems }));
  if (out.length < 90000 && !problems.length) cache.put(HOME_CACHE, out, 300);
  return out;
}

/** 今日の画面で押した答えを1行足す。元の案件の行は変えない */
function saveReply(key, what, note, days, mark) {
  if (REPLIES.indexOf(what) < 0) throw new Error('返事の種類が正しくありません');
  var m = /^([A-Za-z]+-\d+):(.+)$/.exec(String(key || ''));
  if (!m || PEOPLE.indexOf(m[2]) < 0) throw new Error('この項目には返事を付けられません');
  note = String(note || '').trim().slice(0, 1000);
  if (what === 'ひとこと' && !note) throw new Error('ひとことを書いてください');
  var set = settings_();
  if (!set.casesSheet) throw new Error('設定（' + SETTINGS_FILE + '）がまだありません');
  var until = what === 'あとで' ? plusDays_(day_(new Date()), Math.min(14, Math.max(1, Number(days) || 1))) : '';
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var ss = SpreadsheetApp.openById(set.casesSheet);
    var row = table_(ss.getSheetByName('案件')).filter(function (r) { return text_(r['番号']) === m[1]; })[0];
    if (!row) throw new Error('この項目はもうありません。更新してください');
    var sh = ss.getSheetByName(REPLY_TAB);
    if (!sh) {
      sh = ss.insertSheet(REPLY_TAB, ss.getSheets().length);
      sh.getRange(1, 1, 1, REPLY_HEAD.length).setValues([REPLY_HEAD]).setFontWeight('bold');
      sh.setFrozenRows(1);
    }
    // 文字のまま入れる（「=」で始まるひとことを式にしない・日付を書き換えない）
    var vals = [stamp_(new Date()), String(key), text_(row['案件']), m[2], what, note, until, String(mark || '').slice(0, 12)];
    sh.getRange(sh.getLastRow() + 1, 1, 1, vals.length).setNumberFormat('@').setValues([vals]);
  } finally { lock.releaseLock(); }
  CacheService.getScriptCache().remove(HOME_CACHE);
  return true;
}
