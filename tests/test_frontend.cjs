// No frontend build dependency: exercise real handlers with a minimal DOM.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');
// 公式渲染交给本地自托管的 KaTeX, 与浏览器里加载的是同一份文件
const katex = require('../src/pdfread/static/vendor/katex/katex.min.js');
// 前端按功能拆成多个经典脚本, 共享全局作用域, 加载顺序即依赖顺序。
// boot.js(启动序列)不在此列: 它只负责在浏览器里把各模块串起来,
// 单测不需要真的跑启动流程。
const JS_FILES = ['state', 'tabs', 'pages', 'tasks', 'study', 'library', 'highlight', 'links', 'mathtex', 'panels', 'ui', 'prefs', 'update-session', 'update', 'notebook', 'research'];
const script = JS_FILES
  .map((f) => fs.readFileSync(`src/pdfread/static/js/${f}.js`, 'utf8'))
  .join('\n');

function setup() {
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      value: '', innerHTML: '', textContent: '', disabled: false,
      style: { setProperty() {}, removeProperty() {} },
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      addEventListener() {}, querySelectorAll() { return []; }, appendChild() {},
      querySelector() { return null; }, remove() {},
    });
    return elements.get(id);
  };
  const context = vm.createContext({
    document: { querySelector: element, querySelectorAll: () => [], addEventListener() {},
      getElementById: id => element('#' + id), createElement: () => element('new'),
      documentElement: { style: { setProperty() {}, removeProperty() {} } },
      body: { classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        style: { setProperty() {}, removeProperty() {} } } },
    // 记录注册到 window 的监听器, 便于在测试里直接派发事件
    window: { addEventListener(t, f) { (this._on ||= {})[t] = f; } },
    sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    localStorage: { getItem() { return null; }, setItem() {} },
    setTimeout() {}, clearTimeout() {}, requestAnimationFrame() {},
    setInterval() {}, clearInterval() {}, performance: { now: () => 0 },
    fetch: async () => ({ ok: false, json: async () => ({ detail: 'Invalid PDF' }) }),
    EventSource: function(url) { this.url = url; this.addEventListener = () => {}; },
    FormData: class { append() {} },
    katex,
  });
  vm.runInContext(script, context);
  return { context, element, run: code => vm.runInContext(code, context) };
}

test('invalid range retains existing translations', () => {
  const { element, run } = setup();
  run('INFO = {loaded:true,ready:true,pages:3,doc:"document-a"}');
  element('#pStart').value = '3';
  element('#pEnd').value = '1';
  element('#right').innerHTML = 'existing translation';
  run('run()');
  assert.equal(element('#right').innerHTML, 'existing translation');
  assert.match(element('#runStatus').textContent, /有效页码/);
});

test('opening invalid file restores previous content', async () => {
  const { element, run } = setup();
  element('#right').innerHTML = 'existing translation';
  await run('openFile("/example/bad.pdf")');
  assert.equal(element('#right').innerHTML, 'existing translation');
  assert.equal(element('#btnRun').disabled, false);
  assert.match(element('#runStatus').textContent, /打开失败/);
});

test('translation request identifies the tab document', () => {
  const { element, run } = setup();
  run('INFO = {loaded:true,ready:true,pages:3,doc:"document-a"}');
  element('#pStart').value = '1';
  element('#pEnd').value = '1';
  run('tabs=[{id:INFO.doc,info:INFO}];activeTab=INFO.doc;initReading(curTab());');
  element('#right').children = [];
  element('#right').getBoundingClientRect = element('#R1').getBoundingClientRect = () => ({top:0});
  run('run("range")');
  assert.match(run('curTab().job.stream.url'), /doc=document-a/);
});

test('markdown table renders even with blank lines between rows', () => {
  const { run } = setup();
  const md = '| 项 | 约束的方向 |\n\n|---|---|\n\n| a | **b** |\n\n之后的正文';
  const html = run(`mdRender(${JSON.stringify(md)})`);
  assert.match(html, /<table>/);
  assert.equal((html.match(/<tr>/g) || []).length, 2);
  assert.match(html, /<b>b<\/b>/);
  assert.match(html, /<p>之后的正文<\/p>/);   // 表后正文不被吞进表格
});

test('markdown renderer keeps code blocks verbatim and escapes html', () => {
  const { run } = setup();
  const html = run(`mdRender(${JSON.stringify('前言\n```\n| 纸 |\n<script>x</script>\n```')})`);
  assert.match(html, /<pre class="md-pre">/);
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /&lt;script&gt;/);
});

test('qa sessions keep their histories separate', () => {
  const { context, run } = setup();
  context.confirm = () => true;
  run('tabs = [{id:"d1"}]; activeTab = "d1"; qaLoadTab(tabs[0]);');
  run('qaHist.push({role:"user",content:"第一个问题"})');
  run('qaNewSession(); qaHist.push({role:"user",content:"第二个问题"})');
  assert.equal(run('qaSessions.length'), 2);
  assert.equal(run('qaHist.length'), 1);
  run(`qaSwitchSession(${run('qaSessions[0].id')})`);
  assert.equal(run('qaHist[0].content'), '第一个问题');
  assert.equal(run('tabs[0].qaSessions.length'), 2);   // 会话组随标签快照保存
  // 关闭当前对话(标签上的 ×)后切到相邻一个
  run(`qaDelSession(${run('qaSessions[0].id')})`);
  assert.equal(run('qaSessions.length'), 1);
  assert.equal(run('qaHist[0].content'), '第二个问题');
});

test('qa tab bar renders one tab per session with close buttons', () => {
  const { context, element, run } = setup();
  context.confirm = () => true;
  run('tabs = [{id:"d1"}]; activeTab = "d1"; qaLoadTab(tabs[0]);');
  run('qaHist.push({role:"user",content:"向量检索是怎么做的"})');
  run('qaNewSession()');
  run('renderQaSessions()');
  const html = element('#qaTabs').innerHTML;
  assert.equal((html.match(/class="qtab/g) || []).length, 2);
  assert.match(html, /向量检索/);          // 标题取首条提问
  assert.match(html, /新对话/);            // 没提问过的显示占位名
  assert.match(html, /data-del=/);         // 每个标签自带关闭入口
  assert.match(html, /qtab on/);           // 当前会话高亮
  // 关闭非当前对话不该影响当前选中的会话
  const second = run('qaSid');
  run(`qaDelSession(${run('qaSessions[0].id')})`);
  assert.equal(run('qaSid'), second);
  assert.equal(run('qaSessions.length'), 1);
});

test('qa tab titles are escaped', () => {
  const { element, run } = setup();
  run('tabs = [{id:"d1"}]; activeTab = "d1"; qaLoadTab(tabs[0]);');
  run('qaHist.push({role:"user",content:"<img src=x onerror=alert(1)>"})');
  run('renderQaSessions()');
  const html = element('#qaTabs').innerHTML;
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&lt;img/);
});

// KaTeX 的 MathML 里有一份 <annotation> 保留原始 LaTeX(用于朗读与复制),
// 断言"没有残留裸 TeX"时要先把它剥掉, 只看真正渲染出来的部分
const visibleOf = (html) => html.replace(/<annotation[^>]*>[\s\S]*?<\/annotation>/g, '');

test('math renders inline and as display blocks', () => {
  const { run } = setup();
  const md = '顶点 $v$ 的能量\n\n$$\n\n\\min_{v\\in\\text{voxel}} e(v)=\\sum_i d^2_{\\Pi,i}+\\lambda_{\\text{reg}}\\,d^2_{\\bar q}\n\n$$\n\n收尾';
  const html = run(`mdRender(${JSON.stringify(md)})`);
  assert.match(html, /<div class="md-math">/);      // $$ 单独成行也认
  assert.match(html, /class="katex-display"/);      // 公式块按 display 模式排版
  assert.match(html, /class="katex"/);              // 行内 $v$ 同样渲染
  assert.match(html, /∑/);
  assert.match(html, /λ/);
  assert.match(html, /<msubsup/);                   // d^2_{\Pi,i} 上下标堆叠
  assert.match(html, /accent/);                     // \bar q 的上划线
  assert.doesNotMatch(visibleOf(html), /\\sum|\\lambda|\\text/);  // 不残留裸 TeX
  assert.match(html, /<annotation encoding="application\/x-tex">/); // 可复制回 LaTeX
  assert.match(html, /<p>收尾<\/p>/);
});

test('math does not break table cells and spares currency', () => {
  const { run } = setup();
  const md = '| 符号 | 含义 |\n|---|---|\n| $\\lVert v\\rVert^2$ | 范数 |';
  const html = run(`mdRender(${JSON.stringify(md)})`);
  assert.equal((html.match(/<td/g) || []).length, 2);   // 公式里的内容没把单元格切坏
  assert.match(html, /∥/);                              // KaTeX 用 U+2225 排 \lVert
  // 金额不是公式: 不能被当成行内数学吃掉
  assert.match(run('mdRender("价格 $5 和 $10 之间")'), /<p>价格 \$5 和 \$10 之间<\/p>/);
  // 行内代码里的 $ 保持原样
  assert.match(run('mdRender("`$x^2$`")'), /<code>\$x\^2\$<\/code>/);
});

test('math tolerates latex document environments and partial streams', () => {
  const { run } = setup();
  // 模型常把 \begin{equation} 和 \label{} 一起输出, KaTeX 不认, 需先剥掉
  const eq = run(`mdRender(${JSON.stringify('$$\\begin{equation}\\label{eq:1} a^2+b^2=c^2 \\end{equation}$$')})`);
  assert.match(eq, /class="katex-display"/);
  assert.doesNotMatch(eq, /katex-error/);
  assert.doesNotMatch(visibleOf(eq), /equation|label/);
  // 流式输出到一半的公式不能让整块消失: 以原文+错误色呈现
  const half = run(`mdRender(${JSON.stringify('$$\\frac{a}{')})`);
  assert.match(half, /<div class="md-math">/);
  assert.match(half, /katex-error/);
  assert.match(half, /frac/);
  // LLM 常用但 KaTeX 没内置的命令由宏兜住, 不整条报错
  assert.doesNotMatch(run('mdRender("$\\\\argmax_x f(x)$")'), /katex-error/);
});

test('math renderer escapes html in every position', () => {
  const { run } = setup();
  const cases = ['$<script>alert(1)</script>$', '$\\text{<img src=x onerror=alert(1)>}$',
    '$x^{"><script>alert(1)</script>}$', '$\\begin{array}{"><script>bad</script>} a \\end{array}$',
    // trust 为 false: 这些命令不得产出链接/图片/内联样式注入
    '$\\href{javascript:alert(1)}{x}$', '$\\htmlStyle{background:url(x)}{y}$',
    '$\\includegraphics{x}$'];
  // Markdown 产出 + KaTeX 产出(span/svg/path 与 MathML)的标签全集
  const ok = new Set(['p', 'b', 'i', 'sub', 'sup', 'br', 'code', 'div', 'span',
    'svg', 'path', 'line', 'math', 'semantics', 'annotation', 'mrow', 'mi', 'mo',
    'mn', 'ms', 'mtext', 'mfrac', 'msqrt', 'mroot', 'msub', 'msup', 'msubsup',
    'mover', 'munder', 'munderover', 'mpadded', 'mphantom', 'mspace', 'mstyle',
    'menclose', 'mtable', 'mtr', 'mtd', 'merror']);
  for (const src of cases) {
    const html = run(`mdRender(${JSON.stringify(src)})`);
    for (const [, name, attr] of html.matchAll(/<\/?([a-zA-Z0-9]+)((?:\s+[a-zA-Z:-]+="[^"<>]*")*)\s*\/?>/g)) {
      assert.ok(ok.has(name.toLowerCase()), `意外标签 ${name}（来自 ${src}）`);
      assert.doesNotMatch(attr, /\son[a-z]+=/i);   // 不得出现事件处理器属性
    }
    const text = html.replace(/<\/?[a-zA-Z0-9]+(?:\s+[a-zA-Z:-]+="[^"<>]*")*\s*\/?>/g, '');
    assert.ok(!text.includes('<') && !text.includes('>'), `残留未转义尖括号: ${text}`);
    assert.doesNotMatch(html, /<a[\s>]|<img|<iframe|<script/i);   // 不生成可导航/可加载元素
  }
});

test('bold pairs across inline math and code', () => {
  const { run } = setup();
  // 模型很爱这样写; 旧实现先按公式 split 再逐段套正则,
  // ** 的开闭落在公式两侧的不同片段里, 永远配不上对 -> 原样显示 **
  const html = run(`mdRender(${JSON.stringify('**$d^2_{\\Pi,i}$：点到切平面的距离**')})`);
  assert.match(html, /<b>/);
  assert.match(html, /class="katex"/);
  assert.doesNotMatch(visibleOf(html), /\*\*/);   // 不残留星号
  // 一个粗体里跨多个公式
  const multi = run(`mdRender(${JSON.stringify('**$\\lambda_{bound}$、$\\lambda_{reg}$**：权重')})`);
  assert.match(multi, /<b>/);
  assert.equal((multi.match(/class="katex"/g) || []).length, 2);
  // 粗体包行内代码同理
  assert.match(run(`mdRender(${JSON.stringify('**调用 `run()` 之后**')})`), /<b>.*<code>/);
  // 乘号不能被当成斜体(旧的 /\*([^*]+)\*/ 会误伤)
  assert.doesNotMatch(run('mdRender("计算 3 * 4 * 5 的结果")'), /<i>/);
});

test('library list rows stay compact and sorting works', () => {
  const { element, run } = setup();
  run(`LIB = {folders:[{id:1,name:"方向一"}], tags:[], documents:[
    {id:1,path:"/a",name:"a.pdf",title:"Zeta 最后",folder_id:null,added:100,
     last_opened:300,highlights:2,tags:["综述"],progress:27,pages:28,exists:true},
    {id:2,path:"/b",name:"b.pdf",title:"Alpha 最先",folder_id:1,added:300,
     last_opened:100,highlights:0,tags:[],progress:3,pages:28,exists:false}
  ]}`);
  run('prefs.libView = "list"; prefs.libSort = "opened"; renderLibrary()');
  const html = element('#libList').innerHTML;
  assert.match(html, /class="doc dense/);        // 列表行
  assert.doesNotMatch(html, /data-move=/);       // 文件夹下拉不再每行一个
  assert.match(html, /data-ck="1"/);             // 批量勾选框
  assert.match(html, /96%|96/);                  // 进度百分比
  assert.match(html, /warn2/);                   // 文件失效标记
  assert.equal(element('#libCount').textContent, '2 篇');

  // 排序: 四种都按各自字段取首项
  const first = () => run('LIB.documents.slice().sort(LIB_SORTS[prefs.libSort].fn)[0].title');
  assert.equal(first(), 'Zeta 最后');
  run('prefs.libSort = "added"');
  assert.equal(first(), 'Alpha 最先');
  run('prefs.libSort = "title"');
  assert.equal(first(), 'Alpha 最先');
  run('prefs.libSort = "progress"');
  assert.equal(first(), 'Zeta 最后');
});

test('library bulk selection drops rows that left the filter', () => {
  const { element, run } = setup();
  run(`LIB = {folders:[{id:1,name:"方向一"}], tags:[], documents:[
    {id:1,path:"/a",name:"a.pdf",title:"甲",folder_id:1,added:1,last_opened:3,
     highlights:0,tags:[],progress:0,pages:10,exists:true},
    {id:2,path:"/b",name:"b.pdf",title:"乙",folder_id:null,added:2,last_opened:2,
     highlights:0,tags:[],progress:0,pages:10,exists:true}
  ]}`);
  run('prefs.libView = "list"; prefs.libSort = "opened"');
  run('libSel.add(1); libSel.add(2); renderLibrary()');
  assert.equal(run('libSel.size'), 2);
  assert.match(element('#libBulk').innerHTML, /已选 2 篇/);
  // 切到只含文档 1 的文件夹: 不可见的选中项被清理, 不会误操作到看不见的文档
  run('libScope = {kind:"folder", id:1, name:""}; renderLibrary()');
  assert.equal(run('libSel.size'), 1);
  assert.ok(run('libSel.has(1)'));
});

test('library titles and tags are escaped in list rows', () => {
  const { element, run } = setup();
  run(`LIB = {folders:[], tags:[], documents:[
    {id:1,path:"/<x>",name:"n.pdf",title:"<img src=x onerror=alert(1)>",
     folder_id:null,added:1,last_opened:1,highlights:0,
     tags:["<script>bad</script>"],progress:0,pages:0,exists:true}
  ]}`);
  run('prefs.libView = "list"; prefs.libSort = "opened"; renderLibrary()');
  const html = element('#libList').innerHTML;
  assert.doesNotMatch(html, /<img|<script/);
  assert.match(html, /&lt;img/);
});

test('library shelf renders cards with covers', () => {
  const { element, run } = setup();
  run(`LIB = {folders:[], tags:[], documents:[
    {id:7,path:"/a",name:"a.pdf",title:"有封面的",folder_id:null,added:1,
     last_opened:3,highlights:2,tags:["综述"],progress:14,pages:28,exists:true},
    {id:8,path:"/b",name:"b.epub",title:"文件丢了的",folder_id:null,added:2,
     last_opened:2,highlights:0,tags:[],progress:0,pages:0,exists:false}
  ]}`);
  // 书架由 body.shelf 决定, 与侧栏的 列表/详情 无关
  run('document.body.classList.contains = (c) => c === "shelf"');
  run('prefs.libView = "list"; prefs.libSort = "opened"; renderLibrary()');
  const html = element('#libList').innerHTML;
  assert.match(html, /class="card/);
  assert.doesNotMatch(html, /class="doc dense/);        // 书架不走列表行
  assert.match(html, /\/api\/thumb\/7\.png/);           // 存在的文档请求封面
  assert.match(html, /loading="lazy"/);                 // 懒加载, 不一次性拉完
  assert.doesNotMatch(html, /\/api\/thumb\/8\.png/);    // 文件已丢失的不请求
  assert.match(html, /class="ph">EPUB</);               // 退回扩展名占位
  assert.match(html, /width:50%/);                      // 14/28 的进度条
});

test('export excludes failed paragraphs and labels partial output', () => {
  const { context, element, run } = setup();
  let blobParts;
  context.Blob = class { constructor(parts) { blobParts = parts; } };
  context.URL = { createObjectURL: () => 'blob:test', revokeObjectURL() {} };
  context.document.body = { appendChild() {} };
  context.document.createElement = () => ({ click() {}, remove() {} });
  const para = (text, failed) => ({ classList: { contains: () => failed }, querySelector: () => ({textContent:text}) });
  const good = para('translated paragraph', false), bad = para('sensitive error details', true);
  const pg = {id:'R1', querySelectorAll: () => [good, bad]};
  element('#right').querySelectorAll = selector => ({
    '.pg .para': [good, bad], '.para.err': [bad], '.skeleton': [{textContent:'本页未完成，请重试'}], '.pg': [pg]
  })[selector] || [];
  run('INFO = {name:"paper"}; doExport()');
  assert.match(blobParts[0], /此导出不完整/);
  assert.match(blobParts[0], /translated paragraph/);
  assert.doesNotMatch(blobParts[0], /sensitive error details/);
});

test('link hot spots are positioned in percent and drop malformed entries', () => {
  const { run } = setup();
  const html = run(`linkHTML([
    [61.2, 79.2, 122.4, 158.4, 3, 396],
    [10, 10, 5, 20, 2, 100],
    [10, 10, 20, 20, "x", 100],
    [10, 10, 20, 20, 2, "<b>"],
  ], 612, 792)`);
  assert.equal((html.match(/class="plink"/g) || []).length, 1);
  assert.match(html, /data-tp="3" data-ty="396" data-tv="396"/);   // 旧格式无 tv: 同锚点
  assert.match(run('linkHTML([[1,1,9,9,2,400,120]], 612, 792)'), /data-ty="400" data-tv="120"/);
  assert.match(html, /left:10\.000%;top:10\.000%;width:10\.000%;height:10\.000%/);
  assert.doesNotMatch(html, /<b>/);
});

test('jumping to a reference and going back restores the reading position', () => {
  const { element, run } = setup();
  // 两页, 每页 1000px, 页面图与 .pg 等高; 左栏视口 800px
  const pane = element('#left');
  pane.scrollTop = 250;
  pane.getBoundingClientRect = () => ({ top: 0, bottom: 800, left: 0, width: 500, height: 800 });
  const pages = [1, 2].map((n) => {
    const el = element('#L' + n);
    el.id = 'L' + n;
    el.offsetHeight = 1000;
    el.getBoundingClientRect = () => {
      const top = (n - 1) * 1000 - pane.scrollTop;
      return { top, bottom: top + 1000, height: 1000 };
    };
    el.querySelector = (sel) => (sel === '.imgwrap' ? el : element(`#L${n} ${sel}`));
    return el;
  });
  pane.children = pages;
  for (const n of [1, 2]) {   // 译文栏没有内容
    element('#R' + n).getBoundingClientRect = () => ({ top: 0, bottom: 0, height: 0 });
  }
  element('#right').getBoundingClientRect = () => ({ top: 0, bottom: 800 });
  element('#right').children = [];
  run('INFO = {doc:"d1", fmt:"pdf", pages:2, sizes:[[612,792],[612,792]]}');

  run('jumpToLink(2, 396)');   // 第 2 页中部, 上方留 48px 余量
  assert.equal(pane.scrollTop, 1000 + 500 - 48);
  assert.equal(run('navBack.d1.length'), 1);
  assert.equal(element('#linkBack').style.display, 'block');

  run('navBackGo()');
  assert.equal(pane.scrollTop, 250);
  assert.equal(run('navBack.d1.length'), 0);
  assert.equal(element('#linkBack').style.display, 'none');

  // 图片链接: 滚到图顶(view), 高亮仍在图注(锚点)
  let mark = null;
  element('#L2 .llayer').appendChild = (el) => { mark = el; };
  run('jumpToLink(2, 594, 198)');   // 图注在 3/4 处, 图顶在 1/4 处
  assert.equal(pane.scrollTop, 1000 + 250 - 48);
  assert.equal(mark.style.top, '75.000%');
});

test('tabs can be reordered and stay marked draggable', () => {
  const { element, run } = setup();
  run('tabs = [{id:"a",info:{name:"A"}},{id:"b",info:{name:"B"}},'
    + '{id:"c",info:{name:"C"}},{id:"d",info:{name:"D"}}]; activeTab = "b"; renderTabs()');
  assert.match(element('#tabbar').innerHTML, /draggable="true"/);
  const ids = () => run('JSON.stringify(tabs.map(t => t.id))');
  run('moveTab("a", "c", false)');   // a 移到 c 前
  assert.equal(ids(), '["b","a","c","d"]');
  run('moveTab("d", "b", false)');   // d 移到最前
  assert.equal(ids(), '["d","b","a","c"]');
  run('moveTab("b", "c", true)');    // b 移到 c 后
  assert.equal(ids(), '["d","a","c","b"]');
  run('moveTab("b", "b", true)');    // 自身/未知 id 不动
  run('moveTab("b", "zzz", false)');
  assert.equal(ids(), '["d","a","c","b"]');
  assert.equal(run('activeTab'), 'b');   // 激活态不受排序影响
});

test('clicking a tab in shelf mode exits shelf', () => {
  const { context, element, run } = setup();
  const shelfLog = [];
  context.__shelfLog = shelfLog;
  run('const _setShelf = setShelf; setShelf = (on) => { __shelfLog.push(on); };');
  context.document.body.classList.contains = (c) => c === 'shelf';
  const mk = (id, name) => ({ id, info: { name, ready: true, pages: 1,
    sizes: [[612, 792]], chars: 100, paras: 1, provider: 'p', model: 'm' },
    pStart: 1, pEnd: 0 });
  run(`tabs = [${JSON.stringify(mk('a', 'A'))}, ${JSON.stringify(mk('b', 'B'))}]; activeTab = 'a'`);
  run('INFO = tabs[0].info');   // 与真实应用一致: 激活标签的 INFO 已就位
  run('switchTab("b")');             // 切到别的标签: 退出书架并完成切换
  assert.deepEqual(shelfLog, [false]);
  assert.equal(run('activeTab'), 'b');
  run('switchTab("b")');             // 点当前标签: 也退出书架(否则看似没反应)
  assert.deepEqual(shelfLog, [false, false]);
  context.document.body.classList.contains = () => false;   // 非书架不触发
  run('switchTab("a")');
  assert.deepEqual(shelfLog, [false, false]);
  assert.equal(run('activeTab'), 'a');
});

test('PDF zoom clamps at both limits and resets the slider and buttons', () => {
  const { element, run } = setup();
  element('#left').children = [];
  run('setZoom(7)');
  assert.equal(element('#zoomVal').textContent, '500%');
  assert.equal(element('#zoomIn').disabled, true);
  run('setZoom(0.1)');
  assert.equal(element('#zoomVal').textContent, '60%');
  assert.equal(element('#zoomOut').disabled, true);
  element('#zoomVal').onclick();
  assert.equal(run('prefs.zoom'), 1);
  assert.equal(Number(element('#zoomRange').value), 100);
  assert.equal(element('#zoomOut').disabled || element('#zoomIn').disabled, false);
});

test('fullscreen menu uses the desktop window when the native bridge is available', async () => {
  const { context, element } = setup();
  let toggles = 0;
  context.window.pywebview = { api: { toggle_fullscreen() { toggles++; } } };
  await element('#btnFullscreen').onclick();
  assert.equal(toggles, 1);
});

test('ctrl+wheel zoom keeps the reading position without scrolling', () => {
  const { context, element, run } = setup();
  const wheel = context.window._on && context.window._on.wheel;
  assert.ok(wheel, 'wheel 监听器已注册');
  // 左栏第 5 页: 几何随当前缩放变化, 模拟浏览器重排后的新尺寸
  const leftEl = element('#left');
  const pg = element('#L5');
  pg.id = 'L5';
  const z = () => run('prefs.zoom') || 1;
  Object.defineProperty(pg, 'offsetTop', { get: () => Math.round(400 * z()) });
  Object.defineProperty(pg, 'offsetHeight', { get: () => Math.round(800 * z()) });
  leftEl.children = [pg];
  leftEl.contains = () => true;
  leftEl.scrollTop = 600;             // 读到第 5 页的 1/4 处
  element('#right').scrollTop = 450;  // 另一栏不许被动
  let prevented = 0;
  const ev = { ctrlKey: true, metaKey: false, deltaY: -120, deltaMode: 0,
               target: {}, preventDefault() { prevented++; } };
  wheel(ev);                          // 向上滚两档: 放大到 120%
  assert.equal(prevented, 1);         // 浏览器默认的滚动/整页缩放被拦掉
  assert.equal(run('prefs.zoom'), 1.2);
  // 锚点恢复: 仍是第 5 页的 1/4 处(新几何下 480 + 0.25*960), 而不是留在原 scrollTop
  assert.equal(leftEl.scrollTop, 720);
  assert.equal(element('#right').scrollTop, 450);
  // 光标不在 PDF 栏: 只拦整页缩放, 不改缩放值
  leftEl.contains = () => false;
  wheel(ev);
  assert.equal(run('prefs.zoom'), 1.2);
  assert.equal(prevented, 2);
});

test('tag editing works in the default list view', () => {
  // 回归: 列表行没有 .tagsrow(只有详情/书架有), closest(".tagsrow") 返回
  // null, 紧接着赋值 innerHTML 直接抛 TypeError —— 默认视图下标签编辑全废。
  const { run } = setup();
  run(`LIB = {folders:[], tags:[], documents:[
    {id:7,path:"/a",name:"a.pdf",title:"甲",folder_id:null,added:1,
     last_opened:1,highlights:0,tags:["综述","图像"],progress:0,pages:9,exists:true}
  ]}`);
  // 模拟列表行里的「标签」按钮: 没有 .tagsrow 祖先, 只有 .doc
  run(`fakeRow = { innerHTML: "", querySelector: () => ({ focus(){}, value:"",
         addEventListener(){} }) };
       fakeBtn = { dataset: { tags: "7" },
         closest: (sel) => (sel === ".doc" ? fakeRow : null) };
       editTagsInline(fakeBtn)`);
  assert.match(run('fakeRow.innerHTML'), /class="tagedit"/);
  assert.match(run('fakeRow.innerHTML'), /综述, 图像/);

  // 找不到任何容器时安静退出, 不抛异常
  run(`editTagsInline({ dataset:{tags:"7"}, closest: () => null })`);
});

test('recoverLib unlocks itself when the request fails', async () => {
  // 回归: try 内的早期 return 跳过 libRecovering 复位, 一次失败后
  // 本次会话内划线功能再也无法自愈。
  const { run } = setup();
  run('INFO = {doc:"d1", lib:0, fmt:"pdf"}');
  run('fetch = async () => ({ ok:false, status:500, text: async () => "boom" })');
  await run('recoverLib()');
  assert.equal(run('libRecovering'), false);

  // 第二次仍能真正发出请求(不再被旧的锁挡住)
  run('calls = 0; fetch = async () => { calls++; return { ok:false, status:500,'
    + ' text: async () => "boom" }; }');
  await run('recoverLib()');
  assert.equal(run('calls'), 1);
  assert.equal(run('libRecovering'), false);
});

test('closing a tab releases that document caches', () => {
  // 回归: 文档 id 是 uuid, 关掉再打开同一文件也是新 id, 旧 key 永不命中
  // 也不会被覆盖 —— 不显式释放就随开关次数单调增长。
  const { run } = setup();
  run(`marksByDoc["d1"] = {1:[{id:1,rects:[],color:"yellow"}]};
       wordsByDoc["d1"] = {1:[[0,0,1,1,"w",0,0]]};
       navBack["d1"] = [{left:1,right:2}];
       marksByDoc["d2"] = {}; wordsByDoc["d2"] = {};`);
  run('dropDocCache("d1")');
  assert.equal(run('JSON.stringify(Object.keys(marksByDoc))'), '["d2"]');
  assert.equal(run('JSON.stringify(Object.keys(wordsByDoc))'), '["d2"]');
  assert.equal(run('JSON.stringify(Object.keys(navBack))'), '[]');
  run('dropDocCache("")');   // 空 id 不误删
  assert.equal(run('JSON.stringify(Object.keys(marksByDoc))'), '["d2"]');
});

test('qa sessions carry their own library id', () => {
  // 回归: qaPersist 读全局 INFO.lib, 流式回答期间切换文档会把答案
  // 写进另一篇文档的文库条目下。
  const { run } = setup();
  run('INFO = {doc:"d1", lib:11}; qaSessions = []; qaSeq = 0; qaNewSession()');
  assert.equal(run('qaSessions[0].lib'), 11);

  // 切到另一篇文档后, 用捕获的 lib 落库, 而不是当前的 INFO.lib
  // (libPost 是 const, 这里换掉它底层的 fetch)
  run(`sent = []; fetch = async (url, opt) => {
         sent.push([url, JSON.parse(opt.body).lib]);
         return { ok:true, json: async () => ({ id: 5 }) }; };
       mySess = qaSessions[0]; INFO = {doc:"d2", lib:22};
       qaPersist(mySess, 11)`);
  assert.equal(run('JSON.stringify(sent)'), '[["/api/qa/sessions",11]]');
});

test('library rows offer rename in all three views', () => {
  const { element, run } = setup();
  run(`LIB = {folders:[], tags:[], documents:[
    {id:3,path:"/a",name:"a.pdf",title:"",folder_id:null,added:1,
     last_opened:1,highlights:0,tags:[],progress:0,pages:9,exists:true}
  ]}`);
  for (const v of ["list", "detail", "shelf"]) {
    run(`prefs.libView = "${v === "shelf" ? "list" : v}";`);
    if (v === "shelf") run('document.body.classList.add("shelf")');
    else run('document.body.classList.remove("shelf")');
    run('renderLibrary()');
    const html = element('#libList').innerHTML;
    assert.match(html, new RegExp(`data-rename="3"`), `${v} 视图缺重命名入口`);
  }
  run('document.body.classList.remove("shelf")');
});

test('rename inline replaces the title with an input and commits', async () => {
  const { run } = setup();
  run(`LIB = {folders:[], tags:[], documents:[
    {id:3,path:"/a",name:"a.pdf",title:"旧名字",folder_id:null,added:1,
     last_opened:1,highlights:0,tags:[],progress:0,pages:9,exists:true}
  ]}`);
  // DOM 桩没有 replaceWith/focus/select, 在这里补齐最小实现
  run(`made = null;
       document.createElement = () => (made = {
         className:"", value:"", placeholder:"", focus(){}, select(){},
         onclick:null, onblur:null, onkeydown:null,
       });
       titleEl = { replaceWith(n) { this.replaced = n; } };
       sent = [];
       fetch = async (url, opt) => {
         if (url === "/api/library") return { ok:true,
           json: async () => LIB };
         sent.push([url, JSON.parse(opt.body)]);
         return { ok:true, json: async () => ({}) };
       };
       btn = { dataset:{ rename:"3" },
               closest: () => ({ querySelector: (sel) =>
                 sel === ".t" ? titleEl : null,
                 querySelectorAll: () => [],
               }) };
       renameDocInline(btn)`);
  assert.equal(run('titleEl.replaced === made'), true);
  assert.equal(run('made.value'), '旧名字');
  run('made.value = "新标题"');
  await run('made.onblur()');
  assert.equal(run('JSON.stringify(sent[0])'),
    '["/api/library/documents/rename",{"id":3,"title":"新标题"}]');
});

test('renaming a document refreshes its open tab and the title bar', () => {
  // 回归: 标签名与标题栏取自各自保存的 info, 只改文库列表它们不会变
  const { element, run } = setup();
  run(`tabs = [{id:"d1",info:{doc:"d1",lib:3,name:"a.pdf",title:"旧名"}},
               {id:"d2",info:{doc:"d2",lib:4,name:"b.pdf",title:"别的"}}];
       activeTab = "d1"; INFO = tabs[0].info; renderTabs()`);
  assert.match(element('#tabbar').innerHTML, /旧名/);

  run('applyDocTitles({ d1: "新名字" })');
  assert.match(element('#tabbar').innerHTML, /新名字/);
  assert.doesNotMatch(element('#tabbar').innerHTML, /旧名/);
  assert.match(element('#tabbar').innerHTML, /别的/);       // 其他标签不受影响
  assert.equal(element('#docTitle').textContent, '新名字');
  assert.equal(run('INFO.title'), '新名字');

  // 清空后回退到文件名显示
  run('applyDocTitles({ d1: "" })');
  assert.equal(element('#docTitle').textContent, 'a.pdf');

  // 不是当前标签的文档: 只改标签, 不动标题栏
  run('applyDocTitles({ d2: "改了" })');
  assert.match(element('#tabbar').innerHTML, /改了/);
  assert.equal(element('#docTitle').textContent, 'a.pdf');
});

test('query matches original and translated passages and preserves cross-page anchors', () => {
  const {run} = setup();
  run('const t={index:[[{idx:0,src:"Mesh MESH",rects:[[1,0,0,10,10],[2,0,0,10,10]]}]],translated:{1:[{idx:0,dst:"网格 Mesh"}]}};indexAnchors(t);');
  assert.equal(run('t.lineMap[2][0].key'), '1-0');
  assert.equal(run('findIn(t,"mesh","all").length'), 3);
  assert.equal(run('findIn(t,"网格","dst")[0].page'), 1);
  assert.equal(run('findIn(t,"网格","src").length'), 0);
});

test('chapter and quick reading respect nested table of contents', () => {
  const {run} = setup();
  run('const book={pages:10,toc:[[1,"Introduction",1],[2,"Context",2],[1,"Methods",3],[1,"Conclusion",9],[1,"Appendix",10]]}');
  assert.equal(run('sectionRange(book,1).join()'), '1,2');
  assert.equal(run('sectionRange(book,3).join()'), '3,8');
  assert.equal(run('quickPages({info:book}).join()'), '1,2,9');
  assert.equal(run('sectionRange({pages:100},7).join()'), '7,7');
});

test('only validated prose citations become buttons, never code or fabricated references', () => {
  const {run} = setup();
  const content = '证据 [D1P2B3] 无效 [D9P8B7] 代码 ' + String.fromCharCode(96) + '[D1P2B3]' + String.fromCharCode(96);
  const html = run('answerHTML(' + JSON.stringify(content) + ',["[D1P2B3]"])');
  assert.equal((html.match(/data-ref=/g)||[]).length, 1);
  assert.match(html,/data-ref="1-2-3"/);
  assert.match(html,/引用未验证/);
  assert.match(html,/<code>\[D1P2B3\]<\/code>/);
});

test('retry retains only unfinished and failed pages, never touches a second tab', () => {
  const {run} = setup();
  run('tabs=[{id:"a",info:{}},{id:"b",info:{}}];activeTab="b";tabs.forEach(initReading);');
  run('tabs[0].job={stream:{close(){}},remaining:new Set([4,5]),failed:[2]};cancelTask(tabs[0]);');
  assert.equal(run('tabs[0].pending.join()'), '4,5,2');
  assert.equal(run('tabs[1].pending.length'), 0);
  assert.equal(run('tabs[0].job'), null);
});

test('Markdown excerpts include attribution, location and notes', () => {
  const {run} = setup();
  const text=run('excerptMarkdown({info:{title:"研究"}},[{page:8,created:1,color:"blue",original:"mesh",translation:"网格",note:"来源",explanation:"计算几何"}])');
  for(const part of ['研究','第 8 页','术语定义','mesh','网格','来源','计算几何']) assert.ok(text.includes(part));
});

test('quit closes streams for every document without relying on global es', async () => {
  const {context,run}=setup();
  const closed=[], requests=[];
  context.confirm=()=>true;
  context.closeStream=id=>closed.push(id);
  context.fetch=async url=>{requests.push(url);return {ok:true}};
  run('tabs=[1,2].map(id=>({id,running:true,job:{stream:{close:()=>closeStream(id)}}}))');
  await run('requestQuit(false)');
  assert.deepEqual(closed,[1,2]);
  assert.deepEqual(requests,['/api/shutdown']);
});

test('updating waits for background work and the note editor', () => {
  const {element,run}=setup();
  run('tabs=[{id:1},{id:2,running:true}]');
  assert.match(run('updateBlocker()'),/翻译/);
  run('tabs[1].running=false;qaBusy=true');
  assert.match(run('updateBlocker()'),/AI/);
  run('qaBusy=false');
  element('#studyDialog').open=true;
  assert.match(run('updateBlocker()'),/笔记/);
  element('#studyDialog').open=false;
  assert.equal(run('updateBlocker()'),'');
});

test('edits invalidate in-flight translations, including when restoring the same source', async () => {
  const { context, element, run } = setup();
  const requests = [];
  context.fetch = (_, opts) => new Promise(resolve => {
    requests.push({ text: JSON.parse(opts.body).text,
      reply: dst => resolve({ ok: true, json: async () => ({ dst }) }) });
  });
  const source = element('#trSource');
  source.focus = source.setSelectionRange = () => {};
  run('INFO={doc:"A"}; pendingMark={doc:"A", text:"Trial", x:50, y:50, layer:$("#L1")}');
  const first = element('#hlTr').onclick();
  source.value = 'Trial 1';
  source.oninput();
  element('#trReset').onclick();
  const second = element('#trSubmit').onclick();
  assert.deepEqual(requests.map(r => r.text), ['Trial', 'Trial']);
  requests[1].reply('新译文');
  await second;
  requests[0].reply('旧译文');
  await first;
  assert.equal(element('#trResult').textContent, '新译文');
  assert.equal(run('pendingMark.excerpt.translation'), '新译文');
  source.value = 'Trial 2';
  source.oninput();
  const third = element('#trSubmit').onclick();
  run('discardPending()');
  requests[2].reply('迟到的译文');
  await third;
  assert.equal(element('#trPop').style.display, 'none');
  assert.equal(element('#trResult').textContent, '');
});
