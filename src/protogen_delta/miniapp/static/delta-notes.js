(() => {
  const tg=window.Telegram?.WebApp, initData=tg?.initData||'';
  const $=id=>document.getElementById(id), root=$('delta-notes-card');
  if(!root)return;
  let busy=false;
  const ask=text=>tg?.showConfirm?new Promise(resolve=>tg.showConfirm(text,resolve)):Promise.resolve(window.confirm(text));
  const api=async(method,path='')=>{
    if(!initData)throw new Error('Открой Mini App внутри Telegram.');
    const response=await fetch('/api/delta-notes'+path,{method,headers:{'X-Telegram-Init-Data':initData}});
    if(!response.ok)throw new Error(response.status===401?'Сессия истекла. Переоткрой Mini App.':(await response.text()).slice(0,300));
    return response.json();
  };
  const run=async action=>{
    if(busy)return;
    busy=true;
    for(const button of root.querySelectorAll('button'))button.disabled=true;
    try{
      const data=await action(), box=$('delta-notes-entries');box.replaceChildren();
      $('delta-notes-count').textContent=`${data.entries.length} / ${data.limit} заметок`;
      $('delta-notes-status').textContent='';
      if(!data.entries.length){const p=document.createElement('p');p.className='muted';p.textContent='Пока нет заметок. Дельта может оставить здесь полезный вывод, идею или вопрос.';box.append(p);}
      for(const note of data.entries){
        const row=document.createElement('article');row.className='keepsake-row';
        const title=document.createElement('h3');title.textContent=note.title;
        const text=document.createElement('p');text.style.whiteSpace='pre-wrap';text.textContent=note.text;
        const meta=document.createElement('p');meta.className='muted';meta.textContent=(note.source==='reading'?'После чтения':'Из разговора')+' · '+new Date(note.updated_at*1000).toLocaleString('ru-RU');
        const kinds={reflection:'Размышление',hypothesis:'Гипотеза',interest:'Интерес',idea:'Идея',open_question:'Открытый вопрос',preference:'Собственный выбор'};
        const statuses={active:'Актуальна',resolved:'Вопрос закрыт',dismissed:'Вывод опровергнут'};
        meta.textContent+=' · '+(kinds[note.kind]||'Размышление')+' · '+(statuses[note.status]||'Актуальна');
        const basis=document.createElement('p');basis.className='muted';basis.textContent=note.basis?'Основание — '+note.basis:'Основание не записано';
        const reference=document.createElement('p');reference.className='muted';reference.textContent=note.reference||'';
        const actions=document.createElement('div');actions.className='keepsake-actions';
        const remove=document.createElement('button');remove.type='button';remove.textContent='Удалить заметку';
        remove.addEventListener('click',async()=>{if(!busy&&await ask('Удалить эту заметку Дельты?'))await run(()=>api('DELETE','/'+encodeURIComponent(note.id)));});
        const visibility=document.createElement('button');visibility.type='button';
        visibility.textContent=note.hidden?'Вернуть в разговор':'Не использовать в чате';
        if(note.hidden)meta.textContent+=' · Скрыта от Дельты';
        visibility.addEventListener('click',async()=>{
          if(busy)return;
          if(note.hidden&&!await ask('Снова разрешить Дельте использовать эту заметку в разговоре?'))return;
          await run(()=>api('PUT','/'+encodeURIComponent(note.id)+(note.hidden?'/show':'/hide')));
        });
        actions.append(visibility,remove);row.append(title,meta,text,basis,reference,actions);box.append(row);
      }
    }catch(error){$('delta-notes-status').textContent=error.message;}
    finally{busy=false;for(const button of root.querySelectorAll('button'))button.disabled=!initData;}
  };
  $('tab-memory').addEventListener('click',()=>run(()=>api('GET')));
  $('delta-notes-refresh').addEventListener('click',()=>run(()=>api('GET')));
  $('delta-notes-clear').addEventListener('click',async()=>{if(!busy&&await ask('Удалить все заметки Дельты для этого разговора? Шкатулка и журнал чтения останутся.'))await run(()=>api('DELETE'));});
})();
