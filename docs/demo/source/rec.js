const { chromium } = require('playwright');
const D = require('./durations.json');
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 800 }, recordVideo: { dir: 'raw', size: { width: 1280, height: 800 } } });
  const page = await ctx.newPage();
  const t0 = Date.now(); const marks = {};
  const sleep = ms => page.waitForTimeout(ms);
  const scene = async (name, fn, min = 0) => {
    const s = Date.now(); marks[name] = (s - t0) / 1000;
    await fn();
    const left = Math.max(D[name] * 1000, min) + 700 - (Date.now() - s);
    if (left > 0) await sleep(left);
  };
  const setFault = (t, v) => page.selectOption(`#sel-${t}`, v);
  await page.goto('http://localhost:8800/'); await page.waitForSelector('#sel-atlas'); await sleep(800);
  marks.start = (Date.now() - t0) / 1000;
  await scene('intro', async () => { await sleep(1500); await page.click('#one'); });
  await scene('send25', async () => { await sleep(2500); await page.click('#many'); });
  await scene('lost', async () => { await sleep(1500); await setFault('atlas', 'lost'); await sleep(2000); await page.click('#many'); await sleep(9000); await setFault('atlas', 'healthy'); });
  await scene('timeline', async () => {
    const row = page.locator('#list tr', { has: page.locator('.sends', { hasText: /^([2-9]|\d\d)$/ }) }).first();
    await row.click();
  });
  await scene('down', async () => { await page.evaluate(() => window.scrollTo(0, 0)); await setFault('atlas', 'down'); await sleep(800); await page.click('#many'); });
  await scene('shop', async () => { await setFault('shop', 'down'); await sleep(500); await page.click('#one'); await sleep(4500); await setFault('shop', 'healthy'); }, 8500);
  await scene('review', async () => { await setFault('atlas', 'hang'); await setFault('birch', 'hang'); await sleep(500); await page.click('#one');
    for (let i = 0; i < 40; i++) { const st = await (await page.request.get('http://localhost:8800/demo/state')).json(); if (st.counts.requires_review) break; await sleep(500); }
    await sleep(1200); }, 9000);
  await scene('admin', async () => {
    await page.goto('http://localhost:8800/admin'); await sleep(700);
    await page.locator('#token').pressSequentially('video-admin-token-0123456789abcdef', { delay: 15 });
    await page.click('#tokenForm button'); await sleep(1500);
    await page.locator('input[aria-label="Note"]').first().pressSequentially('birch dashboard shows the charge captured', { delay: 35 });
    await page.locator('input[aria-label="Provider charge id"]').first().pressSequentially('ch_birch_9f2c', { delay: 40 });
    await sleep(1500); await page.locator('button', { hasText: 'Mark as succeeded' }).first().click();
  });
  await scene('outro', async () => { await page.goto('file:///tmp/video/outro.html'); });
  marks.end = (Date.now() - t0) / 1000;
  await ctx.close(); await b.close();
  require('fs').writeFileSync('marks.json', JSON.stringify(marks));
  console.log(marks);
})();
