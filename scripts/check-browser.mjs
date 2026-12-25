// Optional headless Chromium smoke test. Node 20.12 requires --experimental-websocket.
import {spawn} from 'node:child_process';
import {mkdir, mkdtemp, writeFile} from 'node:fs/promises';
import {setTimeout as sleep} from 'node:timers/promises';
import {resolve} from 'node:path';
import assert from 'node:assert/strict';

const base = new URL(process.argv[2] || 'http://127.0.0.1:8000/');
assert(['127.0.0.1','localhost'].includes(base.hostname) ||
  base.origin==='https://tomato-live-backend-lilac.vercel.app', 'Use the demo or a local checkout.');
await mkdir('reports',{recursive:true});
const userDir = await mkdtemp(resolve('reports','chrome-'));
const browser = spawn(process.env.CHROME || (process.platform === 'win32'
  ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' : 'chromium'),
  ['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking',
   '--user-data-dir='+userDir,'--remote-debugging-port=0','about:blank'], {windowsHide:true});
const until = async (condition, timeout=10000) => {
  const end = Date.now()+timeout;
  do {
    const value = await condition();
    if (value) return value;
    await sleep(150);
  } while (Date.now()<end);
  throw Error('Timeout: '+String(condition));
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
      const timer=setTimeout(()=>fail(Error('No response: '+method)),8000);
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
  await send('Runtime.enable');
  await resize(1360,920);
  await send('Page.navigate',{url:base.href});
  await until(()=>evaluate("!!document.querySelector('#start')"));
  await capture('desktop');
  await evaluate("document.querySelector('#start').click()");
  await until(()=>evaluate("document.querySelector('#connection').textContent.includes('SSE')"));
  await until(()=>evaluate("document.querySelector('#rider').textContent==='En route'"),25000);
  await evaluate("document.querySelector('.choices button').click()");
  await until(()=>evaluate("document.querySelector('#trace').textContent.includes('get_order_snapshot')"));
  await capture('tracking');
  await resize(390,844);
  await sleep(400);
  assert(await evaluate('document.documentElement.scrollWidth<=window.innerWidth'),'Mobile overflow');
  await capture('mobile');
  await until(()=>evaluate("document.querySelector('#connection').textContent==='Delivered'"),25000);
  const events = await evaluate("Number(document.querySelector('#count').textContent)");
  assert(events>=10);
  assert.deepEqual(errors,[]);
  console.log('PASS: delivery, SSE, support tool, mobile width. Event count',events);
} finally {
  if (ws?.readyState===1) {
    ws.send(JSON.stringify({id:9999,method:'Browser.close'}));
    ws.close();
  }
  await sleep(450);
  if(browser.exitCode===null) browser.kill();
}
