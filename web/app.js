// 복습 도우미 화면. 빌드 없이 그대로 제공한다.
// 모델이 쓴 글과 근거 글은 반드시 textContent 로 넣는다(innerHTML 금지).

const TOKEN_KEY = "review_token";
const state = { token: localStorage.getItem(TOKEN_KEY), threadId: null, busy: false };
const $ = (id) => document.getElementById(id);

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

// ---------- 답 글 그리기 ----------
// 모델이 쓴 마크다운 가운데 제목, 목록, 굵게, 코드만 DOM 노드로 그린다. HTML 로 해석하지 않는다.

function appendInline(parent, text) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[근거\s*\d+\])/g);
  for (const part of parts) {
    if (!part) continue;
    const cite = part.match(/^\[근거\s*(\d+)\]$/);
    if (cite) {
      parent.append(el("span", "cite", `근거 ${cite[1]}`));
    } else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      parent.append(el("strong", "", part.slice(2, -2)));
    } else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      parent.append(el("code", "", part.slice(1, -1)));
    } else {
      parent.append(document.createTextNode(part));
    }
  }
}

function renderRich(container, text) {
  container.replaceChildren();
  let list = null;
  let para = null;
  let pre = null;
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    if (/^\s*```/.test(line)) {  // 코드 블록의 시작과 끝
      list = para = null;
      pre = pre ? null : container.appendChild(el("pre"));
      continue;
    }
    if (pre) {
      pre.append(document.createTextNode((pre.textContent ? "\n" : "") + raw));
      continue;
    }
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (heading) {
      list = para = null;
      appendInline(container.appendChild(el("h3")), heading[1]);
    } else if (bullet || numbered) {
      para = null;
      const tag = numbered ? "OL" : "UL";
      if (!list || list.tagName !== tag) list = container.appendChild(el(tag.toLowerCase()));
      appendInline(list.appendChild(el("li")), (bullet || numbered)[1]);
    } else if (!line.trim()) {
      para = null;  // 빈 줄 뒤에도 번호 목록은 이어 간다
      if (list && list.tagName === "UL") list = null;
    } else {
      list = null;
      if (!para) para = container.appendChild(el("p"));
      else para.append(document.createElement("br"));
      appendInline(para, line);
    }
  }
}

// 답을 만드는 동안 보여 주는 움직이는 표시
function thinking(label) {
  const box = el("div", "thinking");
  box.setAttribute("role", "status");
  const dots = el("span", "dots");
  dots.append(el("i"), el("i"), el("i"));
  box.append(dots, el("span", "label", label));
  return box;
}

// ---------- API ----------

class AuthError extends Error {}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    logout();
    throw new AuthError("로그인이 필요합니다.");
  }
  return res;
}

async function apiJson(path, options) {
  const res = await api(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "요청을 처리하지 못했습니다.");
  return data;
}

// ---------- 로그인 ----------

function login() {
  $("login-msg").textContent = "";
  const popup = window.open("/auth/github/login", "review-login", "width=520,height=680");
  if (!popup) {
    $("login-msg").textContent = "팝업이 차단되었습니다. 브라우저에서 팝업을 허용한 뒤 다시 눌러 주세요.";
  }
}

window.addEventListener("message", (event) => {
  // 같은 출처의 로그인 팝업이 보낸 것만 받는다
  if (event.origin !== location.origin) return;
  if (!event.data || event.data.type !== "review-auth" || typeof event.data.token !== "string") return;
  state.token = event.data.token;
  localStorage.setItem(TOKEN_KEY, state.token);
  start();
});

function logout() {
  state.token = null;
  state.threadId = null;
  localStorage.removeItem(TOKEN_KEY);
  showLogin();
}

function showLogin() {
  $("app-view").hidden = true;
  $("login-view").hidden = false;
}

// ---------- 대화 목록 ----------

async function loadConversations() {
  const list = await apiJson("/api/conversations");
  const nav = $("conversations");
  nav.replaceChildren();
  for (const c of list) {
    const b = el("button", "", c.title || "새 대화");
    b.setAttribute("aria-current", String(c.thread_id === state.threadId));
    b.addEventListener("click", () => openConversation(c.thread_id));
    nav.append(b);
  }
  return list;
}

async function openConversation(threadId) {
  state.threadId = threadId;
  $("sidebar").classList.remove("open");
  showTab("chat");
  clearQuiz();
  const messages = await apiJson(`/api/conversations/${threadId}/messages`);
  const box = $("messages");
  box.replaceChildren();
  if (!messages.length) box.append(emptyHint());
  let canQuiz = false;
  for (const m of messages) {
    renderMessage(m);
    if (m.role === "assistant" && m.sources && (m.sources.cited || []).length) canQuiz = true;
  }
  if (canQuiz) showQuizStart();
  scrollDown();
  loadConversations().catch(() => {});
}

function newConversation() {
  // 대화는 첫 질문을 보낼 때 만든다. 여기서 만들면 빈 대화가 목록에 쌓인다.
  state.threadId = null;
  $("sidebar").classList.remove("open");
  showTab("chat");
  clearQuiz();
  $("messages").replaceChildren(emptyHint());
  for (const b of $("conversations").children) b.setAttribute("aria-current", "false");
  $("question").focus();
}

function emptyHint() {
  return el("div", "empty", "강의 내용을 질문해 보세요.\n예: 10일차에 배운 내용 뭐였지? · RAG 성능 확인 지표 알려 줘");
}

// ---------- 메시지 ----------

function renderMessage(msg) {
  const box = $("messages");
  box.querySelector(".empty")?.remove();
  const wrap = el("div", `msg ${msg.role}`);
  if (msg.role === "assistant" && msg.route === "web") {
    wrap.append(el("div", "tag", "웹 검색으로 보완한 답"));
  }
  const bubble = el("div", "bubble");
  if (msg.role === "assistant") renderRich(bubble, msg.content || "");
  else bubble.textContent = msg.content || "";
  wrap.append(bubble);
  if (msg.sources) wrap.append(renderSources(msg.sources));
  box.append(wrap);
  return { wrap, bubble };
}

function renderSources(sources) {
  const frag = document.createDocumentFragment();
  const cited = sources.cited || [];
  const web = sources.web || [];
  if (!cited.length && !web.length) return frag;
  const details = el("details", "sources");
  details.append(el("summary", "", `근거 보기 (${cited.length + web.length})`));
  for (const c of cited) {
    const item = el("div", "source");
    const day = c.day !== null && c.day !== undefined ? `${c.day}일차 · ` : "";
    item.append(el("div", "where", `[근거 ${c.n}] ${day}${c.title} · ${c.page}쪽`));
    item.append(el("div", "excerpt", c.excerpt || ""));
    details.append(item);
  }
  for (const w of web) {
    const item = el("div", "source web");
    const a = el("a", "", w.title || w.url);
    // http(s) 주소만 링크로 만든다
    if (/^https?:\/\//i.test(w.url || "")) {
      a.href = w.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
    }
    item.append(el("div", "where", "웹 · "), a);
    details.append(item);
  }
  frag.append(details);
  return frag;
}

function scrollDown() {
  const box = $("messages");
  box.scrollTop = box.scrollHeight;
}

// ---------- 질문 보내기 (SSE) ----------

async function* readEvents(res) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let name = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      try {
        yield { name, data: data ? JSON.parse(data) : {} };
      } catch {
        // 깨진 이벤트는 건너뛴다
      }
    }
  }
}

async function sendQuestion(text) {
  if (state.busy) return;
  if (!state.threadId) {
    const { thread_id } = await apiJson("/api/conversations", { method: "POST" });
    state.threadId = thread_id;
    $("messages").replaceChildren();
  }
  state.busy = true;
  $("send").disabled = true;
  clearQuiz();
  renderMessage({ role: "user", content: text });
  const { wrap, bubble } = renderMessage({ role: "assistant", content: "" });
  bubble.replaceChildren(thinking("질문을 살펴보는 중…"));
  let started = false;
  let answer = "";
  scrollDown();

  try {
    const res = await api(`/api/conversations/${state.threadId}/messages`, {
      method: "POST",
      body: JSON.stringify({ content: text }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || "요청을 처리하지 못했습니다.");
    }
    for await (const { name, data } of readEvents(res)) {
      if (name === "route") {
        if (data.route === "web") {
          if (!wrap.querySelector(".tag")) wrap.prepend(el("div", "tag", "웹 검색으로 보완한 답"));
        } else if (!started && data.route !== "other") {
          bubble.replaceChildren(thinking("강의자료를 찾는 중…"));
        }
      } else if (name === "reset") {
        answer = "";
        bubble.classList.remove("streaming");
        bubble.replaceChildren(thinking("답을 다시 확인하는 중…"));
        started = true;
      } else if (name === "stage" && data.stage === "web") {
        // 먼저 쓴 답은 남겨 두고, 그 아래에 보완 중이라는 표시를 붙인다
        bubble.classList.remove("streaming");
        if (answer) renderRich(bubble, answer);
        else bubble.replaceChildren();
        bubble.append(thinking("강의자료에 없는 부분을 웹에서 찾는 중…"));
        scrollDown();
      } else if (name === "token") {
        started = true;
        answer += data.text;
        renderRich(bubble, answer);
        bubble.classList.add("streaming");
        scrollDown();
      } else if (name === "sources") {
        wrap.append(renderSources(data));
      } else if (name === "done") {
        // 진행 표시가 답 아래에 남아 있으면 지운다
        if (answer && bubble.querySelector(".thinking")) renderRich(bubble, answer);
        if (data.can_quiz) showQuizStart();
      } else if (name === "error") {
        wrap.classList.add("error");
        bubble.textContent = data.message;
      }
    }
  } catch (err) {
    if (!(err instanceof AuthError)) {
      wrap.classList.add("error");
      bubble.textContent = err.message || "답변을 받지 못했습니다. 잠시 뒤 다시 시도해 주세요.";
    }
  } finally {
    bubble.classList.remove("streaming");
    state.busy = false;
    $("send").disabled = false;
    scrollDown();
    if (state.token) loadConversations().catch(() => {});
  }
}

// ---------- 퀴즈 ----------

function clearQuiz() {
  $("quiz-area").replaceChildren();
}

function showQuizStart() {
  const area = $("quiz-area");
  if (area.querySelector(".quiz, .quiz-start")) return;
  const b = el("button", "quiz-start", "이 대화로 문제 풀기");
  b.addEventListener("click", startQuiz);
  area.replaceChildren(b);
}

async function startQuiz() {
  const area = $("quiz-area");
  area.replaceChildren(el("p", "hint", "문제를 만드는 중…"));
  try {
    const quiz = await apiJson(`/api/conversations/${state.threadId}/quiz`, { method: "POST" });
    renderQuiz(quiz);
  } catch (err) {
    if (err instanceof AuthError) return;
    area.replaceChildren(el("p", "notice", err.message));
    showQuizRetry();
  }
}

function showQuizRetry() {
  const b = el("button", "quiz-start", "다시 시도");
  b.addEventListener("click", startQuiz);
  $("quiz-area").append(b);
}

function renderQuiz(quiz) {
  const form = el("form", "quiz");
  form.append(el("h2", "", `문제 ${quiz.questions.length}개`));
  for (const q of quiz.questions) {
    const field = el("fieldset");
    field.dataset.id = q.id;
    field.append(el("legend", "", `${q.seq}. ${q.question}`));
    if (q.kind === "choice") {
      for (const choice of q.choices) {
        const label = el("label");
        const input = el("input");
        input.type = "radio";
        input.name = `q-${q.id}`;
        input.value = choice;
        label.append(input, document.createTextNode(` ${choice}`));
        field.append(label);
      }
    } else {
      const input = el("input");
      input.type = "text";
      input.name = `q-${q.id}`;
      input.maxLength = 200;
      input.setAttribute("aria-label", "답");
      field.append(input);
    }
    form.append(field);
  }
  const submit = el("button", "primary", "제출");
  submit.type = "submit";
  form.append(submit);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const answers = {};
    for (const q of quiz.questions) {
      const data = new FormData(form).get(`q-${q.id}`);
      answers[q.id] = (data || "").toString();
    }
    submit.disabled = true;
    try {
      const result = await apiJson(`/api/quizzes/${quiz.quiz_id}/submit`, {
        method: "POST",
        body: JSON.stringify({ answers }),
      });
      showQuizResult(form, result);
    } catch (err) {
      submit.disabled = false;
      if (!(err instanceof AuthError)) form.append(el("p", "notice", err.message));
    }
  });
  $("quiz-area").replaceChildren(form);
  form.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function showQuizResult(form, result) {
  form.querySelectorAll("input").forEach((i) => (i.disabled = true));
  form.querySelector("button[type=submit]").remove();
  form.querySelector("h2").textContent = `결과: ${result.total}문제 중 ${result.score}문제 정답`;
  for (const r of result.results) {
    const field = form.querySelector(`fieldset[data-id="${CSS.escape(String(r.id))}"]`);
    if (!field) continue;
    const box = el("div", `result ${r.is_correct ? "ok" : "bad"}`);
    box.append(el("div", "verdict", r.is_correct ? "정답" : "오답"));
    box.append(el("div", "", `정답: ${r.answer}`));
    box.append(el("div", "", r.explanation));
    if (r.source) {
      const day = r.source.day !== null && r.source.day !== undefined ? `${r.source.day}일차 · ` : "";
      box.append(el("div", "hint", `근거: ${day}${r.source.title} · ${r.source.page}쪽`));
    }
    field.append(box);
  }
}

async function loadQuizHistory() {
  const box = $("quiz-history");
  box.replaceChildren(el("p", "hint", "불러오는 중…"));
  try {
    const list = await apiJson("/api/quizzes");
    if (!list.length) {
      box.replaceChildren(el("p", "empty", "아직 푼 퀴즈가 없습니다."));
      return;
    }
    const table = el("table");
    const head = el("tr");
    for (const h of ["날짜", "대화", "점수"]) head.append(el("th", "", h));
    table.append(head);
    for (const q of list) {
      const row = el("tr", "quiz-row");
      row.tabIndex = 0;
      row.setAttribute("aria-expanded", "false");
      row.title = "눌러서 문제 보기";
      row.append(el("td", "", new Date(q.created_at).toLocaleString("ko-KR")));
      row.append(el("td", "", q.title || "대화"));
      row.append(el("td", "", q.score === null ? "미제출" : `${q.score} / ${q.total}`));
      const toggle = () => toggleQuizDetail(row, q.quiz_id);
      row.addEventListener("click", toggle);
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); }
      });
      table.append(row);
    }
    box.replaceChildren(table);
  } catch (err) {
    if (!(err instanceof AuthError)) box.replaceChildren(el("p", "notice", err.message));
  }
}

// 퀴즈 기록의 한 줄을 누르면 그 아래에 문제, 내가 쓴 답, 정답과 해설을 펼친다
async function toggleQuizDetail(row, quizId) {
  const next = row.nextElementSibling;
  if (next && next.classList.contains("quiz-detail")) {
    next.remove();
    row.setAttribute("aria-expanded", "false");
    return;
  }
  const detail = el("tr", "quiz-detail");
  const cell = el("td");
  cell.colSpan = 3;
  cell.append(el("p", "hint", "불러오는 중…"));
  detail.append(cell);
  row.after(detail);
  row.setAttribute("aria-expanded", "true");
  try {
    const quiz = await apiJson(`/api/quizzes/${quizId}`);
    cell.replaceChildren();
    if (quiz.score === null) cell.append(el("p", "hint", "아직 제출하지 않은 퀴즈라 정답과 해설은 보이지 않습니다."));
    for (const q of quiz.questions) {
      const item = el("div", "quiz-item");
      item.append(el("div", "q", `${q.seq}. ${q.question}`));
      if (q.kind === "choice" && q.choices.length) {
        const ul = el("ul");
        for (const c of q.choices) ul.append(el("li", c === q.user_answer ? "picked" : "", c));
        item.append(ul);
      }
      if (quiz.score !== null) {
        item.append(el("div", "mine", `내 답: ${q.user_answer || "(답하지 않음)"}`));
        const box = el("div", `result ${q.is_correct ? "ok" : "bad"}`);
        box.append(el("div", "verdict", q.is_correct ? "정답" : "오답"));
        box.append(el("div", "", `정답: ${q.answer}`));
        box.append(el("div", "", q.explanation || ""));
        if (q.source && q.source.title) {
          const day = q.source.day !== null && q.source.day !== undefined ? `${q.source.day}일차 · ` : "";
          box.append(el("div", "hint", `근거: ${day}${q.source.title} · ${q.source.page}쪽`));
        }
        item.append(box);
      }
      cell.append(item);
    }
  } catch (err) {
    if (!(err instanceof AuthError)) cell.replaceChildren(el("p", "notice", err.message));
  }
}

// 사이드바의 구분선을 오른쪽 탭 줄, 입력창의 선과 같은 높이에 맞춘다
function syncSidebarLines() {
  const app = $("app-view");
  const top = document.querySelector(".topbar");
  const ask = $("ask-form");
  const apply = () => {
    const th = top.getBoundingClientRect().height;  // 소수점까지 맞춘다
    const ah = ask.getBoundingClientRect().height;
    if (th) app.style.setProperty("--top-h", `${th}px`);
    if (ah) app.style.setProperty("--ask-h", `${ah}px`);  // 다른 탭에서는 마지막 값을 유지
  };
  new ResizeObserver(apply).observe(top);
  new ResizeObserver(apply).observe(ask);
  apply();
}

// ---------- 화면 전환 ----------

function showTab(name) {
  for (const [tab, panel] of [["chat", "chat-panel"], ["quizzes", "quizzes-panel"], ["admin", "admin-panel"]]) {
    $(panel).hidden = tab !== name;
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
  }
  if (name === "quizzes") loadQuizHistory();
  if (name === "admin") loadMembers();
}

// ---------- 가입자 관리 (관리자만) ----------

async function loadMembers() {
  const box = $("admin-members");
  box.replaceChildren(el("p", "hint", "불러오는 중…"));
  try {
    const list = await apiJson("/api/admin/members");
    const table = el("table");
    const head = el("tr");
    for (const h of ["GitHub 아이디", "등록 방법", "등록일", "상태", ""]) head.append(el("th", "", h));
    table.append(head);
    for (const m of list) {
      const row = el("tr");
      row.append(el("td", "", m.login));
      row.append(el("td", "", m.via === "invite" ? "초대 코드" : "직접 추가"));
      row.append(el("td", "", new Date(m.created_at).toLocaleDateString("ko-KR")));
      row.append(el("td", m.blocked ? "blocked" : "", m.blocked ? "차단됨" : "이용 중"));
      const cell = el("td");
      const b = el("button", "", m.blocked ? "차단 해제" : "차단");
      b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          await apiJson(`/api/admin/members/${encodeURIComponent(m.login)}/${m.blocked ? "unblock" : "block"}`, {
            method: "POST",
          });
          await loadMembers();
        } catch (err) {
          b.disabled = false;
          if (!(err instanceof AuthError)) box.prepend(el("p", "notice", err.message));
        }
      });
      if (m.login !== $("me-login").textContent.toLowerCase()) cell.append(b);
      row.append(cell);
      table.append(row);
    }
    box.replaceChildren(el("p", "hint", `가입자 ${list.length}명. 모르는 아이디는 차단하세요. 차단하면 초대 코드로도 다시 들어올 수 없습니다.`), table);
  } catch (err) {
    if (!(err instanceof AuthError)) box.replaceChildren(el("p", "notice", err.message));
  }
}

async function start() {
  if (!state.token) return showLogin();
  try {
    const me = await apiJson("/api/me");
    $("me-login").textContent = me.login;
    $("tab-admin").hidden = !me.is_admin;
    $("login-view").hidden = true;
    $("app-view").hidden = false;
    if (!state.synced) { syncSidebarLines(); state.synced = true; }
    const list = await loadConversations();
    if (list.length) await openConversation(list[0].thread_id);
    else $("messages").replaceChildren(emptyHint());
  } catch (err) {
    if (!(err instanceof AuthError)) {
      showLogin();
      $("login-msg").textContent = "서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.";
    }
  }
}

$("login-btn").addEventListener("click", login);
$("logout").addEventListener("click", logout);
$("new-chat").addEventListener("click", newConversation);
$("menu").addEventListener("click", () => $("sidebar").classList.toggle("open"));
$("tab-chat").addEventListener("click", () => showTab("chat"));
$("tab-quizzes").addEventListener("click", () => showTab("quizzes"));
$("tab-admin").addEventListener("click", () => showTab("admin"));

$("ask-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("question");
  const text = input.value.trim();
  if (!text || state.busy) return;
  input.value = "";
  input.style.height = "auto";
  sendQuestion(text).catch(() => {});
});

$("question").addEventListener("keydown", (event) => {
  // Enter 로 보내고 Shift+Enter 로 줄을 바꾼다. 한글 조합 중에는 보내지 않는다.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("ask-form").requestSubmit();
  }
});

$("question").addEventListener("input", (event) => {
  event.target.style.height = "auto";
  event.target.style.height = `${Math.min(event.target.scrollHeight, 160)}px`;
});

start();
