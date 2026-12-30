// ASB Studio の画面を、偽の Claude・保存先・裏方で動かして確かめる（外部との通信も課金もなし）。
// 使い方：node studio/check.mjs [ノートの plan.json] [画像のフォルダー]
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)("playwright");
const here = dirname(fileURLToPath(import.meta.url));
const [planFile, imageDir] = process.argv.slice(2);
const shots = join(here, "..", ".studio-work", "shots");
mkdirSync(shots, { recursive: true });

const sampleNote = (name, body, extra = {}) => ({ path: `01 Concepts/${name}.md`, name, title: name, folder: "01 Concepts", source: name, domain: "AI", guidance: "", created: "2026-12-01", tags: ["AI"], body, images: [], ...extra });
const notes = planFile
  ? Object.fromEntries(Object.entries(JSON.parse(readFileSync(planFile)).writes).map(([k, w]) => [k, { ...w.data, images: w.data.images.map((i) => ({ ...i, asset: i.sha })) }]))
  : {};
notes.aaaaaaaa = sampleNote("検証ノート", "# x\n\n## Summary\n\n<img src=x onerror=\"window.hacked=1\"> **太字** と [[検証ノート2]]\n\n## Related Notes\n\n- [[検証ノート2]] — application\n\n## References\n\n- https://example.com/a\n- [悪い](javascript:alert(1))");
notes.bbbbbbbb = sampleNote("検証ノート2", "# y\n\n## Summary\n\n2つ目\n\n| 項目 | 値 |\n|---|---|\n| a | b |");

const server = createServer((req, res) => {
  const blob = req.url.match(/^\/_blob\/([0-9a-f]+)$/);
  if (blob && imageDir && existsSync(join(imageDir, `${blob[1]}.webp`))) return res.writeHead(200, { "content-type": "image/webp" }).end(readFileSync(join(imageDir, `${blob[1]}.webp`)));
  if (req.url === "/") return res.writeHead(200, { "content-type": "text/html" }).end(readFileSync(join(here, "index.html")));
  res.writeHead(404).end();
}).listen(0, "127.0.0.1");
await new Promise((ok) => server.once("listening", ok));
const url = `http://127.0.0.1:${server.address().port}/`;

function fake(seed) {
  const store = { notes: new Map(Object.entries(seed)), talks: new Map(), jobs: new Map() }, subs = [];
  const snap = (name) => ({ docs: [...store[name]].map(([id, d]) => ({ id, exists: true, data: () => d })), metadata: { fromCache: false } });
  const tell = (name) => subs.filter((s) => s.name === name).forEach((s) => s.next(snap(name)));
  const put = (path, data, merge) => { const [name, id] = path.split("/"); store[name].set(id, structuredClone(merge ? { ...store[name].get(id), ...data } : data)); setTimeout(() => tell(name)); };
  const db = {
    doc: (path) => ({ set: async (d) => put(path, d), update: async (d) => put(path, d, true) }),
    collection: (name) => ({ onSnapshot: (next) => { subs.push({ name, next }); setTimeout(() => next(snap(name)), 30); return () => {}; } }),
  };
  const T = (window.fake = { store, put, prompts: [], fired: [], fireError: null, sampleError: null, memo: null, links: null });
  const sample = async (input, o = {}) => {
    T.prompts.push({ input, webSearch: !!o.webSearch });
    if (T.sampleError) throw { code: T.sampleError };
    const text = "切り口は2つ考えられます。\n\n- **仕組み**から説明する\n- 使いどころから説明する\n\n読む人は誰を想定していますか？";
    for (let i = 10; i < text.length; i += 20) { if (o.signal?.aborted) throw { code: "cancelled", text: text.slice(0, i) }; o.onText?.({ text: text.slice(0, i) }); await new Promise((ok) => setTimeout(ok, 15)); }
    o.onText?.({ text });
    return { text, truncated: false };
  };
  sample.json = async (input) => { T.prompts.push({ input }); return typeof input === "string" ? T.links : T.memo; };
  sample.limits = async () => ({ webSearch: { maxSearches: 5 } });
  const mcp = { callTool: async (...a) => { T.fired.push(a); if (T.fireError) throw { code: T.fireError }; return { payload: {} }; } };
  window.claude = { use: async (n) => ({ db, sample, mcp })[n] ?? null };
}

const problems = [];
const ok = (cond, what) => { if (!cond) problems.push(what); };
const browser = await chromium.launch();
async function open(viewport, scheme = "light") {
  const page = await (await browser.newContext({ viewport, colorScheme: scheme })).newPage();
  page.on("pageerror", (e) => problems.push(`エラー：${e.message}`));
  await page.route(/googleapis|gstatic/, (r) => r.abort());
  await page.addInitScript(fake, notes);
  await page.goto(url);
  await page.waitForTimeout(150);
  return page;
}
const fits = async (page, name) => {
  const r = await page.evaluate(() => ({
    wide: document.documentElement.scrollWidth > innerWidth || document.querySelector("main").scrollWidth > document.querySelector("main").clientWidth,
    small: [...document.querySelectorAll("button:not(.link),input:not([type=checkbox]),select,textarea")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height < 43.5).map((e) => e.textContent.slice(0, 12) || e.id),
  }));
  ok(!r.wide, `${name}：横にはみ出す`);
  ok(!r.small.length, `${name}：小さい操作：${r.small}`);
};
const shot = async (page, name) => { await fits(page, name); await page.screenshot({ path: join(shots, `${name}.png`) }); };
const last = (page, kind) => page.evaluate((k) => [...window.fake.store.jobs.values()].filter((j) => j.request.kind === k).at(-1), kind);

async function mainFlow() {
  const page = await open({ width: 390, height: 844 });
  await shot(page, "phone-1-start");
  await page.fill("#say", "Transformer のノートを作りたい");
  await page.click("#send");
  await page.waitForFunction(() => document.querySelector("#send").textContent === "送る" && document.querySelectorAll(".ai").length === 1);
  await shot(page, "phone-2-talk");
  ok(await page.evaluate(() => window.fake.prompts[0].input[0].content.includes("検証ノート2")), "会話に既存ノートの一覧が渡っていない");
  await page.evaluate(() => { window.fake.memo = { action: "create", input: "Transformer", compare: false, pages: 9, guidance: "高校生向け。Page 1: 全体像" }; });
  await page.click("#to-memo");
  await page.waitForSelector("#m-go");
  ok((await page.inputValue("#m-pages")) === "5", "枚数が上限に収まっていない");
  await page.selectOption("#m-pages", "2");
  await shot(page, "phone-3-memo");
  ok((await page.textContent("#memo")).includes("$0.14"), "費用の目安が枚数に合っていない");
  await page.click("#m-go");
  await page.waitForFunction(() => window.fake.fired.length === 1);
  const job = await last(page, "generate"), fired = await page.evaluate(() => window.fake.fired[0]);
  ok(job.request.pages === 2 && job.request.max_images === 2 && job.request.input === "Transformer" && !job.request.overwrite, "依頼の中身が違う");
  ok(fired[1] === "fire_trigger" && fired[2].text === `job: ${job.request.id}`, "起動の呼び出しが違う");
  await page.waitForTimeout(100);
  await shot(page, "phone-4-running");
  await page.evaluate((id) => window.fake.put(`jobs/${id}`, { status: "done", noteId: "aaaaaaaa", updatedAt: Date.now() }, true), job.request.id);
  await page.click("text=ノートを開く");
  ok((await page.textContent("#note h2.title")) === "検証ノート", "できたノートが開かない");
  ok(await page.evaluate(() => !window.hacked && !document.querySelector("#note article img[src='x']")), "ノートの中の HTML が動く");
  ok(await page.evaluate(() => !document.querySelector("a[href^='javascript']")), "javascript: のリンクができる");
  await page.click("#note .link >> text=検証ノート2");
  ok((await page.textContent("#note")).includes("このノートへのリンク"), "逆向きのリンクが出ない");
  // 既存ノートの一部を直す
  await page.click("text=このノートを直す");
  await page.fill("#say", "要約を易しく");
  await page.click("#send");
  await page.waitForFunction(() => document.querySelector("#send").textContent === "送る" && document.querySelectorAll(".ai").length === 1);
  await page.evaluate(() => { window.fake.memo = { action: "revise", target: "summary", instruction: "中学生にも分かる言葉で" }; });
  await page.click("#to-memo");
  await page.waitForSelector("#m-inst");
  await shot(page, "phone-5-revise");
  await page.click("#m-go");
  await page.waitForFunction(() => window.fake.fired.length === 2);
  const revise = await last(page, "revise");
  ok(revise.request.note === "検証ノート2" && revise.request.max_images === 0, "手直しの依頼が違う");
  // 開き直しても会話が残る
  ok(await page.evaluate(() => window.fake.store.talks.size === 2), "会話が保存されていない");
}
async function otherFlow() {
  const page = await open({ width: 390, height: 844 });
  // 記事を貼る
  await page.click("#open-paste");
  await page.fill("#p-url", "example.com");
  await page.click("#p-ok");
  ok(await page.isVisible("#p-err"), "URL の間違いを知らせない");
  await page.fill("#p-url", "https://example.com/news");
  await page.fill("#p-text", "記事の本文");
  await page.click("#p-ok");
  await page.waitForFunction(() => document.querySelectorAll(".ai").length === 1 && document.querySelector("#send").textContent === "送る");
  await page.evaluate(() => { window.fake.memo = { action: "remake", input: "無視される", pages: 1, guidance: "" }; });
  await page.click("#to-memo");
  await page.waitForSelector("#m-go");
  await page.evaluate(() => { window.fake.fireError = "server_not_connected"; });
  await page.click("#m-go");
  await page.waitForSelector("text=起動する許可がありません");
  const job = await last(page, "generate");
  ok(job.request.input === "https://example.com/news" && job.request.captured_text === "記事の本文" && !job.request.overwrite, "貼った記事の依頼が違う");
  await shot(page, "phone-6-blocked");
  // Claude の上限
  await page.evaluate(() => { window.fake.sampleError = "rate_limited"; });
  await page.click("#new-talk");
  await page.fill("#say", "消えないでほしい文");
  await page.click("#send");
  await page.waitForSelector("text=使用量の上限");
  ok((await page.inputValue("#say")) === "消えないでほしい文", "失敗したとき、書いた文が消える");
  // 整理
  await page.evaluate(() => { window.fake.sampleError = null; window.fake.fireError = null; window.fake.links = [{ note: "検証ノート2", links: ["検証ノート:prerequisite", "ないノート", "検証ノート2"] }, { note: "ないノート", links: ["検証ノート"] }]; });
  await page.click("#tab-tidy");
  await page.click("text=案を出す");
  await page.waitForSelector("text=1件を書き込む");
  await shot(page, "phone-7-tidy");
  await page.click("text=1件を書き込む");
  await page.waitForFunction(() => [...window.fake.store.jobs.values()].some((j) => j.request.kind === "links"));
  const links = await last(page, "links");
  ok(JSON.stringify(links.request.items) === JSON.stringify([{ note: "検証ノート2", links: ["検証ノート:prerequisite"] }]), "ないノートへのリンクが混じる");
  // 探す
  await page.click("#tab-notes");
  await page.fill("#q", "2つ目 AI");
  ok((await page.textContent("#count")) === "1件", "検索の結果が違う");
}
async function looks(name, viewport, scheme) {
  const page = await open(viewport, scheme);
  await page.click("#tab-notes");
  await page.waitForTimeout(400);
  await shot(page, `${name}-notes`);
  const target = page.locator("#rows .item", { hasText: "MCP" }).first();
  await ((await target.count()) ? target : page.locator("#rows .item").first()).click();
  await page.waitForTimeout(400);
  await shot(page, `${name}-note`);
}
await Promise.all([mainFlow(), otherFlow(), looks("phone", { width: 390, height: 844 }), looks("narrow", { width: 360, height: 700 }, "dark"), looks("pc", { width: 1280, height: 800 })].map((p) => p.catch((e) => problems.push(`止まった：${e.message.split("\n").slice(0, 3).join(" ")}`))));
await browser.close();
server.close();
console.log(problems.length ? problems.join("\n") : "問題なし");
process.exit(problems.length ? 1 : 0);
