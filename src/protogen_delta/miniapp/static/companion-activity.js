(() => {
  const tg = window.Telegram?.WebApp, initData = tg?.initData || "";
  const $ = id => document.getElementById(id), toggle = $("activity-enabled"), status = $("activity-status");
  if (!toggle) return;
  let busy = false, savedEnabled = false;
  const labels = {interest:"появился интерес",progress:"удалось разобраться",uncertain:"остался открытый вопрос",tired:"немного устал"};
  const api = async (method, body = null) => {
    if (!initData) throw new Error("Открой Mini App внутри Telegram.");
    const response = await fetch('/api/activity', {method,headers:{'X-Telegram-Init-Data':initData,'Content-Type':'application/json'},body:body ? JSON.stringify(body) : null});
    if (!response.ok) throw new Error(response.status === 401 ? "Сессия истекла. Переоткрой Mini App." : (await response.text()).slice(0,300));
    return response.json();
  };
  const draw = data => {
    savedEnabled = Boolean(data.enabled); toggle.checked = savedEnabled;
    const next = new Date(data.next_at * 1000).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'});
    status.textContent = data.enabled ? `Включено · чтение раз в неделю. ${data.next_at * 1000 > Date.now() ? 'Следующая попытка — не раньше '+next+' МСК, после паузы в общении.' : 'Чтение доступно после нужной паузы в общении.'}` : "Выключено. Новые занятия не запускаются.";
    const box = $("activity-entries"); box.replaceChildren();
    if (!data.entries.length) {const p=document.createElement('p');p.className='muted';p.textContent='Завершённых занятий пока нет.';box.append(p);}
    for (const entry of data.entries) {
      const row=document.createElement('article');row.className='keepsake-row';
      const when=document.createElement('p');when.className='muted';when.textContent=new Date(entry.at*1000).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'})+' МСК · '+(labels[entry.reaction] || 'занятие');
      const source=document.createElement('p');source.className='muted';source.textContent=entry.source;
      const result=document.createElement('p');result.textContent=entry.summary;
      row.append(when,source,result);box.append(row);
    }
  };
  const run = async action => {
    if (busy) return;
    busy=true;toggle.disabled=true;$("activity-refresh").disabled=true;$("activity-clear").disabled=true;
    try {draw(await action());}
    catch(error) {status.textContent=error.message;toggle.checked=savedEnabled;}
    finally {busy=false;toggle.disabled=!initData;$("activity-refresh").disabled=false;$("activity-clear").disabled=false;}
  };
  $("tab-memory").addEventListener('click',()=>run(()=>api('GET')));
  $("activity-refresh").addEventListener('click',()=>run(()=>api('GET')));
  toggle.addEventListener('change',()=>run(()=>api('PUT',{enabled:toggle.checked})));
  $("activity-clear").addEventListener('click',async()=>{
    const text='Очистить журнал и остановить фоновые занятия?';
    const confirmed=tg?.showConfirm ? await new Promise(resolve=>tg.showConfirm(text,resolve)) : window.confirm(text);
    if (confirmed) await run(()=>api('DELETE'));
  });
})();
