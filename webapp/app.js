/* Морской бой — клиент Mini App.
   Клиент только показывает состояние и присылает «намерения» (place / shot / ...);
   все правила, очерёдность хода, таймер и проверки — на сервере. */
(() => {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  const inTelegram = !!(tg && tg.initData);
  try { tg && tg.ready(); tg && tg.expand(); } catch (e) { /* старый клиент */ }

  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const SIZE = 10;
  const FLEET = [4, 3, 3, 2, 2, 2, 1, 1, 1, 1];

  // ------------------------------------------------------------------ утилиты
  function authQuery() {
    if (inTelegram) return "initData=" + encodeURIComponent(tg.initData);
    // Режим разработки (DEV_MODE=1 на сервере): у каждой вкладки свой id, можно играть «самим с собой» в двух вкладках
    let id = params.get("dev_id") || sessionStorage.getItem("dev_id");
    if (!id) id = String(1000 + Math.floor(Math.random() * 9000));
    sessionStorage.setItem("dev_id", id);
    const name = params.get("dev_name") || ("Игрок " + id);
    return "dev_id=" + id + "&dev_name=" + encodeURIComponent(name);
  }
  const haptic = {
    impact: (s) => { try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(s); } catch (e) {} },
    notify: (t) => { try { tg && tg.HapticFeedback && tg.HapticFeedback.notificationOccurred(t); } catch (e) {} },
  };
  let toastTimer = null;
  function toast(text) {
    const el = $("toast");
    el.textContent = text; el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
  }
  function askConfirm(text, onYes) {
    if (inTelegram && tg.showConfirm) tg.showConfirm(text, (ok) => ok && onYes());
    else if (window.confirm(text)) onYes();
  }
  const startParam = () => (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || params.get("startapp") || "";

  // ------------------------------------------------------------------ состояние
  const S = {
    screen: "menu", room: null, private: false, inviteUrl: null, opponent: "", rated: false, vsBot: false,
    yourTurn: false, over: false, turnDeadline: 0, turnSeconds: 30, leftMe: 10, leftOpp: 10,
    myCells: Array(100).fill(""), enemyCells: Array(100).fill(""),
    placed: false, waitStart: 0, oppDeadline: 0, reconnectAt: 0,
  };

  function show(name) {
    S.screen = name;
    document.querySelectorAll(".screen").forEach((s) => { s.hidden = s.id !== "screen-" + name; });
    if (name !== "place") setReady(false, false);
    try {
      if (tg && tg.enableClosingConfirmation) {
        (name === "game" && !S.over) || name === "place" ? tg.enableClosingConfirmation() : tg.disableClosingConfirmation();
      }
    } catch (e) {}
  }

  // ------------------------------------------------------------------ WebSocket + переподключение
  let ws = null, attempt = 0, everOpen = false, reconnectTimer = null;

  function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify(msg)); return true; }
    toast("Нет соединения с сервером");
    return false;
  }

  function connect() {
    clearTimeout(reconnectTimer);
    S.reconnectAt = 0;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(`${proto}://${location.host}/ws?${authQuery()}`);
    ws = sock;
    sock.onopen = () => {
      if (sock !== ws) return;
      attempt = 0;
      $("banner").hidden = true;
      const sp = startParam();
      // первое подключение по ссылке-приглашению → в комнату; иначе (и при каждом обрыве) → вернуться в свою партию
      if (!everOpen && sp.startsWith("room_")) send({ type: "join", room: sp.slice(5) });
      else send({ type: "join", resume: true });
      everOpen = true;
    };
    sock.onmessage = (e) => {
      if (sock !== ws) return;
      try { onMessage(JSON.parse(e.data)); } catch (err) { console.error(err); }
    };
    sock.onclose = () => { if (sock === ws) scheduleReconnect(); };
  }

  function scheduleReconnect() {
    const delay = Math.min(2 ** attempt, 16);          // 1, 2, 4, 8, 16 секунд
    attempt += 1;
    S.reconnectAt = Date.now() + delay * 1000;
    updateBanner();
    reconnectTimer = setTimeout(connect, delay * 1000);
  }

  function updateBanner() {
    const el = $("banner");
    if (S.reconnectAt) {
      el.hidden = false;
      el.textContent = `Нет связи. Переподключение через ${Math.max(0, Math.ceil((S.reconnectAt - Date.now()) / 1000))} с…`;
    }
  }

  document.addEventListener("visibilitychange", () => {      // вернулись в приложение — не ждём паузу
    if (!document.hidden && (!ws || ws.readyState > 1)) { attempt = 0; connect(); }
  });

  // ------------------------------------------------------------------ сообщения сервера
  function onMessage(m) {
    switch (m.type) {
      case "waiting":
        S.room = m.room; S.private = m.private; S.inviteUrl = m.invite_url;
        enterWait();
        break;
      case "placing":
        S.opponent = m.opponent; S.rated = m.rated; S.vsBot = m.vs_bot; S.room = m.room;
        startPlacing();
        break;
      case "placed": lockPlacement("Ждём, пока соперник расставит корабли…"); break;
      case "opponent_placed":
        if (!S.placed) toast("Соперник уже готов — поторопитесь!");
        break;
      case "start": startGame(m); break;
      case "shot": onShot(m); break;
      case "game_over": onGameOver(m); break;
      case "state": restore(m); break;
      case "no_game":
        if (["place", "game", "wait"].includes(S.screen)) toast("Партия не найдена (возможно, сервер перезапускали)");
        goMenu();
        break;
      case "left": goMenu(); break;
      case "room_expired": toast("Приглашение устарело — комната закрыта"); goMenu(); break;
      case "opponent_status":
        if (m.connected) setOppStatus(null); else setOppStatus(m.left);
        break;
      case "rematch_offer":
        $("btn-rematch").textContent = "🔁 Принять реванш";
        $("btn-rematch").classList.add("pulse");
        toast("Соперник предлагает реванш");
        break;
      case "rematch_waiting":
        $("btn-rematch").disabled = true; $("btn-rematch").textContent = "Ждём ответа соперника…";
        break;
      case "opponent_left":
        $("btn-rematch").disabled = true; $("btn-rematch").classList.remove("pulse");
        $("btn-rematch").textContent = "Соперник вышел";
        break;
      case "error":
        haptic.notify("error");
        if (m.code === "room_unavailable") showUnavail(m.message); else toast(m.message);
        break;
    }
  }

  // ------------------------------------------------------------------ меню, статистика, лидерборд
  function goMenu() {
    S.room = null; S.over = false;
    setOppStatus(null);
    show("menu");
    loadMe();
  }

  async function loadMe() {
    try {
      const d = await (await fetch("/api/me?" + authQuery())).json();
      const s = d.stats;
      $("me-card").textContent = s && s.games
        ? `${d.name}: рейтинг ${s.rating} · партий ${s.games} · побед ${s.wins} (${s.percent}%)`
        : `${d.name}: сыграйте первую партию!`;
    } catch (e) { $("me-card").textContent = ""; }
  }

  async function showBoard() {
    show("board");
    const box = $("board-list");
    box.textContent = "Загрузка…";
    try {
      const [rows, me] = await Promise.all([
        fetch("/api/leaderboard").then((r) => r.json()),
        fetch("/api/me?" + authQuery()).then((r) => r.json()),
      ]);
      box.textContent = "";
      const addRow = (cells, cls) => {
        const row = document.createElement("div"); row.className = "lb-row " + (cls || "");
        cells.forEach((t) => { const d = document.createElement("div"); d.textContent = t; row.appendChild(d); });
        box.appendChild(row);
      };
      addRow(["#", "Игрок", "Эло", "Победы"], "head");
      if (!rows.length) box.append("Пока никто не сыграл рейтинговую партию.");
      const myRank = me.stats && me.stats.rank;
      rows.forEach((r) => addRow([r.rank, r.name, r.rating, `${r.wins}/${r.games}`], r.rank === myRank ? "me" : ""));
    } catch (e) { box.textContent = "Не удалось загрузить лидерборд"; }
  }

  function showUnavail(text) {
    $("unavail-text").textContent = text;
    show("unavail");
  }

  // ------------------------------------------------------------------ ожидание
  function enterWait() {
    if (S.screen !== "wait") S.waitStart = Date.now();
    $("wait-title").textContent = S.private ? "Ждём друга…" : "Ищем соперника…";
    $("invite-box").hidden = !S.private;
    show("wait");
  }
  function inviteLink() {
    if (S.inviteUrl) return S.inviteUrl;
    if (!inTelegram && S.room) return `${location.origin}/?startapp=room_${S.room}`;   // dev-режим
    return null;
  }
  async function copyInvite() {
    const link = inviteLink();
    if (!link) return toast("Не задан BOT_USERNAME в .env — нет ссылки-приглашения");
    try { await navigator.clipboard.writeText(link); toast("Ссылка скопирована"); }
    catch (e) { window.prompt("Скопируйте ссылку:", link); }
  }
  function shareInvite() {
    const link = inviteLink();
    if (!link) return toast("Не задан BOT_USERNAME в .env — нет ссылки-приглашения");
    if (!inTelegram) return copyInvite();
    const url = "https://t.me/share/url?url=" + encodeURIComponent(link) + "&text=" + encodeURIComponent("Сыграем в Морской бой? ⚓");
    tg.openTelegramLink(url);
  }

  // ------------------------------------------------------------------ расстановка
  let ships = [], activeId = null, hover = null, flash = [], lastTap = { id: null, t: 0 };
  const key = (r, c) => r + "," + c;
  const inb = (r, c) => r >= 0 && r < SIZE && c >= 0 && c < SIZE;

  function cellsOf(s, r = s.r, c = s.c, h = s.horizontal) {
    const out = [];
    for (let i = 0; i < s.size; i++) out.push(h ? [r, c + i] : [r + i, c]);
    return out;
  }
  function anchor(s, r, c, h) { return h ? [r, Math.min(c, SIZE - s.size)] : [Math.min(r, SIZE - s.size), c]; }

  /* Проверка на клиенте — для удобства (подсветка); окончательное решение принимает сервер. */
  function canPlace(cells, ignoreId) {
    if (!cells.every(([r, c]) => inb(r, c))) return false;
    const occ = new Set();
    for (const o of ships) {
      if (o.id === ignoreId || o.r === null) continue;
      for (const [r, c] of cellsOf(o)) occ.add(key(r, c));
    }
    for (const [r, c] of cells)
      for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) if (occ.has(key(r + dr, c + dc))) return false;
    return true;
  }

  function resetPlacement() {
    ships = FLEET.map((size, id) => ({ id, size, horizontal: true, r: null, c: null }));
    activeId = 0; hover = null; flash = [];
  }

  function startPlacing() {
    S.over = false; S.placed = false;
    resetPlacement();
    $("place-info").textContent = `Соперник: ${S.opponent} · ${S.rated ? "🏅 рейтинговая партия" : "🤝 без рейтинга"}`;
    setPlaceControls(true);
    show("place");
    renderPlacement();
  }

  function setPlaceControls(visible) {
    $("dock").hidden = !visible;
    document.querySelector("#screen-place .row").hidden = !visible;
  }

  function lockPlacement(text) {
    S.placed = true;
    setReady(false, false);
    setPlaceControls(false);
    $("place-hint").textContent = text;
    renderPlacement();
  }

  function renderPlacement() {
    const el = $("place-board");
    for (let i = 0; i < 100; i++) el.children[i].className = "cell";
    const mark = (r, c, cls) => { if (inb(r, c)) el.children[r * SIZE + c].classList.add(cls); };
    for (const s of ships) {
      if (s.r === null) continue;
      for (const [r, c] of cellsOf(s)) { mark(r, c, "ship"); if (s.id === activeId && !S.placed) mark(r, c, "active"); }
    }
    const act = ships.find((s) => s.id === activeId);
    if (hover && act && !S.placed) {
      const [ar, ac] = anchor(act, hover[0], hover[1], act.horizontal);
      const cells = cellsOf(act, ar, ac);
      const ok = canPlace(cells, act.id);
      cells.forEach(([r, c]) => mark(r, c, ok ? "ok" : "bad"));
    }
    flash.forEach(([r, c]) => mark(r, c, "bad"));
    if (S.placed) return;

    const dock = $("dock");
    dock.textContent = "";
    ships.filter((s) => s.r === null).forEach((s) => {
      const chip = document.createElement("div");
      chip.className = "chip" + (s.id === activeId ? " active" : "") + (s.horizontal ? "" : " vertical");
      for (let i = 0; i < s.size; i++) chip.appendChild(document.createElement("i"));
      chip.onclick = () => { activeId = s.id; renderPlacement(); };
      dock.appendChild(chip);
    });
    const all = ships.every((s) => s.r !== null);
    $("place-hint").textContent = all
      ? "Все корабли расставлены — нажмите «Готов». Корабль можно выбрать и переставить."
      : "Выберите корабль из дока и коснитесь клетки поля. Двойной тап по кораблю — поворот.";
    if (S.screen === "place") setReady(true, all);
  }

  function flashCells(cells) {
    flash = cells.filter(([r, c]) => inb(r, c));
    haptic.notify("error");
    renderPlacement();
    setTimeout(() => { flash = []; renderPlacement(); }, 500);
  }

  function rotateShip(s) {
    const h = !s.horizontal;
    if (s.r === null) { s.horizontal = h; return; }
    const [ar, ac] = anchor(s, s.r, s.c, h);
    const cells = cellsOf(s, ar, ac, h);
    if (canPlace(cells, s.id)) { s.horizontal = h; s.r = ar; s.c = ac; } else flashCells(cells);
  }

  function onPlaceCell(r, c) {
    if (S.placed) return;
    const hit = ships.find((s) => s.r !== null && cellsOf(s).some(([a, b]) => a === r && b === c));
    if (hit) {                                            // тап по кораблю: выбрать, двойной тап — повернуть
      const now = Date.now();
      if (lastTap.id === hit.id && now - lastTap.t < 350) { rotateShip(hit); lastTap = { id: null, t: 0 }; }
      else { lastTap = { id: hit.id, t: now }; activeId = hit.id; }
      renderPlacement();
      return;
    }
    const act = ships.find((s) => s.id === activeId);
    if (!act) { toast("Сначала выберите корабль"); return; }
    const [ar, ac] = anchor(act, r, c, act.horizontal);
    const cells = cellsOf(act, ar, ac);
    if (!canPlace(cells, act.id)) { flashCells(cells); return; }
    const fromDock = act.r === null;
    act.r = ar; act.c = ac;
    if (fromDock) { const next = ships.find((s) => s.r === null); activeId = next ? next.id : act.id; }
    haptic.impact("light");
    renderPlacement();
  }

  function randomizePlacement() {
    for (;;) {
      const taken = new Set(), result = [];
      let ok = true;
      for (const s of ships) {
        let done = false;
        for (let t = 0; t < 200 && !done; t++) {
          const h = Math.random() < 0.5;
          const r = Math.floor(Math.random() * (h ? SIZE : SIZE - s.size + 1));
          const c = Math.floor(Math.random() * (h ? SIZE - s.size + 1 : SIZE));
          const cells = cellsOf(s, r, c, h);
          if (cells.some(([a, b]) => taken.has(key(a, b)))) continue;
          result.push({ s, r, c, h });
          cells.forEach(([a, b]) => { for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) taken.add(key(a + dr, b + dc)); });
          done = true;
        }
        if (!done) { ok = false; break; }
      }
      if (ok) { result.forEach(({ s, r, c, h }) => { s.r = r; s.c = c; s.horizontal = h; }); break; }
    }
    activeId = null;
    haptic.impact("medium");
    renderPlacement();
  }

  function loadShips(list) {                              // восстановить свою расстановку из ответа сервера
    ships = list.slice().sort((a, b) => b.length - a.length).map((cells, id) => ({
      id, size: cells.length,
      horizontal: cells.length === 1 || cells[0][0] === cells[1][0],
      r: Math.min(...cells.map((x) => x[0])), c: Math.min(...cells.map((x) => x[1])),
    }));
    activeId = null;
  }

  function sendPlacement() {
    if (S.placed || !ships.every((s) => s.r !== null)) return;
    send({ type: "place", ships: ships.map((s) => cellsOf(s)) });
  }

  // кнопка «Готов»: MainButton в Telegram, обычная кнопка в браузере
  let mainBound = false;
  function setReady(visible, enabled) {
    if (inTelegram && tg.MainButton) {
      if (!mainBound) { tg.MainButton.onClick(sendPlacement); mainBound = true; }
      if (visible) {
        tg.MainButton.setText("Готов");
        if (enabled) tg.MainButton.enable(); else tg.MainButton.disable();
        tg.MainButton.show();
      } else tg.MainButton.hide();
    } else {
      $("btn-ready").hidden = !visible;
      $("btn-ready").disabled = !enabled;
    }
  }

  // ------------------------------------------------------------------ игра
  function makeGrid(el, onClick, onHover) {
    el.textContent = "";
    for (let r = 0; r < SIZE; r++) for (let c = 0; c < SIZE; c++) {
      const d = document.createElement("div");
      d.className = "cell"; d.dataset.r = r; d.dataset.c = c;
      if (onClick) d.addEventListener("click", () => onClick(r, c));
      if (onHover) d.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") onHover(r, c); });
      el.appendChild(d);
    }
    if (onHover) el.addEventListener("pointerleave", () => onHover(null, null));
  }

  function setCell(which, r, c, v, fresh) {
    const arr = which === "enemy" ? S.enemyCells : S.myCells;
    const el = which === "enemy" ? $("enemy") : $("mine");
    arr[r * SIZE + c] = v;
    el.children[r * SIZE + c].className = "cell " + v + (fresh ? " fresh" : "");
  }

  function renderBoards() {
    for (let i = 0; i < 100; i++) {
      $("enemy").children[i].className = "cell " + S.enemyCells[i];
      $("mine").children[i].className = "cell " + S.myCells[i];
    }
  }

  function updateTurnUI() {
    $("opp-name").textContent = "Соперник: " + S.opponent;
    $("counters").textContent = `⚓ Вы ${S.leftMe}/10 · Соперник ${S.leftOpp}/10`;
    $("turn-text").textContent = S.over ? "" : (S.yourTurn ? "🎯 Ваш ход" : "⏳ Ход соперника");
    $("enemy").classList.toggle("my-turn", S.yourTurn && !S.over);
    $("timer").hidden = S.over;
    $("btn-surrender").hidden = S.over;
  }

  function setDeadline(sec) { S.turnDeadline = Date.now() + sec * 1000; }

  function enterGame() {
    $("over").hidden = true;
    show("game");
    renderBoards();
    updateTurnUI();
  }

  function startGame(m) {
    S.over = false;
    S.yourTurn = m.your_turn; S.turnSeconds = m.turn_seconds; setDeadline(m.turn_left);
    S.myCells = Array(100).fill(""); S.enemyCells = Array(100).fill("");
    ships.forEach((s) => cellsOf(s).forEach(([r, c]) => { S.myCells[r * SIZE + c] = "ship"; }));
    S.leftMe = 10; S.leftOpp = 10;
    enterGame();
    haptic.impact("medium");
  }

  function onShot(m) {
    const mine = m.by === "me";
    const which = mine ? "enemy" : "mine";
    const arr = mine ? S.enemyCells : S.myCells;
    setCell(which, m.r, m.c, m.result === "miss" ? "miss" : "hit", true);
    if (m.result === "sunk") {
      m.sunk.forEach(([r, c]) => setCell(which, r, c, "sunk", true));
      m.halo.forEach(([r, c]) => { if (!arr[r * SIZE + c]) setCell(which, r, c, "miss", true); });   // ореол — «пусто»
    }
    S.leftMe = m.left_me; S.leftOpp = m.left_opp; S.yourTurn = m.your_turn;
    S.turnSeconds = m.turn_seconds; setDeadline(m.turn_left);
    if (!mine && m.result !== "miss") haptic.impact("heavy");     // по вам попали
    else if (mine && m.result !== "miss") haptic.impact("medium");
    else haptic.impact("light");
    if (m.auto) toast(mine ? "⏱ Время вышло — выстрел сделан за вас" : "⏱ У соперника вышло время — выстрел сделан за него");
    updateTurnUI();
  }

  const REASONS = {
    win: [ "Все корабли соперника потоплены", "Все ваши корабли потоплены" ],
    timeout: [ "Соперник пропустил 3 хода подряд", "Вы пропустили 3 хода подряд" ],
    leave: [ "Соперник сдался", "Вы сдались" ],
    disconnect: [ "Соперник не вернулся в игру за 60 секунд", "Вы не вернулись в игру за 60 секунд — техническое поражение" ],
  };

  function onGameOver(m) {
    S.over = true; S.yourTurn = false;
    setOppStatus(null);
    if (S.screen !== "game") enterGame();
    // Только теперь сервер прислал расстановку соперника — показываем её
    (m.opponent_ships || []).forEach((ship) => ship.forEach(([r, c]) => {
      if (!S.enemyCells[r * SIZE + c]) setCell("enemy", r, c, "reveal", false);
    }));
    $("over-title").textContent = m.win ? "🏆 Победа!" : "💥 Поражение";
    $("over-reason").textContent = (REASONS[m.reason] || REASONS.win)[m.win ? 0 : 1];
    const rt = $("over-rating");
    if (m.rating) {
      rt.textContent = `Рейтинг: ${m.rating.value} (${m.rating.delta >= 0 ? "+" : ""}${m.rating.delta})`;
      rt.className = "rating " + (m.rating.delta >= 0 ? "up" : "down");
    } else { rt.textContent = m.rated ? "" : "Партия без рейтинга"; rt.className = "rating"; }
    const rb = $("btn-rematch");
    rb.disabled = false; rb.textContent = "🔁 Реванш"; rb.classList.remove("pulse");
    $("over").hidden = false;
    updateTurnUI();
    haptic.notify(m.win ? "success" : "error");
    try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch (e) {}
  }

  // ------------------------------------------------------------------ восстановление после обрыва
  function restore(m) {
    S.room = m.room; S.private = m.private; S.vsBot = m.vs_bot; S.rated = m.rated;
    S.inviteUrl = m.invite_url; S.opponent = m.opponent || "";
    setOppStatus(m.opponent_connected === false ? (m.opponent_reconnect_left == null ? 0 : m.opponent_reconnect_left) : null);

    if (m.state === "waiting") { enterWait(); return; }

    if (m.state === "placing") {
      if (S.screen !== "place") startPlacing();
      if (m.placed) { if (m.ships) loadShips(m.ships); lockPlacement(m.opponent_placed ? "Начинаем…" : "Ждём, пока соперник расставит корабли…"); }
      return;
    }

    if (m.state === "playing") {
      S.over = false;
      loadShips(m.ships);
      S.myCells = Array(100).fill(""); S.enemyCells = Array(100).fill("");
      m.ships.forEach((ship) => ship.forEach(([r, c]) => { S.myCells[r * SIZE + c] = "ship"; }));
      m.my_board.forEach(([r, c, v]) => { S.myCells[r * SIZE + c] = v; });        // куда уже стрелял соперник
      m.enemy_board.forEach(([r, c, v]) => { S.enemyCells[r * SIZE + c] = v; });  // что известно о поле соперника
      S.yourTurn = m.your_turn; S.turnSeconds = m.turn_seconds; setDeadline(m.turn_left);
      S.leftMe = m.left_me; S.leftOpp = m.left_opp;
      enterGame();
      return;
    }

    if (m.state === "finished") {
      S.myCells = Array(100).fill(""); S.enemyCells = Array(100).fill("");
      if (m.result) {
        enterGame();
        onGameOver(m.result);
        if (m.rematch_requested) { $("btn-rematch").disabled = true; $("btn-rematch").textContent = "Ждём ответа соперника…"; }
        else if (m.opponent_wants_rematch) { $("btn-rematch").textContent = "🔁 Принять реванш"; $("btn-rematch").classList.add("pulse"); }
        if (m.opponent_left) { $("btn-rematch").disabled = true; $("btn-rematch").textContent = "Соперник вышел"; }
      } else goMenu();
    }
  }

  // ------------------------------------------------------------------ «Соперник переподключается… 45 с» и таймеры
  function setOppStatus(leftSeconds) {
    S.oppDeadline = leftSeconds == null ? 0 : Date.now() + leftSeconds * 1000;
    $("opp-banner").hidden = leftSeconds == null;
    tick();
  }

  function tick() {
    const now = Date.now();
    if (S.reconnectAt) updateBanner();
    if (S.oppDeadline) {
      $("opp-banner").textContent = `Соперник переподключается… ${Math.max(0, Math.ceil((S.oppDeadline - now) / 1000))} с`;
    }
    if (S.screen === "game" && !S.over) {
      const left = Math.max(0, Math.ceil((S.turnDeadline - now) / 1000));
      const t = $("timer");
      t.textContent = "⏱ " + left;
      t.classList.toggle("low", left <= 5);
    }
    if (S.screen === "wait") {
      const sec = Math.floor((now - S.waitStart) / 1000);
      $("wait-timer").textContent = String(Math.floor(sec / 60)).padStart(2, "0") + ":" + String(sec % 60).padStart(2, "0");
    }
  }

  // ------------------------------------------------------------------ кнопки
  $("btn-quick").onclick = () => send({ type: "join" });
  $("btn-friend").onclick = () => send({ type: "join", private: true });
  $("btn-bot").onclick = () => send({ type: "join", bot: true });
  $("btn-board").onclick = showBoard;
  $("btn-board-back").onclick = goMenu;
  $("btn-cancel").onclick = () => { send({ type: "leave" }); goMenu(); };      // «Отмена»: убирает из очереди / закрывает комнату
  $("btn-invite").onclick = shareInvite;
  $("btn-copy").onclick = copyInvite;
  $("btn-rotate").onclick = () => { const s = ships.find((x) => x.id === activeId); if (s) { rotateShip(s); renderPlacement(); } };
  $("btn-random").onclick = randomizePlacement;
  $("btn-clear").onclick = () => { resetPlacement(); renderPlacement(); };
  $("btn-ready").onclick = sendPlacement;
  $("btn-place-leave").onclick = () => askConfirm("Выйти из партии? Вам засчитают поражение.", () => { send({ type: "leave" }); goMenu(); });
  $("btn-surrender").onclick = () => askConfirm("Сдаться? Вам засчитают поражение.", () => { send({ type: "leave" }); goMenu(); });
  $("btn-rematch").onclick = () => { $("btn-rematch").classList.remove("pulse"); send({ type: "rematch" }); };
  $("btn-menu").onclick = () => { send({ type: "leave" }); goMenu(); };
  $("btn-new-game").onclick = () => send({ type: "join" });
  $("btn-unavail-menu").onclick = goMenu;

  // ------------------------------------------------------------------ запуск
  makeGrid($("enemy"), (r, c) => {
    if (!S.yourTurn || S.over) return;
    if (S.enemyCells[r * SIZE + c]) return;               // сюда уже стреляли — не шлём лишнего
    send({ type: "shot", r, c });
  });
  makeGrid($("mine"));
  // Для отчёта «тест читерства»: отправить сообщение в обход проверок клиента, например
  //   __battleship.send({type: "shot", r: 0, c: 0})   — выстрел не в свой ход
  window.__battleship = { send: (m) => ws.send(JSON.stringify(m)) };
  makeGrid($("place-board"), onPlaceCell, (r, c) => { hover = r === null ? null : [r, c]; renderPlacement(); });
  resetPlacement();
  setInterval(tick, 250);
  loadMe();
  connect();
})();
