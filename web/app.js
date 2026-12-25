/* English Writing Coach · 前端交互 */
(function () {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

  const store = {
    get(k, fallback) {
      try {
        const v = localStorage.getItem(k);
        return v ? JSON.parse(v) : fallback;
      } catch (e) {
        return fallback;
      }
    },
    set(k, v) {
      try {
        localStorage.setItem(k, JSON.stringify(v));
      } catch (e) { /* ignore */ }
    },
  };

  const BOOK_KEY = "jingdu_wordbook_v2";

  const state = {
    running: false,
    data: null,
    quiz: false,
    chat: [],
    book: store.get(BOOK_KEY, []),
  };
  if (!Array.isArray(state.book)) state.book = [];

  /* ---------------- health & helpers ---------------- */

  async function checkHealth() {
    const box = $("#modelState");
    const text = $("#modelText");
    try {
      const res = await fetch("/api/health");
      const d = await res.json();
      if (d.configured) {
        box.classList.add("on");
        box.classList.remove("off");
        text.textContent = "GLM 在线";
      } else {
        box.classList.add("off");
        box.classList.remove("on");
        text.textContent = "模型未配置";
      }
    } catch (e) {
      box.classList.add("off");
      box.classList.remove("on");
      text.textContent = "服务未连接";
    }
  }

  function notice(msg) {
    const n = $("#notice");
    if (!msg) {
      n.hidden = true;
      n.textContent = "";
      return;
    }
    n.hidden = false;
    n.textContent = msg;
  }

  function secTitle(title, extra) {
    return `<div class="sec-title"><h2>${esc(title)}</h2>${extra || ""}</div>`;
  }

  /* ---------------- 总览与语言诊断 ---------------- */

  const SCORE_LABELS = [
    ["grammar", "语法"],
    ["vocab", "词汇"],
    ["structure", "句式"],
    ["naturalness", "地道"],
  ];

  function renderOverview(ov, style) {
    if (!ov) return;
    const sc = ov.scores || {};
    const bars = SCORE_LABELS.map(([k, label]) => {
      const v = Math.max(0, Math.min(10, Number(sc[k]) || 0));
      return `<div class="score-row">
        <span class="score-label">${label}</span>
        <span class="score-bar"><i style="width:${v * 10}%"></i></span>
        <b>${v}</b>
      </div>`;
    }).join("");
    const pills = [];
    if (ov.cefr) pills.push(`<span class="pill strong">CEFR ${esc(ov.cefr)}</span>`);
    if (style.sentence_type) pills.push(`<span class="pill">${esc(style.sentence_type)}</span>`);
    if (style.register) pills.push(`<span class="pill">${esc(style.register)}</span>`);

    const list = (arr) =>
      (arr || []).map((x) => `<li>${esc(x)}</li>`).join("");
    const hi = style.highlights || [];
    const wk = style.weaknesses || [];

    $("#overviewSlot").innerHTML = `
      ${secTitle("总览")}
      <div class="ov-top">
        <div class="ov-score"><b>${Number(ov.score) || 0}</b><span>综合评分</span></div>
        <div class="ov-main">
          ${pills.length ? `<div class="ov-pills">${pills.join("")}</div>` : ""}
          ${ov.verdict ? `<p class="verdict">${esc(ov.verdict)}</p>` : ""}
        </div>
      </div>
      <div class="score-bars">${bars}</div>
      ${hi.length || wk.length ? `
      <div class="diag-grid">
        <div class="diag-col good">
          <h3>亮点</h3>
          <ul>${hi.length ? list(hi) : "<li>暂无</li>"}</ul>
        </div>
        <div class="diag-col need">
          <h3>可提升</h3>
          <ul>${wk.length ? list(wk) : "<li>暂无</li>"}</ul>
        </div>
      </div>` : ""}`;
  }

  /* ---------------- 情感 ---------------- */

  function renderSentiment(s) {
    const cls = s.label === "正面" ? "pos" : s.label === "负面" ? "neg" : "neu";
    const pips = Array.from({ length: 5 }, (_, i) =>
      `<i class="${i < s.intensity ? "on" : ""}"></i>`).join("");
    const tones = (s.tones || [])
      .map((t) => `<span class="tone">${esc(t)}</span>`).join("");
    const cues = (s.cues || [])
      .map((c) => `<span class="cue">${esc(c)}</span>`).join("");
    $("#sentimentSlot").innerHTML = `
      ${secTitle("情感")}
      <div class="sent-row">
        <div class="sent-label ${cls}">${esc(s.label)}</div>
        <div class="pips">${pips}</div>
        ${s.attitude ? `<span class="pill">${esc(s.attitude)}</span>` : ""}
        ${tones ? `<div class="tones">${tones}</div>` : ""}
      </div>
      ${s.comment ? `<p class="sent-comment">${esc(s.comment)}</p>` : ""}
      ${cues ? `<div class="cues"><span class="cue-lab">原文线索</span>${cues}</div>` : ""}`;
  }

  /* ---------------- 语法纠错 + 知识点 ---------------- */

  function renderGrammar(errors) {
    let body;
    if (!errors.length) {
      body = `<div class="clean">没有发现语法错误，这句是干净的。</div>`;
    } else {
      body = errors.map((g) => `
        <div class="err">
          <div class="err-head">
            <span class="wrong">${esc(g.wrong)}</span>
            <span class="arrow">→</span>
            <span class="fix">${esc(g.fix)}</span>
            ${g.type ? `<span class="g-type">${esc(g.type)}</span>` : ""}
          </div>
          ${g.why ? `<p class="why">${esc(g.why)}</p>` : ""}
          ${g.knowledge || g.rule ? `<div class="know">
            <div class="know-head">${g.rule ? `<b>${esc(g.rule)}</b>` : ""}<span class="know-tag">知识点</span></div>
            ${g.knowledge ? `<p>${esc(g.knowledge)}</p>` : ""}
            ${g.example ? `<p class="know-ex"><span>例</span>${esc(g.example)}</p>` : ""}
          </div>` : ""}
        </div>`).join("");
    }
    $("#grammarSlot").innerHTML = `${secTitle("语法纠错")}${body}`;
  }

  /* ---------------- 润色 ---------------- */

  async function copyText(t) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(t);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = t;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
    } finally {
      ta.remove();
    }
  }

  function tokenizeEn(s) {
    return String(s || "").match(/[A-Za-z0-9']+|\s+|[^\sA-Za-z0-9']+/g) || [];
  }

  function diffWords(prev, cur) {
    const a = tokenizeEn(prev);
    const b = tokenizeEn(cur);
    const key = (t) => t.toLowerCase();
    const n = a.length;
    const m = b.length;
    const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        dp[i][j] = key(a[i]) === key(b[j])
          ? dp[i + 1][j + 1] + 1
          : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const parts = [];
    let i = 0;
    let j = 0;
    let blocks = 0;
    let last = "same";
    const push = (t, s) => {
      parts.push({ t, s });
      if (s !== "same" && s !== last) blocks++;
      last = s;
    };
    while (i < n && j < m) {
      if (key(a[i]) === key(b[j])) {
        push(a[i], "same");
        i++;
        j++;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) {
        push(a[i], "del");
        i++;
      } else {
        push(b[j], "add");
        j++;
      }
    }
    while (i < n) { push(a[i], "del"); i++; }
    while (j < m) { push(b[j], "add"); j++; }
    return { parts, blocks };
  }

  function diffHTML(diff) {
    return diff.parts.map((p) => {
      if (p.s === "same") return esc(p.t);
      if (p.s === "del") return `<span class="d-del">${esc(p.t)}</span>`;
      return `<span class="d-add">${esc(p.t)}</span>`;
    }).join("");
  }

  function renderPolish(d) {
    const versions = [
      { label: "纠错版", note: "只改语法，不动你的原话", text: d.corrected_text || "" },
    ].concat((d.versions || []).map((v) => ({
      label: v.label || "润色",
      note: v.note || "",
      text: v.text || "",
    })));
    const prevTexts = [d.input || ""];
    for (let i = 1; i < versions.length; i++) prevTexts.push(versions[i - 1].text || "");
    const copies = versions.map((v, i) => {
      const diff = diffWords(prevTexts[i] || "", v.text || "");
      return `
      <div class="ver">
        <div class="ver-head">
          <span class="ver-label">${esc(v.label)}</span>
          ${diff.blocks ? `<span class="ver-chg">改动 ${diff.blocks} 处</span>` : ""}
          <button type="button" class="ghost" data-copy="${i}">复制</button>
        </div>
        <div class="polish-text">${diffHTML(diff)}</div>
        ${v.note ? `<p class="ver-note">${esc(v.note)}</p>` : ""}
      </div>`;
    }).join("");
    const ups = (d.upgrades || []).map((u) => `
      <li class="up-row">
        <div class="up-line">
          <span class="up-from">${esc(u.from)}</span>
          <span class="arrow">→</span>
          <span class="up-to">${esc(u.to)}</span>
        </div>
        ${u.why ? `<p class="up-why">${esc(u.why)}</p>` : ""}
      </li>`).join("");
    $("#polishSlot").innerHTML = `
      ${secTitle("润色")}
      ${copies}
      ${ups ? `<div class="up-block"><h3>升级要点</h3><ul class="up-list">${ups}</ul></div>` : ""}
      <div class="style-block">
        <span class="style-lab">换个场景再写一版</span>
        <div class="style-btns">
          <button type="button" class="ghost" data-style="学术写作">学术写作</button>
          <button type="button" class="ghost" data-style="演讲稿">演讲稿</button>
          <button type="button" class="ghost" data-style="日常口语">日常口语</button>
          <button type="button" class="ghost" data-style="商务邮件">商务邮件</button>
        </div>
      </div>
      <div class="style-result" id="styleResult" hidden></div>`;

    const baseText = (versions[versions.length - 1] && versions[versions.length - 1].text) || d.input || "";
    $$("#polishSlot [data-style]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (btn.dataset.busy === "1") return;
        const style = btn.getAttribute("data-style");
        const box = $("#styleResult");
        $$("#polishSlot [data-style]").forEach((b) => { b.disabled = true; });
        box.hidden = false;
        box.innerHTML = `<div class="style-loading">正在改写成「${esc(style)}」…</div>`;
        try {
          const res = await fetch("/api/restyle", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text: baseText, style }),
          });
          const r = await res.json();
          if (!res.ok || !r || r.error) throw new Error((r && r.error) || "改写失败");
          box.innerHTML = `
            <div class="style-head"><span class="style-tag">${esc(r.style || style)}</span>
              <button type="button" class="ghost" id="styleCopy">复制</button></div>
            <div class="polish-text">${esc(r.text)}</div>
            ${r.note ? `<p class="ver-note">${esc(r.note)}</p>` : ""}`;
          const cp = $("#styleCopy");
          if (cp) {
            cp.addEventListener("click", async () => {
              try {
                await copyText(r.text || "");
                cp.textContent = "已复制";
                setTimeout(() => { cp.textContent = "复制"; }, 1400);
              } catch (e) { /* ignore */ }
            });
          }
        } catch (e) {
          box.innerHTML = `<div class="style-err">改写失败：${esc(e.message)}，请再试一次。</div>`;
        } finally {
          $$("#polishSlot [data-style]").forEach((b) => { b.disabled = false; });
        }
      });
    });

    $$("#polishSlot [data-copy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const v = versions[Number(btn.getAttribute("data-copy"))];
        try {
          await copyText(v.text || "");
          btn.textContent = "已复制";
          setTimeout(() => { btn.textContent = "复制"; }, 1400);
        } catch (e) {
          btn.textContent = "复制失败";
          setTimeout(() => { btn.textContent = "复制"; }, 1400);
        }
      });
    });
  }

  /* ---------------- 背单词 ---------------- */

  function bookIndex(word) {
    return state.book.findIndex((x) => String(x.word).toLowerCase() === String(word).toLowerCase());
  }

  function saveBook() {
    store.set(BOOK_KEY, state.book);
  }

  function updateBookBadge() {
    const b = $("#bookBtn b");
    if (b) b.textContent = String(state.book.length);
    const s = $("#sideWordCount");
    if (s) s.textContent = String(state.book.length);
  }

  function renderWords(list) {
    if (!list || !list.length) {
      $("#wordsSlot").innerHTML = `${secTitle("背单词")}
        <p class="clean neutral">这句里没有可背的词。</p>`;
      return;
    }
    const cards = list.map((w, i) => {
      const saved = bookIndex(w.word) >= 0;
      const meta = [w.pos, w.syllables].filter(Boolean).map((x) => `<span>${esc(x)}</span>`).join("");
      const cols = (w.collocations || []).map((c) => `<span class="col">${esc(c)}</span>`).join("");
      const syns = (w.synonyms || []).map((c) => `<span class="syn">${esc(c)}</span>`).join("");
      return `
        <article class="word-card" data-idx="${i}">
          <div class="w-top">
            <span class="w-word">${esc(w.word)}</span>
            ${w.level ? `<span class="w-level">${esc(w.level)}</span>` : ""}
            <button type="button" class="star ${saved ? "saved" : ""}" data-star="${i}"
              aria-label="${saved ? "已在生词本" : "加入生词本"}">${saved ? "★" : "☆"}</button>
          </div>
          ${meta ? `<div class="w-meta">${meta}</div>` : ""}
          <div class="w-meaning">${esc(w.meaning)}</div>
          ${w.from_original ? `<div class="w-from"><span class="w-from-k">原句</span><span class="w-from-old">${esc(w.from_original)}</span><span class="arrow">→</span><span class="w-from-new">${esc(w.word)}</span></div>` : ""}
          ${w.root ? `<div class="w-row"><span class="w-k">构词</span>${esc(w.root)}</div>` : ""}
          ${cols ? `<div class="w-cols">${cols}</div>` : ""}
          ${w.example ? `<div class="w-example">${esc(w.example)}</div>` : ""}
          ${syns ? `<div class="w-row"><span class="w-k">近义</span>${syns}</div>` : ""}
          ${w.tip ? `<div class="w-tip">${esc(w.tip)}</div>` : ""}
        </article>`;
    }).join("");

    $("#wordsSlot").innerHTML = `
      <div class="words-bar">
        ${secTitle("背单词")}
        <div class="words-tools">
          <button type="button" class="tool-btn" id="quizBtn">自测模式</button>
          <button type="button" class="tool-btn" id="bookBtn">生词本 <b>${state.book.length}</b></button>
        </div>
      </div>
      <div class="words${state.quiz ? " quiz" : ""}" id="wordsGrid">${cards}</div>`;

    const grid = $("#wordsGrid");
    const quizBtn = $("#quizBtn");
    quizBtn.classList.toggle("on", state.quiz);
    quizBtn.textContent = state.quiz ? "退出自测" : "自测模式";

    quizBtn.addEventListener("click", () => {
      state.quiz = !state.quiz;
      grid.classList.toggle("quiz", state.quiz);
      quizBtn.classList.toggle("on", state.quiz);
      quizBtn.textContent = state.quiz ? "退出自测" : "自测模式";
      if (!state.quiz) {
        $$(".word-card.open", grid).forEach((c) => c.classList.remove("open"));
      }
    });

    grid.addEventListener("click", (e) => {
      const star = e.target.closest("[data-star]");
      if (star) {
        e.stopPropagation();
        toggleBook(Number(star.dataset.star), star);
        return;
      }
      if (!state.quiz) return;
      const card = e.target.closest(".word-card");
      if (card) card.classList.toggle("open");
    });

    $("#bookBtn").addEventListener("click", openDrawer);
  }

  function toggleBook(idx, starEl) {
    const w = state.data && state.data.words ? state.data.words[idx] : null;
    if (!w) return;
    const at = bookIndex(w.word);
    if (at >= 0) {
      state.book.splice(at, 1);
    } else {
      state.book.push({
        word: w.word,
        from_original: w.from_original || "",
        syllables: w.syllables || "",
        pos: w.pos || "",
        level: w.level || "",
        meaning: w.meaning || "",
        root: w.root || "",
        collocations: w.collocations || [],
        example: w.example || "",
        synonyms: w.synonyms || [],
        tip: w.tip || "",
      });
    }
    saveBook();
    updateBookBadge();
    if (starEl) {
      const saved = bookIndex(w.word) >= 0;
      starEl.classList.toggle("saved", saved);
      starEl.textContent = saved ? "★" : "☆";
      starEl.setAttribute("aria-label", saved ? "已在生词本" : "加入生词本");
    }
    if (!$("#drawer").hidden) renderBook();
  }

  function renderBook() {
    const box = $("#bookList");
    if (!state.book.length) {
      box.innerHTML = `<p class="book-empty">还没有收藏的单词。点单词卡右上角的星号就能加入，保存在本机浏览器里。</p>`;
      return;
    }
    box.innerHTML = state.book.map((w) => `
      <div class="book-item">
        <div class="bi-main">
          <span class="bi-word">${esc(w.word)}</span>
          ${w.level ? `<span class="bi-level">${esc(w.level)}</span>` : ""}
          <div class="bi-meaning">${esc((w.pos ? w.pos + " " : "") + w.meaning)}</div>
        </div>
        <button type="button" class="link" data-del="${esc(w.word)}">移除</button>
      </div>`).join("");
    $$("#bookList [data-del]").forEach((b) => {
      b.addEventListener("click", () => {
        const at = bookIndex(b.dataset.del);
        if (at >= 0) {
          state.book.splice(at, 1);
          saveBook();
          updateBookBadge();
          renderBook();
          syncStars();
        }
      });
    });
  }

  function syncStars() {
    $$(".word-card [data-star]").forEach((star) => {
      if (!state.data || !state.data.words) return;
      const w = state.data.words[Number(star.dataset.star)];
      if (!w) return;
      const saved = bookIndex(w.word) >= 0;
      star.classList.toggle("saved", saved);
      star.textContent = saved ? "★" : "☆";
    });
  }

  function openDrawer() {
    renderBook();
    $("#drawer").hidden = false;
  }

  function closeDrawer() {
    $("#drawer").hidden = true;
  }

  /* ---------------- 巩固练习 ---------------- */

  function renderQuiz(list) {
    if (!list || !list.length) {
      $("#quizSlot").innerHTML = `${secTitle("巩固练习")}
        <p class="clean neutral">这次没生成练习，可以再分析一次。</p>`;
      return;
    }
    const keys = ["A", "B", "C", "D"];
    const items = list.map((q, qi) => {
      const opts = q.options.map((o, oi) => `
        <button type="button" class="q-opt" data-q="${qi}" data-o="${oi}">
          <span class="q-key">${keys[oi]}</span><span class="q-opt-text">${esc(o)}</span>
        </button>`).join("");
      return `
        <div class="q-item" data-q="${qi}">
          <div class="q-head">
            <span class="q-no">${qi + 1}</span>
            <span class="q-point">${esc(q.point || "练习")}</span>
          </div>
          <p class="q-text">${esc(q.question)}</p>
          <div class="q-opts">${opts}</div>
          <div class="q-res" hidden></div>
        </div>`;
    }).join("");
    $("#quizSlot").innerHTML = `${secTitle("巩固练习")}<div class="quiz-list">${items}</div>`;

    $$("#quizSlot .q-opt").forEach((btn) => {
      btn.addEventListener("click", () => {
        const qi = Number(btn.dataset.q);
        const oi = Number(btn.dataset.o);
        const q = list[qi];
        if (!q) return;
        const box = btn.closest(".q-item");
        if (box.dataset.done === "1") return;
        box.dataset.done = "1";
        const res = box.querySelector(".q-res");
        const correct = oi === q.answer;
        $$(".q-opt", box).forEach((b) => {
          const bo = Number(b.dataset.o);
          b.disabled = true;
          if (bo === q.answer) b.classList.add("right");
          if (bo === oi && !correct) b.classList.add("wrong");
        });
        res.hidden = false;
        res.classList.add(correct ? "ok" : "no");
        res.innerHTML = `<b>${correct ? "答对了" : "答错了，正确答案是 " + keys[q.answer]}</b>
          ${q.explanation ? `<span>${esc(q.explanation)}</span>` : ""}`;
      });
    });
  }

  /* ---------------- 改写练习 ---------------- */

  function renderPractice(d) {
    const vs = d.versions || [];
    const ref = vs[vs.length - 1] || {};
    const refText = ref.text || d.corrected_text || d.input || "";
    $("#practiceSlot").innerHTML = `
      ${secTitle("轮到你改写")}
      <p class="pr-lead"><span class="pr-ref-lab">参考</span>${esc(refText)}</p>
      <textarea id="practiceInput" class="pr-input" rows="3" maxlength="800" spellcheck="false"
        placeholder="用你自己的话改写这句话，尽量保留原意……"></textarea>
      <div class="pr-row">
        <span class="pr-hint">Ctrl + Enter 快速提交</span>
        <button type="button" class="go" id="practiceBtn"><span>提交点评</span></button>
      </div>
      <div id="practiceResult" hidden></div>`;

    const btn = $("#practiceBtn");
    const ta = $("#practiceInput");
    const box = $("#practiceResult");

    async function submit() {
      const student = ta.value.trim();
      if (!student) { ta.focus(); notice("先写下你的改写。"); return; }
      if (btn.disabled) return;
      notice("");
      btn.disabled = true;
      btn.querySelector("span").textContent = "点评中…";
      box.hidden = false;
      box.innerHTML = `<div class="style-loading">正在对比你的改写…</div>`;
      try {
        const res = await fetch("/api/revise", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ original: d.input || "", reference: refText, student }),
        });
        let r = null;
        try { r = await res.json(); } catch (e) { r = null; }
        if (!res.ok || !r || r.error) throw new Error((r && r.error) || "点评失败");
        const goods = (r.strengths || []).map((x) => `<span class="pr-good">${esc(x)}</span>`).join("");
        const issues = (r.issues || []).map((it) => `
          <div class="pr-issue">
            <div class="pr-line">
              <span class="wrong">${esc(it.wrong)}</span>
              <span class="arrow">→</span>
              <span class="fix">${esc(it.fix)}</span>
            </div>
            ${it.why ? `<p class="why">${esc(it.why)}</p>` : ""}
          </div>`).join("");
        box.innerHTML = `
          <div class="pr-result-top">
            <div class="pr-score"><b>${Number(r.score) || 0}</b><span>改写得分</span></div>
            <div class="pr-main">
              <p class="pr-verdict">${esc(r.verdict)}</p>
              ${goods ? `<div class="pr-goods">${goods}</div>` : ""}
            </div>
          </div>
          ${issues ? `<div class="pr-issues">${issues}</div>` : `<div class="clean" style="margin-top:14px">没有发现明显问题，这句写得干净。</div>`}
          <div class="pr-improved">
            <div class="pr-improved-head">
              <span>再优化一版</span>
              <button type="button" class="ghost" id="prCopy">复制</button>
            </div>
            <div class="polish-text">${esc(r.improved || "")}</div>
          </div>`;
        const cp = $("#prCopy");
        if (cp) {
          cp.addEventListener("click", async () => {
            try {
              await copyText(r.improved || "");
              cp.textContent = "已复制";
              setTimeout(() => { cp.textContent = "复制"; }, 1400);
            } catch (e) { /* ignore */ }
          });
        }
      } catch (e) {
        box.innerHTML = `<div class="style-err">点评失败：${esc(e.message)}，请再试一次。</div>`;
      } finally {
        btn.disabled = false;
        btn.querySelector("span").textContent = "提交点评";
      }
    }

    btn.addEventListener("click", submit);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        submit();
      }
    });
  }

  /* ---------------- 继续问老师 ---------------- */

  function chatContext() {
    const d = state.data || {};
    return {
      input: d.input || "",
      corrected_text: d.corrected_text || "",
      versions: d.versions || [],
      errors: d.errors || [],
      words: d.words || [],
    };
  }

  function addBubble(role, text) {
    const log = $("#chatLog");
    if (!log) return;
    const div = document.createElement("div");
    div.className = "msg " + (role === "user" ? "me" : "ai");
    div.innerHTML = `<div class="bubble">${esc(text).replace(/\n/g, "<br>")}</div>`;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
  }

  function renderChat() {
    state.chat = [];
    const quick = ["为什么这样改更地道？", "这些新词怎么用？", "再给我两个例句", "帮我用这些词写一句"];
    $("#chatSlot").innerHTML = `
      ${secTitle("继续问老师")}
      <div class="quick-row">
        ${quick.map((q) => `<button type="button" class="quick" data-q="${esc(q)}">${esc(q)}</button>`).join("")}
      </div>
      <div class="chat-log" id="chatLog">
        <div class="msg ai"><div class="bubble">句子看完了，还有哪里不明白？可以直接问我：为什么这样改、某个词怎么用、再要几个例句都行。</div></div>
      </div>
      <form class="chat-form" id="chatForm" autocomplete="off">
        <input id="chatInput" type="text" maxlength="300" placeholder="继续问老师……" />
        <button type="submit" class="go" id="chatSend"><span>发送</span></button>
      </form>`;

    const form = $("#chatForm");
    const input = $("#chatInput");
    const sendBtn = $("#chatSend");
    let busy = false;

    async function send(question) {
      const q = String(question || "").trim();
      if (!q || busy) return;
      busy = true;
      input.value = "";
      input.disabled = true;
      sendBtn.disabled = true;
      $$("#chatSlot .quick").forEach((b) => { b.disabled = true; });
      state.chat.push({ role: "user", content: q });
      addBubble("user", q);
      const log = $("#chatLog");
      const typing = document.createElement("div");
      typing.className = "msg ai";
      typing.innerHTML = `<div class="bubble typing">正在想…</div>`;
      log.appendChild(typing);
      log.scrollTop = log.scrollHeight;
      try {
        const res = await fetch("/api/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            context: chatContext(),
            question: q,
            history: state.chat.slice(0, -1),
          }),
        });
        let r = null;
        try { r = await res.json(); } catch (e) { r = null; }
        if (!res.ok || !r || r.error) throw new Error((r && r.error) || "回答失败");
        typing.remove();
        state.chat.push({ role: "assistant", content: r.answer });
        addBubble("assistant", r.answer);
      } catch (e) {
        typing.remove();
        addBubble("assistant", "回答失败：" + e.message + "。可以再问一次。");
      } finally {
        busy = false;
        input.disabled = false;
        sendBtn.disabled = false;
        $$("#chatSlot .quick").forEach((b) => { b.disabled = false; });
        input.focus();
      }
    }

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      send(input.value);
    });
    $$("#chatSlot .quick").forEach((b) => {
      b.addEventListener("click", () => send(b.getAttribute("data-q")));
    });
  }

  /* ---------------- 通用选择题渲染 ---------------- */

  function quizHTML(list, emptyText) {
    if (!list || !list.length) {
      return `<p class="clean neutral">${esc(emptyText || "这次没生成练习，可以再试一次。")}</p>`;
    }
    const keys = ["A", "B", "C", "D"];
    const items = list.map((q, qi) => {
      const opts = q.options.map((o, oi) => `
        <button type="button" class="q-opt" data-q="${qi}" data-o="${oi}">
          <span class="q-key">${keys[oi]}</span><span class="q-opt-text">${esc(o)}</span>
        </button>`).join("");
      return `
        <div class="q-item" data-q="${qi}">
          <div class="q-head">
            <span class="q-no">${qi + 1}</span>
            <span class="q-point">${esc(q.point || "练习")}</span>
          </div>
          <p class="q-text">${esc(q.question)}</p>
          <div class="q-opts">${opts}</div>
          <div class="q-res" hidden></div>
        </div>`;
    }).join("");
    return `<div class="quiz-list">${items}</div>`;
  }

  function bindQuizOptions(root, list) {
    const keys = ["A", "B", "C", "D"];
    root.querySelectorAll(".q-opt").forEach((btn) => {
      btn.addEventListener("click", () => {
        const qi = Number(btn.dataset.q);
        const oi = Number(btn.dataset.o);
        const q = list[qi];
        if (!q) return;
        const box = btn.closest(".q-item");
        if (box.dataset.done === "1") return;
        box.dataset.done = "1";
        const res = box.querySelector(".q-res");
        const correct = oi === q.answer;
        box.querySelectorAll(".q-opt").forEach((b) => {
          const bo = Number(b.dataset.o);
          b.disabled = true;
          if (bo === q.answer) b.classList.add("right");
          if (bo === oi && !correct) b.classList.add("wrong");
        });
        res.hidden = false;
        res.classList.add(correct ? "ok" : "no");
        res.innerHTML = `<b>${correct ? "答对了" : "答错了，正确答案是 " + keys[q.answer]}</b>
          ${q.explanation ? `<span>${esc(q.explanation)}</span>` : ""}`;
      });
    });
  }

  /* ---------------- 生词库 ---------------- */

  function bankCardHTML(w, i) {
    const meta = [w.pos, w.syllables].filter(Boolean)
      .map((x) => `<span>${esc(x)}</span>`).join("");
    const cols = (Array.isArray(w.collocations) ? w.collocations : [])
      .map((c) => `<span class="col">${esc(c)}</span>`).join("");
    const syns = (Array.isArray(w.synonyms) ? w.synonyms : [])
      .map((c) => `<span class="syn">${esc(c)}</span>`).join("");
    return `
      <article class="word-card" data-idx="${i}">
        <div class="w-top">
          <span class="w-word">${esc(w.word)}</span>
          ${w.level ? `<span class="w-level">${esc(w.level)}</span>` : ""}
          <button type="button" class="star saved" data-rm="${i}" aria-label="从生词库移除">★</button>
        </div>
        ${meta ? `<div class="w-meta">${meta}</div>` : ""}
        <div class="w-meaning">${esc(w.meaning || "")}</div>
        ${w.from_original ? `<div class="w-from"><span class="w-from-k">原句</span><span class="w-from-old">${esc(w.from_original)}</span><span class="arrow">→</span><span class="w-from-new">${esc(w.word)}</span></div>` : ""}
        ${w.root ? `<div class="w-row"><span class="w-k">构词</span>${esc(w.root)}</div>` : ""}
        ${cols ? `<div class="w-cols">${cols}</div>` : ""}
        ${w.example ? `<div class="w-example">${esc(w.example)}</div>` : ""}
        ${syns ? `<div class="w-row"><span class="w-k">近义</span>${syns}</div>` : ""}
        ${w.tip ? `<div class="w-tip">${esc(w.tip)}</div>` : ""}
      </article>`;
  }

  function renderWordBank() {
    const box = $("#wordBank");
    if (!box) return;
    updateBookBadge();
    if (!state.book.length) {
      box.innerHTML = `
        <div class="panel bank-empty">
          <h2>生词库还是空的</h2>
          <p>去「写作诊断」分析句子，点词卡右上角的星标就能把词收进这里。收进来后可以隐藏释义复习，也可以让 AI 抽查。</p>
          <button type="button" class="go" id="goWrite"><span>去做写作诊断</span></button>
        </div>`;
      $("#goWrite").addEventListener("click", () => switchView("write"));
      return;
    }
    const levels = Array.from(new Set(state.book.map((w) => w.level).filter(Boolean)));
    const withFrom = state.book.filter((w) => w.from_original).length;
    box.innerHTML = `
      <div class="bank-head">
        <div class="bank-stats">
          <div class="bank-stat"><b>${state.book.length}</b><span>收藏单词</span></div>
          <div class="bank-stat"><b>${levels.length}</b><span>词汇等级</span></div>
          <div class="bank-stat"><b>${withFrom}</b><span>带原句对照</span></div>
        </div>
        <div class="bank-tools">
          <input id="bankSearch" class="bank-search" type="text" placeholder="搜索生词…" />
          <button type="button" class="tool-btn" id="bankBlur">隐藏释义复习</button>
          <button type="button" class="tool-btn" id="bankQuizBtn">AI 抽查 3 题</button>
        </div>
      </div>
      <div id="bankQuizBox" class="panel bank-quiz-panel" hidden></div>
      <div class="words" id="bankGrid"></div>`;

    const grid = $("#bankGrid");
    let blur = false;
    let keyword = "";

    const draw = () => {
      const kw = keyword.trim().toLowerCase();
      const list = state.book
        .map((w, i) => ({ w, i }))
        .filter(({ w }) => !kw
          || String(w.word || "").toLowerCase().includes(kw)
          || String(w.meaning || "").toLowerCase().includes(kw));
      if (!list.length) {
        grid.innerHTML = `<p class="clean neutral">没有匹配“${esc(keyword)}”的生词。</p>`;
        return;
      }
      grid.innerHTML = list.map(({ w, i }) => bankCardHTML(w, i)).join("");
      grid.classList.toggle("quiz", blur);
    };
    draw();

    grid.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-rm]");
      if (rm) {
        e.stopPropagation();
        const i = Number(rm.dataset.rm);
        state.book.splice(i, 1);
        saveBook();
        updateBookBadge();
        syncStars();
        renderWordBank();
        return;
      }
      if (!blur) return;
      const card = e.target.closest(".word-card");
      if (card) card.classList.toggle("open");
    });

    $("#bankSearch").addEventListener("input", (e) => {
      keyword = e.target.value;
      draw();
    });

    const blurBtn = $("#bankBlur");
    blurBtn.addEventListener("click", () => {
      blur = !blur;
      blurBtn.classList.toggle("on", blur);
      blurBtn.textContent = blur ? "退出复习模式" : "隐藏释义复习";
      draw();
    });

    $("#bankQuizBtn").addEventListener("click", async () => {
      const qbox = $("#bankQuizBox");
      const btn = $("#bankQuizBtn");
      if (btn.disabled) return;
      btn.disabled = true;
      btn.textContent = "出题中…";
      qbox.hidden = false;
      qbox.innerHTML = `<div class="sec-title"><h2>生词抽查</h2></div><div class="style-loading">正在用你的生词出题…</div>`;
      try {
        const res = await fetch("/api/word-quiz", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ words: state.book.map((w) => w.word).slice(0, 14) }),
        });
        let r = null;
        try { r = await res.json(); } catch (e) { r = null; }
        if (!res.ok || !r || r.error) throw new Error((r && r.error) || "出题失败");
        qbox.innerHTML = `<div class="sec-title"><h2>生词抽查</h2></div>${quizHTML(r.quiz || [], "这次没出成题，可以再试一次。")}`;
        bindQuizOptions(qbox, r.quiz || []);
        qbox.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (e) {
        qbox.innerHTML = `<div class="sec-title"><h2>生词抽查</h2></div><div class="style-err">出题失败：${esc(e.message)}，请再试一次。</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "AI 抽查 3 题";
      }
    });
  }

  /* ---------------- 语法课堂 ---------------- */

  const grammarState = { topics: null };

  async function loadGrammarTopics() {
    if (grammarState.topics) return grammarState.topics;
    const res = await fetch("/api/grammar");
    const d = await res.json();
    grammarState.topics = (d && d.topics) || [];
    return grammarState.topics;
  }

  function renderGrammarHome() {
    const root = $("#grammarRoot");
    if (!root) return;
    root.innerHTML = `
      <h1 class="title">语法课堂</h1>
      <p class="page-lead">按知识点系统学：一句话规则、核心用法、常见错误对比和例句；学完可以直接让 AI 出题练。</p>
      <div id="topicGrid" class="topic-grid"><div class="style-loading">正在加载知识点…</div></div>`;
    loadGrammarTopics().then((topics) => {
      const grid = $("#topicGrid");
      if (!grid) return;
      if (!topics.length) {
        grid.innerHTML = `<p class="clean neutral">暂时没有加载到知识点。</p>`;
        return;
      }
      grid.classList.add("topic-grid");
      grid.innerHTML = topics.map((t, i) => `
        <button type="button" class="topic-card" data-topic="${esc(t.id)}">
          <div class="topic-top">
            <span class="topic-tag">${esc(t.tag || "语法")}</span>
            <span class="topic-idx">${String(i + 1).padStart(2, "0")}</span>
          </div>
          <h3>${esc(t.title)}</h3>
          <div class="topic-en">${esc(t.en || "")}</div>
          <p class="topic-rule">${esc(t.rule || "")}</p>
          <span class="topic-cta">进入学习 →</span>
        </button>`).join("");
      grid.querySelectorAll(".topic-card").forEach((card) => {
        card.addEventListener("click", () => renderLesson(card.dataset.topic));
      });
    }).catch(() => {
      const grid = $("#topicGrid");
      if (grid) grid.innerHTML = `<p class="clean neutral">知识点加载失败，请刷新页面重试。</p>`;
    });
  }

  function renderLesson(id) {
    const root = $("#grammarRoot");
    const t = (grammarState.topics || []).find((x) => x.id === id);
    if (!root || !t) return;
    root.innerHTML = `
      <button type="button" class="back-btn" id="grammarBack">← 全部知识点</button>
      <div class="lesson-head">
        <span class="topic-tag">${esc(t.tag || "语法")}</span>
        <h1 class="title lesson-title">${esc(t.title)}</h1>
        <div class="lesson-en">${esc(t.en || "")}</div>
      </div>
      <section class="panel lesson-rule">
        <span class="lesson-lab">一句话规则</span>
        <p>${esc(t.rule || "")}</p>
      </section>
      <section class="panel">
        <div class="sec-title"><h2>核心用法</h2></div>
        <ul class="lesson-points">${(t.points || []).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>
      </section>
      <section class="panel">
        <div class="sec-title"><h2>常见错误对比</h2></div>
        ${(t.mistakes || []).map((m) => `
          <div class="lesson-mistake">
            <div class="lesson-line">
              <span class="wrong">${esc(m.wrong)}</span>
              <span class="arrow">→</span>
              <span class="fix">${esc(m.right)}</span>
            </div>
            <p class="why">${esc(m.why)}</p>
          </div>`).join("")}
      </section>
      <section class="panel">
        <div class="sec-title"><h2>例句</h2></div>
        ${(t.examples || []).map((ex) => `
          <div class="lesson-ex">
            <div class="lesson-ex-en">${esc(ex.en)}</div>
            <div class="lesson-ex-zh">${esc(ex.zh)}</div>
          </div>`).join("")}
      </section>
      <section class="panel">
        <div class="sec-title"><h2>练一练</h2><button type="button" class="ghost" id="lessonQuizBtn" style="margin-left:auto">AI 出 3 道题</button></div>
        <div id="lessonQuizBox"><p class="clean neutral">学完点右上角，让 AI 针对这个知识点出 3 道选择题。</p></div>
      </section>`;
    $("#grammarBack").addEventListener("click", renderGrammarHome);
    $("#lessonQuizBtn").addEventListener("click", async () => {
      const qbox = $("#lessonQuizBox");
      const btn = $("#lessonQuizBtn");
      if (btn.disabled) return;
      btn.disabled = true;
      btn.textContent = "出题中…";
      qbox.innerHTML = `<div class="style-loading">正在针对「${esc(t.title)}」出题…</div>`;
      try {
        const res = await fetch("/api/grammar-quiz", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ topic: t.id }),
        });
        let r = null;
        try { r = await res.json(); } catch (e) { r = null; }
        if (!res.ok || !r || r.error) throw new Error((r && r.error) || "出题失败");
        qbox.innerHTML = quizHTML(r.quiz || [], "这次没出成题，可以再点一次。");
        bindQuizOptions(qbox, r.quiz || []);
      } catch (e) {
        qbox.innerHTML = `<div class="style-err">出题失败：${esc(e.message)}，请再试一次。</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "AI 出 3 道题";
      }
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /* ---------------- 视图切换 ---------------- */

  const VIEWS = ["write", "words", "grammar"];

  function switchView(name) {
    if (!VIEWS.includes(name)) name = "write";
    VIEWS.forEach((v) => {
      const el = $("#view-" + v);
      if (el) el.hidden = v !== name;
    });
    $$(".nav-item").forEach((b) => b.classList.toggle("on", b.dataset.view === name));
    if (name === "words") renderWordBank();
    if (name === "grammar") renderGrammarHome();
    window.scrollTo({ top: 0 });
  }

  /* ---------------- 分析主流程 ---------------- */

  function setLoading(on) {
    $("#loading").hidden = !on;
    $("#go").disabled = on;
    $("#go").querySelector("span").textContent = on ? "分析中…" : "开始分析";
  }

  async function analyze() {
    if (state.running) return;
    const ta = $("#input");
    const text = ta.value.trim();
    if (!text) {
      notice("先输入一个句子或一小段话。");
      ta.focus();
      return;
    }
    state.running = true;
    notice("");
    $("#result").hidden = true;
    setLoading(true);

    try {
      const res = await fetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      let d = null;
      try { d = await res.json(); } catch (e) { d = null; }
      if (!res.ok || !d || d.error) {
        throw new Error((d && d.error) || "服务没有返回有效结果");
      }
      state.data = d;
      renderOverview(d.overall, d.style || {});
      renderSentiment(d.sentiment || { label: "中性", intensity: 1, tones: [], comment: "", cues: [] });
      renderGrammar(d.errors || []);
      renderPolish(d);
      renderPractice(d);
      renderWords(d.words || []);
      renderQuiz(d.quiz || []);
      renderChat();
      $("#result").hidden = false;
      if (d.warning) notice(d.warning);
      if (d.truncated) notice("输入太长，只分析了前 1200 个字符。");
      $("#result").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      notice("分析失败：" + e.message + "。请稍后再试。");
    } finally {
      state.running = false;
      setLoading(false);
    }
  }

  /* ---------------- events & init ---------------- */

  $("#form").addEventListener("submit", (e) => {
    e.preventDefault();
    analyze();
  });

  $("#input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      analyze();
    }
  });

  $("#drawerClose").addEventListener("click", closeDrawer);
  $$("#drawer [data-close]").forEach((el) => el.addEventListener("click", closeDrawer));
  $("#bookClear").addEventListener("click", () => {
    if (!state.book.length) return;
    if (!window.confirm("清空生词本里的全部单词？")) return;
    state.book = [];
    saveBook();
    updateBookBadge();
    renderBook();
    syncStars();
    if (!$("#view-words").hidden) renderWordBank();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#drawer").hidden) closeDrawer();
  });

  $$(".nav-item").forEach((b) => {
    b.addEventListener("click", () => {
      const name = b.dataset.view;
      if (location.hash !== "#" + name) location.hash = name;
      switchView(name);
    });
  });
  $("[data-nav]").addEventListener("click", (e) => {
    e.preventDefault();
    if (location.hash !== "#write") location.hash = "write";
    switchView("write");
  });
  window.addEventListener("hashchange", () => {
    const h = location.hash.replace("#", "");
    if (VIEWS.includes(h)) switchView(h);
  });

  updateBookBadge();
  const initView = location.hash.replace("#", "");
  if (VIEWS.includes(initView) && initView !== "write") switchView(initView);

  checkHealth();
})();
