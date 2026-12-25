#!/usr/bin/env node
// 読んで直す画面（既定の画面・2026-12-09）を確かめる: 字幕が全部並ぶ・横にはみ出さない・動画が上に残る・
// 初めは「見てほしい所」だけ・行をタップして直すと次の所が開く・「取り消す」で戻る・変えずに押すと OK・全部済むとお礼が出る・
// 押す所が 44px 以上・ページの JS エラーが無い。
// 前の画面（印・要確認の片付け・カット候補）は layout_check.js（?ui=old）で確かめる。
"use strict";
const fs=require("fs"),http=require("http"),path=require("path");
const {chromium}=require(path.join(require("child_process").execFileSync("npm",["root","-g"],{encoding:"utf8"}).trim(),"playwright"));
const [SHEET,VIDEO]=process.argv.slice(2);
if(!SHEET||!VIDEO){console.error("使い方: node read_check.js <review_captions.json（i=5 に要確認があること）> <動画 .webm>");process.exit(2);}
const S_FLAGS=JSON.parse(fs.readFileSync(SHEET,"utf8")).flags.length;
const SRC=path.join(__dirname,"layout_check.js");
const lc=fs.readFileSync(SRC,"utf8");
const STUB=lc.match(/const STUB = `([\s\S]*?)`;/)[1];
const SKEL=eval(lc.match(/const SKELETON = ([\s\S]*?);\n/)[1]);
const html=SKEL+STUB+fs.readFileSync(path.join(__dirname,"caption_review.html"),"utf8");
const server=http.createServer((q,r)=>{const b=q.url.split("?")[0]==="/"?html:q.url==="/f/video"?fs.readFileSync(VIDEO):q.url==="/f/sheet"?fs.readFileSync(SHEET):null;
 if(!b){r.writeHead(404);r.end();return;} r.writeHead(200,{"Content-Type":b===html?"text/html; charset=utf-8":"application/octet-stream"});r.end(b);});
(async()=>{await new Promise(r=>server.listen(0,"127.0.0.1",r));const url="http://127.0.0.1:"+server.address().port+"/";
const b=await chromium.launch();const errs=[];
for (const [w,h] of [[390,844],[360,740],[1280,800]]) {
 const p=await b.newPage({viewport:{width:w,height:h}});p.on("pageerror",e=>errs.push(String(e)));p.on("console",m=>{if(m.type()==="error")errs.push(m.text())});
 await p.goto(url);await p.waitForSelector(".rrow:not([hidden])",{timeout:20000});await p.waitForTimeout(1500);
 const shot=(x)=>p.screenshot({path:path.join(process.env.SHOT_DIR||require("os").tmpdir(),`r_${w}_${x}.png`)});
 const vis=()=>p.$$eval(".rrow",x=>x.filter(e=>!e.hidden).length), left=()=>p.$eval("#rdLeft",e=>e.textContent), cls=(k)=>p.$eval(`.rrow[data-k='${k}']`,e=>e.className);
 const small=()=>p.$$eval("button,select",x=>x.filter(e=>e.getClientRects().length&&e.getBoundingClientRect().height<44).map(e=>e.id||e.textContent));
 const out={n:await p.$$eval(".rrow",x=>x.length),first:await vis(),left0:await left(),small:await small()};
 out.sw=await p.evaluate(()=>document.documentElement.scrollWidth);
 await shot("top");
 await p.click(".rrow[data-k='5']");await p.waitForTimeout(900);
 out.label=[await p.textContent(".rd-ed .done")];
 await p.fill(".rd-ed textarea","直した字幕のテスト");out.label.push(await p.textContent(".rd-ed .done"));await p.waitForTimeout(300);
 await shot("edit");out.smallEd=await small();
 out.vidTop=await p.$eval(".screen",e=>e.getBoundingClientRect().top);
 await p.click(".rd-ed .done");await p.waitForTimeout(900);
 out.fixed=await p.$eval(".rrow[data-k='5']",e=>e.className+" | "+e.querySelector(".rx").textContent);
 out.next=await p.$eval(".rrow.is-open",e=>e.dataset.k);out.left1=await left();await shot("next");
 await p.click("#toastBtn");await p.waitForTimeout(500);out.undo=[await cls(5),await left()];
 for(let i=0;i<S_FLAGS;i++){await p.click(".rd-ed .done");await p.waitForTimeout(400);}
 out.ok5=await cls(5);out.end=await p.$eval("#rdEnd",e=>!e.hidden);out.left2=await left();await shot("end");
 await p.click("#rdEndAll");await p.waitForTimeout(300);out.all=await vis();
 await p.evaluate(()=>window.scrollTo(0,3000));await p.waitForTimeout(300);
 out.stick=await p.$eval(".screen",e=>e.getBoundingClientRect().top);await shot("list");
 const bad=[out.sw>w&&"横にはみ出す",out.first!==S_FLAGS&&"初めの絞り込み",out.small.length&&"小さいボタン",out.smallEd.length&&"小さいボタン（直す枠）",
  out.label.join()!=="このままでOK,この字に直す"&&"ボタンの字",!/is-fixed.*直した字幕のテスト/.test(out.fixed)&&"直しが入らない",!/is-flag/.test(out.undo[0])&&"取り消し",
  !/is-ok/.test(out.ok5)&&"OK",!out.end&&"終わりのお礼",out.all!==out.n&&"全部",(out.stick<0||out.stick>20)&&"動画が上に残らない"].filter(Boolean);
 console.log(w,h,JSON.stringify(out),bad.length?"PROBLEMS "+bad.join("、"):"OK");if(bad.length)process.exitCode=1;
 await p.close();
 // 美麗さんの見え方: 「はじめる」→ 合っている字を押すだけで次へ → 「できました」
 const c=await b.newContext({viewport:{width:w,height:h}}),q=await c.newPage();q.setDefaultTimeout(6000);q.on("pageerror",e=>errs.push(String(e)));
 await q.addInitScript(()=>localStorage.setItem("avs.who","美麗"));await q.goto(url);await q.waitForSelector("#rdStartBtn");await q.waitForTimeout(500);
 const sh=(x)=>q.screenshot({path:path.join(process.env.SHOT_DIR||require("os").tmpdir(),`e_${w}_${x}.png`)});
 await sh("start");await q.click("#rdStartBtn");await q.waitForTimeout(700);await sh("one");
 const e1=await q.$$eval(".rd-ed button",x=>x.filter(e=>e.getClientRects().length).map(e=>e.textContent)),ta=await q.isVisible(".rd-ed textarea");
 await q.click(".rd-ed .opts button >> nth=1");await q.waitForTimeout(700);
 const k2=await q.$eval(".rrow.is-open",e=>e.dataset.k);await q.click("text=✏️ ちがう");await q.fill(".rd-ed textarea","美麗さんの直し");await sh("type");await q.click(".rd-ed .done");await q.waitForTimeout(400);
 await q.click(".rd-ed .opts button >> nth=0");await q.waitForTimeout(400);await q.click("text=おまかせ");await q.waitForTimeout(400);await sh("end");
 const e={btns:e1,ta,k2,end:await q.isVisible("#rdEnd"),kinds:[await q.$$eval(".rrow.is-fixed",x=>x.map(e=>e.dataset.k).join()),await q.$$eval(".rrow.is-ok",x=>x.map(e=>e.dataset.k).join())],sw:await q.evaluate(()=>document.documentElement.scrollWidth)};
 await q.click("#rdEndAll");await q.waitForTimeout(200);e.all=await q.$$eval(".rrow",x=>x.filter(e=>e.getClientRects().length).length);
 const eb=[e.ta&&"打つ欄が先に出る",!e.end&&"終わり",e.kinds.join("|")!=="5,12|27"&&"残り方",e.sw>w&&"横にはみ出す",e.all!==out.n&&"一覧に戻れない"].filter(Boolean);
 console.log("  美麗さん",JSON.stringify(e),eb.length?"PROBLEMS "+eb.join("、"):"OK");if(eb.length)process.exitCode=1;
 // 場面へ飛ぶリンク（?cap=番号・?filter=flag）: 2人とも、その行が開いて前後までくり返す。要確認でない行も開ける
 for (const who of ["克洋","美麗"]) {
  const c2=await b.newContext({viewport:{width:w,height:h}}),z=await c2.newPage();z.setDefaultTimeout(6000);z.on("pageerror",e=>errs.push(String(e)));
  await z.addInitScript((v)=>localStorage.setItem("avs.who",v),who);
  const go=async(s)=>{await z.goto(url+s);await z.waitForSelector(".rrow",{state:"attached"});await z.waitForTimeout(900);
   return {open:await z.$$eval(".rrow.is-open",x=>x.filter(e=>e.getClientRects().length).map(e=>e.dataset.k).join()),n:await z.$$eval(".rrow",x=>x.filter(e=>!e.hidden).length),
    near:await z.$$eval(".near",x=>x.filter(e=>e.getClientRects().length).length),t:await z.$eval("video",v=>v.currentTime),sw:await z.evaluate(()=>document.documentElement.scrollWidth)};};
  const l={flag:await go("?cap=5")};await z.screenshot({path:path.join(process.env.SHOT_DIR||require("os").tmpdir(),`l_${w}_${who==="美麗"?"m":"k"}.png`)});
  l.plain=await go("?cap=8");l.list=await go("?filter=flag");l.none=await go("?cap=99999");
  const lb=[l.flag.open!=="5"&&"要確認の行が開かない",l.flag.near!==(who==="美麗"?0:1)&&"前後の話",l.plain.open!=="8"&&"ふつうの行が開かない",
   (l.list.n!==S_FLAGS||l.list.open)&&"要確認の一覧",l.none.open&&"無い番号",Object.values(l).some(x=>x.sw>w)&&"横にはみ出す"].filter(Boolean);
  console.log("  リンク",who,JSON.stringify(l),lb.length?"PROBLEMS "+lb.join("、"):"OK");if(lb.length)process.exitCode=1;
  await c2.close();}
 await c.close();}
console.log("errors",errs.slice(0,5));if(errs.length)process.exitCode=1;await b.close();server.close();})();
