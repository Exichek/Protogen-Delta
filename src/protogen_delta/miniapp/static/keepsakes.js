(() => {
  const tg = window.Telegram?.WebApp, initData = tg?.initData || "";
  const $ = id => document.getElementById(id);
  const root = $("chest-panel"); if (!root) return;
  let entries = [], generation = null, limit = 200, maxBytes = 20 * 1024 * 1024, busy = false, selected = null;
  const status = $("chest-status"), input = $("chest-file"), drop = $("chest-drop");
  const bytes = size => size >= 1048576 ? `${(size / 1048576).toFixed(1)} МБ` : `${Math.max(1, Math.ceil(size / 1024))} КБ`;
  const api = async (method, path = "", body = null, headers = {}) => {
    if (!initData) throw new Error("Открой Mini App кнопкой внутри Telegram.");
    const file = body instanceof Blob;
    const response = await fetch(`/api/keepsakes${path}`, {method, headers:{"X-Telegram-Init-Data":initData,"Content-Type":file ? (body.type || "application/octet-stream") : "application/json", ...headers}, body:body ? (file ? body : JSON.stringify(body)) : null});
    if (!response.ok) {
      const message = (await response.text()).slice(0, 400);
      throw new Error(response.status === 401 ? "Сессия истекла. Закрой и снова открой Mini App." : message || "Действие не удалось.");
    }
    return response.json();
  };
  const buttons = () => {
    for (const button of root.querySelectorAll("button")) button.disabled = busy || !initData;
    $("chest-upload").disabled = busy || !selected || generation === null || !initData;
    $("chest-clear").disabled = busy || !entries.length || generation === null;
    input.disabled = busy;
  };
  const previewClose = () => {$("chest-preview-card").hidden = true; $("chest-preview").textContent = "";};
  const ask = text => tg?.showConfirm ? new Promise(resolve => tg.showConfirm(text, resolve)) : Promise.resolve(window.confirm(text));
  const perform = async action => {
    if (busy) return;
    busy = true; buttons(); status.textContent = "Подожди немного…";
    try { await action(); }
    catch (error) {status.textContent = error.message || "Не удалось выполнить действие.";}
    finally {busy = false; buttons();}
  };
  const draw = () => {
    const query = $("chest-search").value.trim().toLocaleLowerCase();
    const filtered = entries.filter(entry => `${entry.name} ${entry.description}`.toLocaleLowerCase().includes(query));
    $("chest-count").textContent = `${entries.length} / ${limit} записей · оригиналы в Telegram`;
    const container = $("chest-entries"); container.replaceChildren();
    if (!filtered.length) {const p = document.createElement("p"); p.className = "muted"; p.textContent = query ? "Ничего не нашлось." : "Пока пусто. Здесь можно оставить важный файл или маленькое воспоминание."; container.append(p);}
    for (const entry of filtered) {
      const row = document.createElement("article"); row.className = "keepsake-row";
      const name = document.createElement("h3"); name.textContent = entry.name;
      const origin = document.createElement("span"); origin.className = "keepsake-origin"; origin.textContent = entry.source === "delta" ? "Дельта сохранил" : "Ты добавил";
      const meta = document.createElement("p"); meta.className = "muted";
      const date = new Date(Number(entry.created_at) * 1000);
      meta.textContent = `${bytes(entry.size)} · ${date.toLocaleDateString("ru-RU")} · ${entry.mime || "файл"}`;
      const description = document.createElement("p"); description.textContent = entry.description || "Без описания";
      const actions = document.createElement("div"); actions.className = "keepsake-actions";
      const button = (label, handler) => {const node = document.createElement("button"); node.type = "button"; node.textContent = label; node.addEventListener("click", handler); actions.append(node); return node;};
      button("Прочитать текст", () => perform(async () => {
        const result = await api("POST", `/${entry.id}/read`);
        $("chest-preview-title").textContent = entry.name;
        $("chest-preview").textContent = result.readable ? result.text : "";
        $("chest-preview-notice").textContent = result.notice + (result.truncated ? " Показан ограниченный фрагмент." : "");
        $("chest-preview-card").hidden = false; $("chest-preview-card").scrollIntoView({block:"nearest",behavior:"smooth"});
        status.textContent = result.readable ? "Фрагмент загружен." : "Файл сохранён, но его содержимое этим способом не прочитано.";
      }));
      button("Получить в чате", () => perform(async () => {await api("POST", `/${entry.id}/send`); status.textContent = "Файл отправлен в твой чат с Дельтой. Его можно скачать средствами Telegram.";}));
      button("Удалить", async () => {
        if (busy || !await ask(`Убрать «${entry.name}» из шкатулки? Сообщение с файлом останется в Telegram.`)) return;
        await perform(async () => {await api("DELETE", `/${entry.id}`); previewClose(); await refresh(); status.textContent = "Запись удалена.";});
      }).className = "danger";
      row.append(name, origin, meta, description, actions); container.append(row);
    }
    buttons();
  };
  const refresh = async () => {const data = await api("GET"); entries = data.entries; generation = data.generation; limit = data.limit; maxBytes = data.max_file_bytes; draw();};
  const choose = file => {
    if (!file) return;
    if (!file.size || file.size > maxBytes) {status.textContent = `Выбери непустой файл до ${bytes(maxBytes)}.`; selected = null;}
    else {selected = file; status.textContent = "Файл выбран. Он будет передан в Telegram после добавления.";}
    $("chest-file-label").textContent = selected ? `${selected.name} · ${bytes(selected.size)}` : "Перетащи файл сюда или выбери его кнопкой";
    buttons();
  };
  $("tab-chest").addEventListener("click", () => perform(async () => {await refresh(); status.textContent = "";}));
  $("chest-refresh").addEventListener("click", () => perform(async () => {await refresh(); status.textContent = "Список обновлён.";}));
  $("chest-choose").addEventListener("click", () => input.click());
  input.addEventListener("change", () => choose(input.files?.[0]));
  for (const event of ["dragenter","dragover"]) drop.addEventListener(event, e => {e.preventDefault(); if (!busy) drop.classList.add("drag");});
  drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
  drop.addEventListener("drop", e => {e.preventDefault(); drop.classList.remove("drag"); if (!busy) choose(e.dataTransfer?.files?.[0]);});
  $("chest-upload").addEventListener("click", () => perform(async () => {
    if (!selected || generation === null) return;
    const file = selected;
    await api("POST", "/file", file, {"X-Keepsake-Options":encodeURIComponent(JSON.stringify({name:file.name,description:$("chest-description").value,generation}))});
    selected = null; input.value = ""; $("chest-description").value = ""; $("chest-file-label").textContent = "Или перетащи сюда следующий файл";
    await refresh(); status.textContent = "Файл сохранён в Telegram и добавлен в шкатулку.";
  }));
  $("chest-note-save").addEventListener("click", () => perform(async () => {
    const title = $("chest-note-title").value.trim(), text = $("chest-note-text").value.trim();
    if (!title || !text || generation === null) throw new Error("Укажи название и текст заметки.");
    await api("POST", "/note", {title,text,generation}); $("chest-note-title").value = ""; $("chest-note-text").value = "";
    await refresh(); status.textContent = "Заметка сохранена.";
  }));
  $("chest-clear").addEventListener("click", async () => {
    if (busy || !await ask("Очистить всю шкатулку? Дельта потеряет доступ к этим записям. Исходные сообщения с файлами останутся в Telegram.")) return;
    await perform(async () => {await api("DELETE"); previewClose(); await refresh(); status.textContent = "Шкатулка очищена.";});
  });
  $("chest-search").addEventListener("input", draw);
  $("chest-preview-close").addEventListener("click", previewClose);
  buttons();
})();
