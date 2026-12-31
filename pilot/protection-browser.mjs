// Run with playwright-core and CHROME_PATH. All page traffic intercepted locally.
import {chromium} from "playwright-core";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const guard = new Function(readFileSync(new URL("./sheets/guard.js",import.meta.url),"utf8") + "return guard;")();

const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
try {
  const page = await browser.newPage();
  await page.route("**/*", r => r.fulfill({contentType:"text/html",body:`
    <button id="docs-share-button">Share</button>
    <div role="dialog"><span data-email="a@example.org">A</span>
    <span email="B@example.org">B</span>
    <input value="private"><button id="send">Send</button><button id="remove">Remove access</button></div>
    <textarea>private</textarea>`}));
  await page.goto("https://docs.google.com/spreadsheets/d/test/edit");
  await page.context().setOffline(true);
  await page.clock.install();
  await page.evaluate(() => {
    window.events = [];
    window.chrome.runtime = {sendMessage:async ({body}) => {
      if (window.revoked) return {error:403};
      if (window.offline) return {error:"offline"};
      window.events.push(body); return {};
    }};
    window.copies = 0;
    document.addEventListener("copy", e => { window.copies++; e.preventDefault(); });
  });
  const policy = {label:"PC", seconds:60, sheets:["test"], approved:["a@example.org"], block:true};
  const start = (options={}) => page.evaluate(guard,{command:"start",policy:{...policy,...options}});
  const reports = () => page.evaluate(() => window.events);
  assert.match(await start({sheets:["different"]}),/outside/);
  assert.equal(await start(),"Started");
  const panel = page.locator("html > div");
  assert.match(await panel.innerText(), /Monitoring active/);
  assert.doesNotMatch(await panel.innerText(), /PC|Pending:/);
  await page.click("#send");
  assert.equal((await reports()).length,1);
  await page.click("#docs-share-button");
  await page.click("#send");
  assert.deepEqual((await reports()).at(-1).recipients,["a@example.org","b@example.org"]);
  assert.match(await page.locator("html > div").innerText(),/1 unlisted/);
  await page.click("#docs-share-button");
  await page.click("#remove");
  assert.equal((await reports()).at(-1).action,"remove_attempt");
  await page.locator("[data-email],[email]").evaluateAll(nodes=>nodes.forEach(el=>el.remove()));
  await page.click("#docs-share-button");
  await page.click("#send");
  assert.deepEqual((await reports()).at(-1).recipients,[]);
  await page.evaluate(()=>window.offline=true);
  await page.locator("textarea").selectText();
  await page.keyboard.press("Control+c");
  assert.equal(await page.evaluate(()=>window.copies),0);
  await page.evaluate(()=>window.offline=false);
  await page.clock.fastForward(5100);
  assert.equal((await reports()).at(-1).action,"copy");
  assert.ok(!JSON.stringify(await reports()).includes("private"));
  await page.keyboard.press("Control+x");
  assert.equal((await reports()).at(-1).action,"cut");
  assert.equal(await page.evaluate(guard,{command:"stop"}), "Stopped");
  assert.equal(await panel.count(), 0);
  await page.evaluate(()=>document.execCommand("copy"));
  assert.equal(await page.evaluate(()=>window.copies),1);
  await start({block:false});
  await page.evaluate(()=>document.execCommand("copy"));
  assert.equal(await page.evaluate(()=>window.copies),2);
  assert.equal((await reports()).at(-1).action,"copy");
  await page.clock.fastForward(61000);
  assert.equal(await page.evaluate(guard,{command:"status"}),false);
  await start({sheets:[], all:true, seconds:28800});
  await page.clock.fastForward(3600000);
  assert.equal(await page.evaluate(guard,{command:"status"}),true);
  await page.clock.fastForward(25200001);
  assert.equal(await page.evaluate(guard,{command:"status"}),false);
  await start({seconds:120});
  await page.clock.fastForward(31000);
  assert.deepEqual((await reports()).at(-1),{action:"sheets_status"});
  await page.evaluate(()=>window.revoked=true);
  await page.clock.fastForward(31000);
  assert.equal(await page.evaluate(guard,{command:"status"}),false);
  console.log("PASS revocation, scope, recipients, no content, copy/cut, retry, warning mode, stop, expiry");
} finally { await browser.close(); }
