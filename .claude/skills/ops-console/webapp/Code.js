/**
 * 運用の画面（info@ のウェブアプリ・段取り10・2026-12-16）。スマホで開き、回ごとの「今どの工程か・誰の番か・締切・次の画面」を見る。
 *
 * - 一覧（既定）: 回のフォルダの ops_state.json（backend/ops_state.py が作る）か、案件台帳のシートを読む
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
var UIS = { list: ['Index', '運用の一覧'], publish: ['Publish', '投稿の表の確認'], monthly: ['Monthly', '月1の報告'] };

function doGet(e) {
  var ui = (e && e.parameter && e.parameter.ui) || 'list';
  var page = UIS[ui] || UIS.list;
  return HtmlService.createHtmlOutputFromFile(page[0])
    .setTitle(page[1])
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, viewport-fit=cover');
}

function props_() { return PropertiesService.getScriptProperties(); }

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
      if (ok.decision === 'ok') { s.status = '済み'; s.who = ''; s.detail = (ok.by || '北原') + 'さんが OK'; }
      else { s.status = '用意中'; s.who = 'Claude'; s.detail = '直しの依頼があります'; }
    });
  } catch (err) { /* 読めなければ ops_state.json のまま */ }
}

function summarize_(st, folder) {
  var stages = st.stages || [], cur = null;
  for (var i = 0; i < stages.length; i++) if (stages[i].status !== '済み') { cur = stages[i]; break; }
  var turn = {};
  stages.forEach(function (s) {
    if ((s.status === '番' || s.status === '用意中') && s.who) s.who.split('・').forEach(function (w) { if (w) turn[w] = 1; });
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
  return JSON.stringify({ name: folder.getName(), plan: readJson_(planFile), ok: ok, approvers: approvers_() });
}

function approvers_() {
  var raw = props_().getProperty('APPROVERS') || '北原';
  return raw.split(/[、,]/).map(function (s) { return s.trim(); }).filter(String);
}

/** OK か直しを押す。decision は ok / fix。投稿も予約もしない（記録を残すだけ） */
function savePublishDecision(folderId, planId, decision, note, by) {
  if (decision !== 'ok' && decision !== 'fix') throw new Error('答えは ok か fix です');
  by = String(by || '').trim();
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
