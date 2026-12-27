// Node 20.12: node --experimental-websocket scripts/check-browser.mjs [url] [--auto]
// Default exercises every guided step. --auto starts a fresh hands-free order
// and checks pausing/resuming the route without any manual Next clicks.
import {spawn} from 'node:child_process';
import {mkdir, mkdtemp, writeFile} from 'node:fs/promises';
import {setTimeout as sleep} from 'node:timers/promises';
import {resolve} from 'node:path';
import assert from 'node:assert/strict';

const args = process.argv.slice(2);
const auto = args.includes('--auto');
const base = new URL(args.find(arg=>arg!=='--auto') || 'http://127.0.0.1:8000/');
assert(['127.0.0.1','localhost'].includes(base.hostname) ||
  base.origin==='https://tomato-live-backend-lilac.vercel.app', 'Use the demo or a local checkout.');
await mkdir('reports',{recursive:true});
const userDir = await mkdtemp(resolve('reports','chrome-'));
const browser = spawn(process.env.CHROME || (process.platform === 'win32'
  ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' : 'chromium'),
  ['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking',
   '--user-data-dir='+userDir,'--remote-debugging-port=0','about:blank'], {windowsHide:true});
const until = async (condition, timeout=20000, description=String(condition)) => {
  const end = Date.now()+timeout;
  do {
    const value = await condition();
    if (value) return value;
    await sleep(150);
  } while (Date.now()<end);
  throw Error('Timeout: '+description);
};
let ws;
try {
  let port, failure;
  browser.on('error', err => {failure=err});
  browser.stderr.on('data', chunk => {
    const match = String(chunk).match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)/);
    if (match) port=match[1];
  });
  await until(()=>{if(failure) throw failure; return port});
  const tabs = await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
  ws = new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
  await until(()=>ws.readyState===1);
  let serial = 0;
  const pending = new Map();
  const errors = [];
  ws.onmessage = ({data}) => {
    const msg = JSON.parse(data);
    if (msg.method==='Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails.text);
    pending.get(msg.id)?.(msg);
    pending.delete(msg.id);
  };
  function send(method,params={}) {
    const id = ++serial;
    return new Promise((ok,fail) => {
      const timer=setTimeout(()=>fail(Error('No response: '+method)),20000);
      pending.set(id, msg=>{clearTimeout(timer);msg.error ? fail(Error(msg.error.message)) : ok(msg.result)});
      ws.send(JSON.stringify({method,id,params}));
    });
  }
  const evaluate = async expression => {
    const r=await send('Runtime.evaluate',{expression,returnByValue:true});
    if (r.exceptionDetails) throw Error(r.exceptionDetails.text);
    return r.result.value;
  };
  const resize = (width,height) => send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:width<600});
  const capture = async name => {
    const image = await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true});
    await writeFile('reports/'+name+'.png',Buffer.from(image.data,'base64'));
  };
  const waitFor = (expression, timeout=60000) =>
    until(()=>evaluate(expression),timeout,expression);
  const stage = (name, timeout) =>
    waitFor(`document.body?.dataset.stage===${JSON.stringify(name)}`,timeout);
  const click = async selector => {
    // Use a real pointer interaction so an overlay blocking a button fails the test.
    const point = await waitFor(`(() => {
      const el=document.querySelector(${JSON.stringify(selector)});
      if (!el || el.disabled || el.getAttribute('aria-disabled')==='true') return null;
      el.scrollIntoView({block:'nearest',behavior:'instant'});
      const rect=el.getBoundingClientRect();
      const x=rect.left+rect.width/2, y=rect.top+rect.height/2;
      return rect.width && rect.height && el.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
    })()`);
    for (const type of ['mousePressed','mouseReleased'])
      await send('Input.dispatchMouseEvent',{type,...point,button:'left',clickCount:1});
  };
  const layout = async name => {
    await sleep(280);
    const size = await evaluate('({page:document.documentElement.scrollWidth,viewport:innerWidth})');
    assert(size.page<=size.viewport,`${name}: horizontal overflow ${size.page} > ${size.viewport}`);
    await capture(name);
  };
  const count = () => evaluate("parseInt(document.querySelector('#count').textContent.trim(),10)");
  const driver = "getComputedStyle(document.querySelector('#driver')).transform";
  await send('Runtime.enable');
  await resize(1360,920);
  await send('Page.navigate',{url:base.href});
  await waitFor(`document.readyState==='complete' &&
    !!document.querySelector('body[data-stage="order"] #start') &&
    !!document.querySelector('#auto') && !!document.querySelector('#match-result')`);
  const prefix = auto ? 'auto-' : '';
  await layout(prefix+'desktop');
  assert(await evaluate("Array.from(document.images).every(img=>img.complete && img.naturalWidth>0)"),'Missing illustration or photo');
  assert(await evaluate("getComputedStyle(document.querySelector('.scene')).backgroundImage.includes('city.svg')"), 'Map CSS unavailable');
  if (auto) {
    await click('#auto');
    await stage('trip',180000);
    await click('#auto');
    // Let an already submitted ping and the map animation finish before measuring.
    await sleep(2200);
    const stopped = await evaluate(driver);
    await sleep(2600);
    assert.equal(await evaluate('document.body.dataset.stage'),'trip','Trip advanced while paused');
    assert.equal(await evaluate(driver),stopped,'Rider kept moving while paused');
    await layout('auto-paused');
    await click('#auto');
  } else {
    await click('#guide');
    await waitFor("document.querySelector('#how').open");
    await layout('guide');
    await click('#how .primary');
    await click('#expand');
    await waitFor("document.querySelector('#expand').getAttribute('aria-pressed')==='true'");
    await click('#expand');
    await resize(390,844);
    await layout('mobile-order');
    await resize(1360,920);
    await click('#start');
    await stage('kitchen');
    await sleep(2100);
    assert.equal(await evaluate('document.body.dataset.stage'),'kitchen','Guided step advanced itself');
    await layout('kitchen');
    await click('#start');
    await stage('match',90000);
    const result = await waitFor(`(() => {
      const text = document.querySelector('#match-result').textContent;
      return text.includes('Ravi') && text.includes('Maya') && text;
    })()`);
    const distances = [...result.matchAll(/(\d[\d,]*)\s*m/gi)]
      .map(match=>Number(match[1].replaceAll(',','')));
    assert(result.indexOf('Ravi') < result.indexOf('Maya') && distances.length>=2 &&
      distances[0]<distances[1], 'Expected nearer Ravi before Maya, with two distances in metres');
    await layout('match');
    await resize(390,844);
    await layout('mobile-match');
    await resize(1360,920);
    await click('#start');
    await stage('pickup');
    await layout('pickup');
    await click('#start');
    await stage('trip');
  }
  await waitFor(`document.querySelector('#connection')?.dataset.state==='live'`);
  const firstCount = await count();
  const origin = await evaluate(driver);
  await waitFor(`${driver}!==${JSON.stringify(origin)} && document.body.dataset.stage==='trip'`,30000);
  await layout(prefix+'tracking');
  if (!auto) {
    await click('#help-order');
    await waitFor("document.querySelector('#support')?.open");
    await click('#support .choices button');
    await waitFor(`document.querySelector('#answer').textContent.trim().length>0 &&
      document.querySelector('#trace').textContent.includes('get_order_snapshot')`);
    await layout('support');
    await click('#close-support');
    await waitFor("!document.querySelector('#support').open");
    await resize(390,844);
    await layout('mobile');
    assert.equal(await evaluate('innerWidth'),390,'Missing mobile viewport');
    await resize(1360,920);
  }
  await stage('delivered',150000);
  assert(await evaluate("document.querySelectorAll('#progress li.done').length===5"),'Progress did not finish');
  await layout(prefix+'delivered');
  await click('#activity');
  await waitFor("document.querySelector('#log').open && document.querySelector('#events').textContent.includes('Your pizza arrived')");
  await layout(prefix+'log');
  await click('#log [data-close]');
  const events = await count();
  assert(events>=10 && events>firstCount,`SSE events failed to advance: ${firstCount} → ${events}`);
  await click('#start');
  await stage('order');
  await layout(prefix+'reset');
  assert.deepEqual(errors,[]);
  console.log('PASS', auto?'auto, pause and resume':'guided, nearest rider, support tool, mobile width',
    'delivery, movement, reset. SSE event count',events);
} finally {
  if (ws?.readyState===1) {
    ws.send(JSON.stringify({id:9999,method:'Browser.close'}));
    ws.close();
  }
  await sleep(450);
  if(browser.exitCode===null) browser.kill();
}
