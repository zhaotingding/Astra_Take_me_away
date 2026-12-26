// 只操作 ModelBank 公开手动检测页。无登录、浏览器用户资料、剪贴板或模型密钥。
const { chromium } = require('playwright-core');
const fs = require('node:fs/promises');
const { setTimeout: sleep } = require('node:timers/promises');

async function publish(name, text) {
  await fs.writeFile(name + '.tmp', text, 'utf8');
  await fs.rename(name + '.tmp', name);
}

async function waitForAnswer() {
  const deadline = Date.now() + Number(process.env.ASTRA_BANK_WAIT_MS || 400000);
  while (Date.now() < deadline) {
    try {
      return await fs.readFile('reply.json', 'utf8');
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    await sleep(200);
  }
  throw new Error('timeout');
}

let failure = 'browser';

async function openPage(page) {
  // 只重试公开检测页的 GET。一旦进入取题流程，不重新生成题组或重放模型请求。
  for (let attempt = 0; attempt < 2; attempt++) {
    let reason;
    try {
      const response = await page.goto('https://modelbank.ai/zh/verify?mode=manual',
                                       {waitUntil: 'domcontentloaded', timeout: attempt ? 25000 : 12000});
      if (response.ok()) return;
      const status = response.status();
      if ([502, 503, 504].includes(status)) reason = 'unavailable';
      else if (status === 429) reason = 'limited';
      else if (status === 401 || status === 403) reason = 'denied';
      else reason = 'http';
    } catch (error) {
      const code = error.message.match(/net::ERR_([A-Z0-9_]+)/)?.[1] || '';
      if (error.name === 'TimeoutError' || code.includes('TIMED_OUT')) reason = 'timeout';
      else if (code.startsWith('CERT_') || code.startsWith('SSL_')) reason = 'tls';
      else if (code.includes('PROXY') || code.includes('TUNNEL')) reason = 'proxy';
      else if (code === 'NAME_NOT_RESOLVED') reason = 'dns';
      else if (/^(CONNECTION_|NETWORK_CHANGED|EMPTY_RESPONSE|HTTP2_PROTOCOL_ERROR)/.test(code)) reason = 'connection';
      else reason = 'page';
    }
    if (attempt || !['timeout', 'connection', 'dns', 'unavailable'].includes(reason)) {
      failure = reason;
      throw new Error(reason);
    }
    await publish('retry.txt', reason);
    await sleep(800);
  }
}

// Only read the public ranking. A missing model outside the visible list has no reported probability.
function parseRanking(text) {
  const match = text.match(/最像的模型\s+([a-z0-9][a-z0-9_.+:/-]{0,99})\s+.{0,70}?\s+(\d+(?:\.\d+)?)%\s*置信度/is);
  if (!match) throw new Error('rank');
  const score = {model:match[1], percent:Number(match[2]), uncertain:text.includes('置信度不足')};
  const total = Number(text.match(/指纹库收录\s*(\d+)\s*个模型/)?.[1]) || null;
  const list = text.split('按库内匹配度排序')[1] || '';
  const rows = [];
  for (const row of list.matchAll(/(?:^|\n)\s*(\d+)\s+([a-z0-9][a-z0-9_.+:/-]{0,99})\s+[^\n]{1,70}?\s+(\d+(?:\.\d+)?)%/gi)) {
    if (Number(row[1]) !== rows.length+1 || Number(row[3]) > 100) break;
    rows.push({model:row[2], percent:Number(row[3])});
  }
  if (rows[0]?.model===score.model && rows[0].percent===score.percent) {
    score.rows = rows;
    score.total = total;
  }
  return score;
}

async function verify() {
  let browser;
  for (const channel of ['msedge', 'chrome']) {
    try {
      browser = await chromium.launch({channel, headless: true, chromiumSandbox: true, timeout: 12000});
      break;
    } catch (error) {
      if (channel === 'chrome') throw error;
    }
  }
  try {
    failure = 'context';
    const context = await browser.newContext({locale: 'zh-CN', serviceWorkers: 'block'});
    let scoring = false;
    await context.routeWebSocket('**/*', socket => socket.close());
    await context.route('**/*', route => {
      const request = route.request();
      const url = new URL(request.url());
      const staticAsset = /^\/static\/verify\/(?:bank\.[a-f0-9]+\.json|rk\.[a-f0-9]+\.bin)$/.test(url.pathname);
      // 回填后只允许获取计分资源，禁止表单提交、统计、分享和其他外发请求。
      if (url.origin !== 'https://modelbank.ai' || request.method() !== 'GET' ||
          (scoring && (!staticAsset || url.search))) return route.abort();
      return route.continue();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const button = name => page.getByRole('button', {name, exact: true});
    await openPage(page);
    failure = 'task';
    const precise = page.getByRole('radio', {name:/精准.*3/});
    if (!await precise.isChecked()) await precise.click();
    await page.getByText('交给 Agent',{exact:true}).first().click();
    const [download] = await Promise.all([page.waitForEvent('download'),button('下载离线任务').click()]);
    const path = await download.path();
    if ((await fs.stat(path)).size > 24000) throw new Error('task');
    const task = await fs.readFile(path, 'utf8');
    await button('导入回复').click();
    const input = page.getByRole('textbox', {name:'任务或回复 JSON'});
    await input.waitFor();
    await button('检查并填入').waitFor();
    await publish('questions.txt', task);
    const answer = await waitForAnswer();
    failure = 'import';
    scoring = true;
    await input.fill(answer);
    await button('检查并填入').click();
    await page.getByText(/有效回复\s*3\s*\/\s*3/).first().waitFor();
    failure = 'rank';
    await button('查看检测结果').click();
    const panel = page.getByRole('tabpanel', {name:'手动检测'});
    await panel.getByText('最像的模型', {exact:true}).first().waitFor({timeout:55000});
    return parseRanking(await panel.innerText());
  } finally {
    await browser.close();
  }
}

module.exports = {openPage, parseRanking};
if (require.main === module) {
  verify().then(result => publish('result.json', JSON.stringify(result))).catch(async () => {
    await publish('result.json', JSON.stringify({error:failure}));
    process.exitCode = 1;
  });
}
