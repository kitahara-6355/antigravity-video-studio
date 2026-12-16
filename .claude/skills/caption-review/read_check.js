#!/usr/bin/env node
// 読んで直す画面（既定の画面・2026-12-09）を確かめる: 字幕が全部並ぶ・横にはみ出さない・動画が上に残る・
// 行をタップして直すと緑になる・「このまま」で OK になる・「直した所」で絞れる・ページの JS エラーが無い。
// 前の画面（印・要確認の片付け・カット候補）は layout_check.js（?ui=old）で確かめる。
"use strict";
const fs=require("fs"),http=require("http"),path=require("path");
const {chromium}=require(path.join(require("child_process").execFileSync("npm",["root","-g"],{encoding:"utf8"}).trim(),"playwright"));
const [SHEET,VIDEO]=process.argv.slice(2);
if(!SHEET||!VIDEO){console.error("使い方: node read_check.js <review_captions.json（i=5 に要確認があること）> <動画 .webm>");process.exit(2);}
const SRC=path.join(__dirname,"layout_check.js");
const lc=fs.readFileSync(SRC,"utf8");
const STUB=lc.match(/const STUB = `([\s\S]*?)`;/)[1];
const SKEL=eval(lc.match(/const SKELETON = ([\s\S]*?);\n/)[1]);
const html=SKEL+STUB+fs.readFileSync(path.join(__dirname,"caption_review.html"),"utf8");
const server=http.createServer((q,r)=>{const b=q.url==="/"?html:q.url==="/f/video"?fs.readFileSync(VIDEO):q.url==="/f/sheet"?fs.readFileSync(SHEET):null;
 if(!b){r.writeHead(404);r.end();return;} r.writeHead(200,{"Content-Type":q.url==="/"?"text/html; charset=utf-8":"application/octet-stream"});r.end(b);});
(async()=>{await new Promise(r=>server.listen(0,"127.0.0.1",r));const url="http://127.0.0.1:"+server.address().port+"/";
const b=await chromium.launch();const errs=[];
for (const [w,h] of [[390,844],[360,740],[1280,800]]) {
 const p=await b.newPage({viewport:{width:w,height:h}});p.on("pageerror",e=>errs.push(String(e)));p.on("console",m=>{if(m.type()==="error")errs.push(m.text())});
 await p.goto(url);await p.waitForSelector(".rrow",{timeout:20000});await p.waitForTimeout(1500);
 const n=await p.$$eval(".rrow",x=>x.length);
 const sw=await p.evaluate(()=>document.documentElement.scrollWidth);
 await p.screenshot({path:path.join(process.env.SHOT_DIR||require("os").tmpdir(),`r_${w}_top.png`)});
 await p.click(".rrow[data-k='5']");await p.waitForTimeout(800);
 await p.fill(".rd-ed textarea","直した字幕のテスト");await p.waitForTimeout(300);
 await p.screenshot({path:path.join(process.env.SHOT_DIR||require("os").tmpdir(),`r_${w}_edit.png`)});
 const vidTop=await p.$eval(".screen",e=>e.getBoundingClientRect().top);
 await p.click(".rd-ed .btns .done");await p.waitForTimeout(800);
 const fixed=await p.$eval(".rrow[data-k='5']",e=>e.className+" | "+e.querySelector(".rx").textContent);
 await p.click(".rrow[data-k='7']");await p.waitForTimeout(300);await p.click(".rd-ed .btns button");await p.waitForTimeout(500);
 const ok7=await p.$eval(".rrow[data-k='7']",e=>e.className);
 await p.click("#rdBar button[data-f='done']");await p.waitForTimeout(300);
 const vis=await p.$$eval(".rrow",x=>x.filter(e=>!e.hidden).length);
 await p.evaluate(()=>window.scrollTo(0,3000));await p.waitForTimeout(300);
 const stick=await p.$eval(".screen",e=>e.getBoundingClientRect().top);
 console.log(w,h,{n,sw,vidTop,fixed,ok7,vis,stick});
 await p.close();}
console.log("errors",errs.slice(0,5));if(errs.length)process.exitCode=1;await b.close();server.close();})();
