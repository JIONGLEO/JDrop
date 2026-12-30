/* V5.3 / M-12 手机端行为回归：纯逻辑抽取自 src/mobile_v3.html。
 * 运行：node tests/regression_v530_mobile.js
 */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'src', 'mobile_v3.html'), 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) { console.error('FAIL: no script block'); process.exit(1); }
const sandbox = {
  globalThis: {},
  console,
  setTimeout, clearTimeout,
  localStorage: { getItem: () => '', setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => '', setItem: () => {}, removeItem: () => {} },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(m[1], sandbox);
const M = sandbox.__JDROP_MOBILE__ || sandbox.globalThis.__JDROP_MOBILE__;
if (!M) { console.error('FAIL: __JDROP_MOBILE__ not exported'); process.exit(1); }

let pass = 0, fail = 0;
function ck(name, cond) {
  if (cond) { pass++; console.log('PASS ' + name); }
  else { fail++; console.log('FAIL ' + name); }
}

/* M-01 四 Tab 信息架构 */
ck('M01 四个功能页齐备',
   ['pg-transfer','pg-send','pg-recv','pg-me'].every(id => html.includes('id="' + id + '"')));
ck('M01 底部 Tab 导航', html.includes('class="tabbar"') &&
   ['transfer','send','recv','me'].every(t => html.includes('data-tab="' + t + '"')));
ck('M01 任务详情抽屉', html.includes('id="drawer"') && html.includes("btn('详情','','detail'"));
ck('M02 品牌主色 #007AFF / 暗色 #0A84FF', html.includes('--pri:#007AFF') && html.includes('--pri:#0A84FF'));
ck('M02 安全区与 44px 热区', html.includes('safe-area-inset-bottom') &&
   html.includes('min-height:44px') && html.includes('viewport-fit=cover'));
ck('M05 无障碍标签', html.includes('aria-label') && html.includes('aria-live') && html.includes('aria-modal'));
ck('M05 无 emoji 装饰', !/[\u{1F300}-\u{1FAFF}]/u.test(html));

/* M-06 单任务状态机 + AbortController */
ck('M06 状态机含全部 8 态',
   ['queued','pending','receiving','paused','error','cancelled','done','routed']
     .every(k => Object.values(M.ST).includes(k)));
ck('M06 终态禁止迁移', M.canTransition(M.ST.DONE, M.ST.RECEIVING) === false &&
   M.canTransition(M.ST.CANCELLED, M.ST.RECEIVING) === false);
ck('M06 AbortController 接入', html.includes('new AbortController()') &&
   html.includes('signal:ac.signal') && html.includes('/api/m/upload/cancel'));
ck('M06 代次锁禁止双循环', html.includes('run.gen !== gen') && html.includes('if(run.ac) return'));

/* M-07 有限重试，删除无限递归 retry() */
ck('M07 最多 5 次退避重试', M.MAX_RETRY === 5 && M.retryDelay(0) === 1 &&
   M.retryDelay(4) === 16 && M.retryDelay(5) === -1);
ck('M07 删除无限递归 retry()', !html.includes('retry();return;') && !html.includes('const retry=async'));
ck('M07 单片超时自适应', M.adaptiveChunkTimeout(0) === 45000 &&
   M.adaptiveChunkTimeout(50 * 1024 * 1024) === 20000 &&
   M.adaptiveChunkTimeout(100 * 1024) > 60000 &&
   M.adaptiveChunkTimeout(1) === 90000);

/* M-08/M-09 去重与指纹续传 */
const f1 = {name:'a.zip', size:100, lastModified:1};
const f2 = {name:'a.zip', size:100, lastModified:1};
const f3 = {name:'a.zip', size:200, lastModified:1};
ck('M08 同指纹文件去重', M.dedupeFiles([{file:f1, fp:'abc'}], [f2]).length === 0);
ck('M09 不同内容不去重', M.dedupeFiles([{file:f1, fp:'abc'}], [f3]).length === 1);
ck('M09 指纹含前 64KiB 摘要', M.fingerprintOf(f1,'aabb') !== M.fingerprintOf(f1,'ccdd') &&
   html.includes('readAsArrayBuffer(file.slice(0, 65536))'));
ck('M09 刷新恢复任务列表', html.includes('loadSaved()') && html.includes('sessionStorage'));

/* M-10 下载可控 */
ck('M10 下载 AbortController + 取消', html.includes('function cancelDownload') &&
   html.includes("d.state = 'cancelled'") && html.includes('/api/m/dlticket'));

/* C-02 取消端点 */
ck('C02 手机上传取消端点', html.includes('/api/m/upload/cancel'));

/* T-07 轮询渐进降频 2s → 10s → 30s */
ck('T07 轮询降频阶梯', Array.isArray(M.POLL_BACKOFF) &&
   M.POLL_BACKOFF.join(',') === '2000,10000,30000' &&
   html.includes('POLL_BACKOFF[POLL_STEP]'));

/* 可读错误 */
ck('可读错误不裸露状态码', M.readableError(new Error('HTTP 500'), 500).includes('电脑端处理失败') &&
   M.readableError({name:'AbortError'}) === '已停止');

console.log('\nMOBILE_V530 ' + pass + ' PASS / ' + fail + ' FAIL');
process.exit(fail ? 1 : 0);
