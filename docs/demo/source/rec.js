// Drives the real app in a real browser window and writes when each scene starts: node rec.js <folder with durations.json>
// Run it on a 1920x1200 X display that ffmpeg is recording; see ../README.md.
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path'), os = require('os');
const dir = path.resolve(process.argv[2]), D = JSON.parse(fs.readFileSync(path.join(dir, 'durations.json')));
const APP = 'http://localhost:8800', TOKEN = process.env.ADMIN_TOKEN;
(async () => {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'concord-demo-'));
  fs.mkdirSync(path.join(profile, 'Default'));
  fs.writeFileSync(path.join(profile, 'Default', 'Preferences'), JSON.stringify({ credentials_enable_service: false }));  // no "Save password?" bubble
  const ctx = await chromium.launchPersistentContext(profile, { headless: false, viewport: null, colorScheme: 'light', ignoreDefaultArgs: ['--enable-automation'],
    args: ['--kiosk', '--window-position=0,0', '--window-size=1280,800', '--force-device-scale-factor=1.5'] });
  // Playwright's mouse is invisible, so draw a pointer where it is.
  await ctx.addInitScript(() => addEventListener('DOMContentLoaded', () => {
    if (location.protocol === 'file:') return;
    const at = JSON.parse(sessionStorage.getItem('pointer') || '[640,420]');
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    s.setAttribute('viewBox', '0 0 16 24'); s.style.cssText = 'position:fixed;left:0;top:0;width:16px;height:24px;z-index:99;pointer-events:none';
    p.setAttribute('d', 'M1 1v17l4-4 3 7 3-1.3-3-7h6z'); p.setAttribute('fill', '#000'); p.setAttribute('stroke', '#fff'); s.append(p); document.body.append(s);
    const put = (x, y) => { s.style.transform = `translate(${x}px,${y}px)`; };
    put(...at); addEventListener('mousemove', e => { put(e.clientX, e.clientY); sessionStorage.setItem('pointer', JSON.stringify([e.clientX, e.clientY])); }, true);
  }));
  const page = ctx.pages()[0], t0 = Date.now(), marks = {}, now = () => (Date.now() - t0) / 1000;
  const sleep = ms => page.waitForTimeout(ms);
  let mouse = [640, 420];
  const point = async loc => {
    await loc.waitFor();
    if (await loc.evaluate(e => { const r = e.getBoundingClientRect(); if (r.top >= 0 && r.bottom <= innerHeight) return false; e.scrollIntoView({ block: 'center', behavior: 'smooth' }); return true; })) await sleep(700);
    const b = await loc.boundingBox(), to = [b.x + Math.min(b.width / 2, 110), b.y + b.height / 2], from = mouse, n = 24;
    for (let i = 1; i <= n; i++) { const k = i / n, e = k * k * (3 - 2 * k); await page.mouse.move(from[0] + (to[0] - from[0]) * e, from[1] + (to[1] - from[1]) * e); await sleep(16); }
    mouse = to; await sleep(150);
  };
  const click = async sel => { const l = typeof sel === 'string' ? page.locator(sel) : sel; await point(l); await l.click(); };
  const setFault = async (t, v) => { await point(page.locator(`#sel-${t}`)); await page.selectOption(`#sel-${t}`, v); };
  const type = async (label, text, delay) => { const l = page.getByLabel(label).first(); await point(l); await l.click(); await l.pressSequentially(text, { delay }); };
  const state = async () => (await page.request.get(APP + '/demo/state')).json();
  const scene = async (name, fn) => {
    const s = Date.now(); marks[name] = now(); await fn();
    const left = D[name] * 1000 + 700 - (Date.now() - s); if (left > 0) await sleep(left);
  };
  await page.goto(APP); await page.waitForSelector('#sel-atlas'); await sleep(1500);
  marks.start = now(); marks.epoch = t0 / 1000;
  await scene('intro', async () => { await sleep(4000); await click('#one'); });
  await scene('send25', async () => { await sleep(300); await click('#many'); });
  await scene('lost', async () => {
    await sleep(3000); await setFault('atlas', 'lost'); await sleep(900); await click('#many'); await sleep(1200); await click('[data-tab=processing]');
    await sleep(4500); await setFault('atlas', 'healthy'); await sleep(4000); await click('[data-tab=""]');
  });
  await scene('timeline', async () => {
    await click(page.locator('#list tr', { has: page.locator('.sends', { hasText: /^([3-9]|\d\d)$/ }) }).filter({ hasText: 'Succeeded' }).first());
  });
  await scene('down', async () => { await click('#close'); await setFault('atlas', 'down'); await sleep(400); await click('#many'); });
  await scene('shop', async () => { await setFault('shop', 'down'); await sleep(200); await click('#one'); await sleep(2800); await setFault('shop', 'healthy'); });
  await scene('review', async () => {
    await setFault('atlas', 'hang'); await setFault('birch', 'hang'); await click('#one');
    for (let i = 0; i < 60 && !(await state()).counts.requires_review; i++) await sleep(400);
    await click('[data-tab=requires_review]'); await sleep(1500);
  });
  await scene('admin', async () => {
    await click(page.getByRole('link', { name: 'Review' })); await sleep(500);
    await type('Admin token', TOKEN, 12); await click('#tokenForm button'); await sleep(900);
    await type('Note', 'Birch dashboard shows the charge captured', 35); await type('Provider charge id', 'ch_birch_9f2c', 40);
    await sleep(400); await click(page.getByRole('button', { name: 'Mark as succeeded' }).first());
  });
  const end = await state();
  await scene('outro', async () => { await page.goto('file://' + path.join(__dirname, 'outro.html')); });
  marks.end = now();
  fs.writeFileSync(path.join(dir, 'marks.json'), JSON.stringify(marks));
  console.log(marks, 'charged twice', end.audit.charged_twice, 'ledger', end.audit.ledger_sum, end.counts, end.webhooks);
  await ctx.close();
})();
