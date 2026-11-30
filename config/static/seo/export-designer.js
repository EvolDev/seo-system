(function () {
  "use strict";
  if (window.seoExportDesigner) return;
  window.seoExportDesigner = true;
  const mounted = new WeakSet();
  function init() {
    const root = document.getElementById("seo-export-designer");
    if (!root || mounted.has(root)) return;
    mounted.add(root);
    const listeners = new AbortController();
    const listen = (node, type, callback) => node.addEventListener(type, callback, {signal:listeners.signal});
'use strict';
const bootstrap=JSON.parse(root.querySelector('#export-bootstrap').textContent);
const data={mapping:bootstrap.fields};
const $=id=>root.querySelector("#"+CSS.escape(id)),esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const local=c=>({title:'Моя выгрузка',cols:structuredClone(c.columns),delimiter:c.delimiter,decimal:c.decimal,currency_from:c.currency_from||'',currency_to:c.currency_to||'',price_source:c.price_source||'working'});
const initial=()=>local(bootstrap.initial);
let state=local(bootstrap.config),profiles=bootstrap.profiles,toastTimer,activeTab='columns';
let drag=null,expandedPlaceholder=null,preview=null,examples={},selectedProfile=null,deletedProfile=null,draftTimer,previewTimer,requestNumber=0,previewController=null;
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
// Валюта сумм: пусто — «как в размещении» / «не пересчитывать».
const currencyOptions=first=>`<option value="">${first}</option>`+bootstrap.currencies.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('');
$('currency-from').innerHTML=currencyOptions('Как в размещении');$('currency-to').innerHTML=currencyOptions('Не пересчитывать');
function currencyHelp(){const from=state.currency_from,to=state.currency_to;const source=from?`все суммы «Итог цены» считаются в ${from}`:'«Итог цена» — в валюте своего размещения';return to?`${source}; «Итог цена» и цены публикации, анонса и написания — в ${to} по последнему курсу ЕЦБ.`:`${source}; без пересчёта.`}
// Чьи цены публикации, анонса и написания (ADR-083). Шаблон без выбора — рабочая цена, как было.
function priceHelp(){return state.price_source==='deal'?'Как в списке «Размещений»: цена продавца, через которого взято размещение. Нет у него цены — пусто.':'Сегодняшняя рабочая цена площадки — бывает у другого продавца, чем размещение.'}
function notify(t){$('toast').textContent=t;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,6000)}
function config(){return {version:1,mode:'custom',order:'current',columns:state.cols,delimiter:state.delimiter||';',decimal:state.decimal||'.',currency_from:state.currency_from||'',currency_to:state.currency_to||'',price_source:state.price_source||'working'}}
function formData(action,extra={}){const f=new FormData();f.set('csrfmiddlewaretoken',$('csrf-form').querySelector('input').value);f.set('action',action);f.set('payload',JSON.stringify({config:config(),...extra}));bootstrap.ids.forEach(id=>f.append('ids',id));f.set('select_across',bootstrap.select_across);return f}
async function api(action,extra={},body=null,signal=null){const response=await fetch(location.href,{method:'POST',body:body||formData(action,extra),signal,credentials:'same-origin'});if(!response.ok){let message='Не удалось выполнить запрос.';try{message=(await response.json()).error||message}catch{}throw Error(message)}return response}
function persist(){clearTimeout(draftTimer);draftTimer=setTimeout(()=>api('draft').catch(e=>notify('Настройки не сохранены: '+e.message)),650)}
function value(col){if(col.source==='constant')return col.constant;if(col.source==='blank')return '';return examples[col.source]||''}
function letter(n){let s='';for(n++;n;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s}
function outputCols(){return state.cols.filter(c=>c.enabled)}
function sourceOptions(col){let opts=[['unmapped','Выбрать поле…'],['blank','Пустая ячейка'],['constant','Моё постоянное значение'],...data.mapping.map(m=>[m.key,m.label,m.header])];return opts.map(([k,label,header])=>`<option value="${esc(k)}"${header?` data-search="${esc(header)}"`:''} ${k===col.source?'selected':''}>${esc(label)}</option>`).join('')}
function description(col){if(col.source==='blank')return 'Ячейка будет пустой.';if(col.source==='constant')return 'Одинаковое значение во всех строках.';const field=data.mapping.find(m=>m.key===col.source);return field?.notes?.[state.price_source]||field?.note||'Источник требует сопоставления.'}
function renderColumns(){
 const search=$('search').value.toLocaleLowerCase().trim(),compact=outputCols();let visible=0;
 $('columns').innerHTML=state.cols.map((col,i)=>{
  const meta=data.mapping.find(m=>m.key===col.source);
  if(search&&!`${col.header} ${meta?.label||''} ${meta?.group||''}`.toLocaleLowerCase().includes(search))return '';
  visible++;const position=compact.indexOf(col),example=value(col)||'пусто';
  return `<tr data-id="${esc(col.id)}" class="${!col.enabled?'kept':''}">
   <td class="grip-cell"><button class="drag-handle" data-action="drag" aria-label="Перетащить ${esc(col.header||letter(i))}" title="Перетащить; с клавиатуры — Alt + ↑ / ↓">⠿</button></td>
   <td><input type="checkbox" data-action="enabled" aria-label="Включить ${esc(col.header||'колонку '+letter(i))}" ${col.enabled?'checked':''}></td>
   <td class="letter">${position<0?'—':letter(position)}</td>
   <td><input type="text" data-action="header" aria-label="Заголовок ${letter(i)}" value="${esc(col.header)}" placeholder="Пустой заголовок"><small class="field-group">${meta?.group?esc(meta.group):'Пользовательский источник'}</small></td>
   <td><div class="source-control"><select data-action="source" data-search="Найти поле: трафик, US Traff…" aria-label="Источник ${letter(i)}" title="${esc(meta?.label||description(col))}" ${!col.enabled?'disabled':''}>${sourceOptions(col)}</select><button class="info-button" data-action="info" aria-label="Описание ${esc(col.header||letter(i))}" title="Описание поля" aria-expanded="false" aria-controls="description-${i}">ⓘ</button></div>${col.source==='constant'?`<input class="customvalue" type="text" data-action="constant" aria-label="Постоянное значение ${letter(i)}" value="${esc(col.constant)}" ${!col.enabled?'disabled':''}>`:''}<small class="field-description" id="description-${i}">${esc(description(col))}</small></td>
   <td class="sample-cell"><span class="sample-value" title="${esc(example)}">${esc(example)}</span></td>
   <td><button type="button" class="seo-btn quiet-action" data-action="remove" aria-label="Удалить колонку ${letter(i)}">Удалить</button></td>
  </tr>`;
 }).join('');$('noresults').hidden=visible!==0;$('noresults').textContent=state.cols.length?'Таких полей нет. Измени запрос.':'Добавьте первую колонку или прочитайте файл-образец.';updateOrderControls();
// Список полей длинный — выбор с поиском по названию и заголовку (seo/picker.js).
if(window.seoPicker)window.seoPicker.init($('columns'))
}
function renderPreview(){const headers=preview?.headers||outputCols().map(c=>c.header);$('preview').innerHTML=`<thead><tr><th class="rowid">Строка</th>${headers.map((h,i)=>`<th><span class="headletter">${letter(i)}</span>${esc(h)||'<span class="muted">пустой заголовок</span>'}</th>`).join('')}</tr></thead><tbody>${(preview?.rows||[]).map((row,i)=>`<tr><td class="rowid">${i+1}</td>${row.map(v=>`<td>${esc(v)||'<span class="muted">—</span>'}</td>`).join('')}</tr>`).join('')}</tbody>`;$('previewcount').textContent=preview?`${headers.length} колонок · показано ${preview.rows.length} из ${preview.count} строк`:'Нажми «Предпросмотр» для проверки';const count=outputCols().length;for(const id of ['copy-start','copy-end']){const old=$(id).value, wasLast=$(id).selectedIndex===$(id).options.length-1;$(id).innerHTML=Array.from({length:count},(_,i)=>`<option value="${i}">${letter(i)}</option>`).join('');$(id).value=id==='copy-end'&&wasLast?String(count-1):old&&Number(old)<count?old:id==='copy-end'?String(count-1):'0'}}
async function refreshPreview(){
 clearTimeout(previewTimer);
 const number=++requestNumber;
 previewController?.abort();
 const enabled=outputCols();
 const missing=enabled.find(c=>c.source==='unmapped');
 if(!enabled.length || missing){
   $('server-status').textContent=missing
     ? `Выберите источник для колонки ${letter(enabled.indexOf(missing))} «${missing.header||'без заголовка'}».`
     : 'Добавьте колонку, включите существующую или прочитайте образец.';
   $('server-status').classList.remove('ready');
   return false;
 }
 previewController=new AbortController();
 try{
   const result=await (await api('preview',{},null,previewController.signal)).json();
   if(number!==requestNumber)return false;
   preview=result;
   examples=result.examples;
   $('example-domain').textContent='Пример · '+(result.domain||'нет строк');
   if(!drag)renderColumns();
   renderPreview();
   $('server-status').textContent=`Готово: ${result.count} строк, ${result.headers.length} колонок.`+
     (result.missing_prices?` У ${result.missing_prices} размещений нет цены их продавца.`:'');
   $('server-status').classList.add('ready');
   $('summary').textContent=`${result.headers.length} колонок · ${result.count} строк`;
   $('snapshot').textContent='Данные проверены '+new Date().toLocaleTimeString('ru-RU');
   return true;
 }catch(e){
   if(e.name==='AbortError'||number!==requestNumber)return false;
   preview=null;
   $('server-status').textContent=e.message;
   $('server-status').classList.remove('ready');
   return false;
 }
}
function renderPresets(){const total=bootstrap.initial.columns.length,defs=[['template','Как в моей таблице',`${total} колонок · порядок A:${letter(total-1)}`],['anchors','Анкоры и ссылки','Домен + две пары ссылок'],['metrics','Метрики площадок','Домен, трафик, DR, ключи']];$('presets').innerHTML=defs.map(([id,title,note])=>`<button class="seo-btn preset ${state.title===title||id==='template'&&state.title==='Как в твоей таблице'?'active':''}" data-preset="${id}"><b>${title}</b><small>${note}</small></button>`).join('');$('saved-section').hidden=profiles.length===0;$('savedlist').innerHTML=profiles.map((p,i)=>`<button class="seo-btn preset ${state.title===p.name?'active':''}" data-saved="${i}"><b>${esc(p.name)}</b><small>Личный вариант · ${p.config.columns.filter(c=>c.enabled).length} колонок</small></button>`).join('')}
function render(){$('csv-separator').value=state.delimiter||';';$('csv-decimal').value=state.decimal||'.';$('currency-from').value=state.currency_from||'';$('currency-to').value=state.currency_to||'';$('currencyhelp').textContent=currencyHelp();root.querySelectorAll('[name=price-source]').forEach(r=>{r.checked=r.value===state.price_source});$('pricehelp').textContent=priceHelp();$('profiletitle').textContent=state.title;$('summary').textContent=`${outputCols().length} колонок · обновление предпросмотра`;$('colcount').textContent=outputCols().length;$('snapshot').textContent='Текущий отбор · '+bootstrap.count+' размещений';const empty=!outputCols().length;for(const id of ['download','download-xlsx','copy','replace-profile'])$(id).disabled=empty;$('saveform').querySelector('button').disabled=empty;$('addcol').disabled=state.cols.length>=bootstrap.max_columns;$('scope-count').textContent=bootstrap.count+' размещений';$('replace-profile').hidden=!selectedProfile;$('delete-profile').hidden=!selectedProfile;$('restore-profile').hidden=!deletedProfile;renderColumns();renderPreview();renderPresets()}
function changed(){++importRequest;++requestNumber;previewController?.abort();preview=null;persist();render();clearTimeout(previewTimer);previewTimer=setTimeout(refreshPreview,350)}
function activate(name){if(drag)finishDrag(false);activeTab=name;if(name==='preview')refreshPreview();root.querySelectorAll('[data-tab]').forEach(b=>{const selected=b.dataset.tab===name;b.setAttribute('aria-selected',selected);b.tabIndex=selected?0:-1;$('panel-'+b.dataset.tab).hidden=!selected})}
root.querySelectorAll('[data-tab]').forEach(b=>{b.addEventListener('click',()=>activate(b.dataset.tab));b.addEventListener('keydown',e=>{const names=['columns','preview'];if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const index=e.key==='Home'?0:e.key==='End'?names.length-1:(names.indexOf(activeTab)+1)%names.length;activate(names[index]);$('tab-'+names[index]).focus()})});
$('columns').addEventListener('change',e=>{const el=e.target,row=el.closest('tr'),col=state.cols.find(c=>c.id===row?.dataset.id);if(!col)return;if(el.dataset.action==='enabled')col.enabled=el.checked;else if(['header','source','constant'].includes(el.dataset.action))col[el.dataset.action]=el.value;changed()});
$('columns').addEventListener('click',e=>{const b=e.target.closest('[data-action=info]');const remove=e.target.closest('[data-action=remove]');
 if(remove){state.cols=state.cols.filter(c=>c.id!==remove.closest('tr').dataset.id);changed();return}
 if(!b)return;const row=b.closest('tr'),open=row.classList.toggle('show-description');b.setAttribute('aria-expanded',open)});
$('search').addEventListener('input',()=>{if(drag)finishDrag(false);renderColumns()});
$('csv-separator').addEventListener('change',()=>{state.delimiter=$('csv-separator').value;changed()});
$('csv-decimal').addEventListener('change',()=>{state.decimal=$('csv-decimal').value;changed()});
$('currency-from').addEventListener('change',()=>{state.currency_from=$('currency-from').value;changed()});
$('currency-to').addEventListener('change',()=>{state.currency_to=$('currency-to').value;changed()});
root.querySelectorAll('[name=price-source]').forEach(r=>r.addEventListener('change',()=>{if(r.checked){state.price_source=r.value;changed()}}));
$('addcol').addEventListener('click',()=>{state.cols.push({id:'custom-'+Date.now(),index:null,header:'Моя колонка',source:'constant',constant:'',enabled:true});$('search').value='';changed();$('columns').lastElementChild.scrollIntoView({block:'nearest'});$('columns').lastElementChild.querySelector('input[type=text]').focus()});
function loadPreset(id){clearSample();$('presetname').value='';selectedProfile=null;state=initial();if(id!=='template'){state.title=id==='anchors'?'Анкоры и ссылки':'Метрики площадок';const keys=id==='anchors'?['target','links.1.anchor','links.1.url','links.2.anchor','links.2.url']:['target','traffic','top_geo','top_geo_traffic','region_traffic','region','dr','keywords'];state.cols.forEach(c=>c.enabled=keys.includes(c.source))}$('search').value='';changed()}
$('presets').addEventListener('click',e=>{const b=e.target.closest('[data-preset]');if(b)loadPreset(b.dataset.preset)});
async function saveProfile(replace=false){const name=replace?$('presetname').value.trim()||selectedProfile?.name:$('presetname').value.trim();try{const response=await api('save',{name,...(replace?{id:selectedProfile.id,revision:selectedProfile.revision}:{})}),result=await response.json();profiles=result.profiles;selectedProfile=profiles.find(p=>p.id===result.id);state.title=selectedProfile.name;render();notify('Шаблон сохранён')}catch(e){notify(e.message)}}
$('saveform').addEventListener('submit',e=>{e.preventDefault();saveProfile()});
$('replace-profile').addEventListener('click',()=>saveProfile(true));
$('savedlist').addEventListener('click',e=>{const b=e.target.closest('[data-saved]');if(!b)return;clearSample();selectedProfile=profiles[Number(b.dataset.saved)];state=local(selectedProfile.config);state.title=selectedProfile.name;$('presetname').value=selectedProfile.name;$('search').value='';changed()});
$('delete-profile').addEventListener('click',async()=>{try{const r=await (await api('delete',{id:selectedProfile.id,revision:selectedProfile.revision})).json();deletedProfile={id:r.id,revision:r.revision};profiles=r.profiles;selectedProfile=null;render();notify('Шаблон удалён. Можно отменить.')}catch(e){notify(e.message)}});
$('restore-profile').addEventListener('click',async()=>{try{const r=await (await api('restore',deletedProfile)).json();profiles=r.profiles;deletedProfile=null;render();notify('Шаблон восстановлен')}catch(e){notify(e.message)}});
let importRequest=0, beforeImport=null;
function setSheets(names,index=0){
 const select=$('sheet-select');
 select.replaceChildren(...names.map((name,i)=>new Option(name,String(i))));
 select.selectedIndex=index;
 $('sheet-field').hidden=names.length<2;
}
function clearSample(){
 ++importRequest;
 beforeImport=null;
 $('undo-import').hidden=true;
 $('importform').reset();
 setSheets([]);
}
$('samplefile').addEventListener('change',()=>{++importRequest;setSheets([])});
for(const id of ['header-row','sheet-select']){
 $(id).addEventListener('change',()=>{++importRequest});
}
$('undo-import').addEventListener('click',()=>{
 if(!beforeImport)return;
 state=beforeImport.state;
 selectedProfile=beforeImport.profile;
 $('presetname').value=beforeImport.name;
 clearSample();
 $('search').value='';
 changed();
 notify('Настройки до загрузки восстановлены');
});
$('new-profile').addEventListener('click',()=>{
 clearSample();
 state=initial();
 state.title='Новый шаблон';
 state.cols=[];
 selectedProfile=null;
 $('presetname').value='';
 $('search').value='';
 activate('columns');
 changed();
 $('presetname').focus();
});
$('importform').addEventListener('submit',async e=>{
 e.preventDefault();
 const file=$('samplefile').files[0];
 if(!file){notify('Выбери CSV или XLSX.');return}
 const number=++importRequest, sheet=Number($('sheet-select').value||0);
 const f=formData('import');
 f.set('file',file);
 f.set('header_row',$('header-row').value);
 f.set('sheet',String(sheet));
 try{
   const response=await fetch(location.href,{method:'POST',body:f,credentials:'same-origin'});
   const result=await response.json();
   if(number!==importRequest)return;
   if(result.sheets)setSheets(result.sheets,sheet);
   if(!response.ok)throw Error(result.error||'Не удалось прочитать образец.');
   beforeImport={state:structuredClone(state),profile:selectedProfile,name:$('presetname').value};
   state.cols=local(result.config).cols;
   if(result.delimiter)state.delimiter=result.delimiter;
   $('undo-import').hidden=false;
   $('copy-start').replaceChildren();
   $('copy-end').replaceChildren();
   if(!selectedProfile){
     state.title=result.name;
     if(!$('presetname').value.trim())$('presetname').value=result.name.replace(/\.[^.]+$/,'').slice(0,70);
   }
   $('search').value='';
   activate('columns');
   changed();
   notify(`Колонки заменены по образцу · ${state.cols.length}. Можно отменить загрузку.`);
 }catch(error){if(number===importRequest)notify(error.message)}
});
root.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',()=>$(b.dataset.close).close()));
function safeCell(v){let s=String(v??'');if(/^[\s\u0000-\u001f]*[=+@-]/.test(s)&&!/^[-+]?\d+(\.\d+)?$/.test(s.trim()))s="'"+s;return s}
function separated(rows,sep){return rows.map(r=>r.map(v=>/["\r\n\t]/.test(v)||v.includes(sep)?'"'+v.replaceAll('"','""')+'"':v).join(sep)).join('\r\n')+'\r\n'}
for(const button of [$('download'),$('download-xlsx')])button.addEventListener('click',async()=>{button.disabled=true;try{if(!await refreshPreview()){activate('columns');return}const response=await api('download',{format:button.dataset.format,digest:preview.digest}),blob=await response.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='Размещения.'+button.dataset.format;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)}catch(e){notify(e.message)}finally{button.disabled=false}});
$('copy').addEventListener('click',async()=>{try{if(!await refreshPreview()){activate('columns');return}const start=Number($('copy-start').value),stop=Number($('copy-end').value)+1,result=await (await api('copy',{start,stop,digest:preview.digest})).json();const rows=result.rows,tsv=separated(rows,'\t');try{if(!navigator.clipboard)throw Error('clipboard');if(window.ClipboardItem&&navigator.clipboard.write){const html='<table>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+esc(v).replaceAll('\n','<br>')+'</td>').join('')+'</tr>').join('')+'</table>';await navigator.clipboard.write([new ClipboardItem({'text/plain':new Blob([tsv],{type:'text/plain'}),'text/html':new Blob([html],{type:'text/html'})})])}else await navigator.clipboard.writeText(tsv);notify(`Скопировано ${result.count} строк · ${letter(start)}:${letter(stop-1)} без заголовков`)}catch{$('copytext').value=tsv;$('copydialog').showModal();$('copytext').select()}}catch(e){notify(e.message)}});
function updateOrderControls(){$('order-help').textContent=$('search').value.trim()?'Перетаскивай найденные строки за ⠿. Скрытые поиском поля остаются на своих местах.':'Тяни за ⠿ слева, чтобы изменить порядок. Esc — отменить перенос.'}
function applyVisibleOrder(ids){const visible=new Set(ids),byId=new Map(state.cols.map(c=>[c.id,c]));let next=0;state.cols=state.cols.map(c=>visible.has(c.id)?byId.get(ids[next++]):c)}
function positions(){return new Map([...$('columns').children].map(r=>[r.dataset.id,r.getBoundingClientRect().top]))}
function animateRows(before){if(reducedMotion.matches)return;for(const row of $('columns').children){if(row.classList.contains('drag-placeholder'))continue;const dy=(before.get(row.dataset.id)??row.getBoundingClientRect().top)-row.getBoundingClientRect().top;row.getAnimations().forEach(a=>a.cancel());if(Math.abs(dy)>.5)row.animate([{transform:`translateY(${dy}px)`},{transform:'translateY(0)'}],{duration:190,easing:'cubic-bezier(.2,.75,.3,1)'})}}
function moveColumn(id,delta){const ids=[...$('columns').children].map(r=>r.dataset.id),i=ids.indexOf(id),j=i+delta;if(i<0||j<0||j>=ids.length)return;const before=positions();[ids[i],ids[j]]=[ids[j],ids[i]];applyVisibleOrder(ids);changed();animateRows(before);const row=[...$('columns').children].find(r=>r.dataset.id===id);row?.querySelector('.drag-handle')?.focus({preventScroll:true});$('order-status').textContent='Порядок колонок изменён'}
$('compact-rows').addEventListener('change',()=>{const compact=$('compact-rows').checked;$('panel-columns').classList.toggle('compact',compact);try{localStorage.setItem('seo-export-density',compact?'compact':'comfortable')}catch{}});
try{const compact=localStorage.getItem('seo-export-density')!=='comfortable';$('compact-rows').checked=compact;$('panel-columns').classList.toggle('compact',compact)}catch{}
$('expand-columns').addEventListener('click',()=>{if($('columns-dialog').open){$('columns-dialog').close();return}expandedPlaceholder=document.createComment('column workspace');$('panel-columns').before(expandedPlaceholder);$('columns-dialog').append($('panel-columns'));document.body.classList.add('columns-expanded');$('expand-columns').textContent='↙ Свернуть';$('expand-columns').setAttribute('aria-expanded','true');$('expand-columns').title='Вернуть обычный размер';$('columns-dialog').showModal();$('expand-columns').focus({preventScroll:true})});
$('columns-dialog').addEventListener('close',()=>{if(drag)finishDrag(false);expandedPlaceholder?.replaceWith($('panel-columns'));expandedPlaceholder=null;document.body.classList.remove('columns-expanded');$('expand-columns').textContent='⛶ Развернуть';$('expand-columns').setAttribute('aria-expanded','false');$('expand-columns').title='Развернуть список колонок';$('expand-columns').focus({preventScroll:true})});
$('columns-dialog').addEventListener('cancel',e=>{if(drag){e.preventDefault();finishDrag(false)}});
$('columns').addEventListener('keydown',e=>{const handle=e.target.closest('[data-action=drag]');if(!handle||!e.altKey||!['ArrowUp','ArrowDown'].includes(e.key))return;e.preventDefault();moveColumn(handle.closest('tr').dataset.id,e.key==='ArrowUp'?-1:1)});
$('columns').addEventListener('pointerdown',e=>{const handle=e.target.closest('[data-action=drag]');if(!handle||e.button!==0||drag)return;e.preventDefault();const row=handle.closest('tr');drag={pointer:e.pointerId,handle,row,startY:e.clientY,y:e.clientY,startX:e.clientX,started:false,frame:0};handle.setPointerCapture(e.pointerId)});
function startDrag(){const d=drag,rect=d.row.getBoundingClientRect();d.started=true;d.offset=d.startY-rect.top;d.left=rect.left;d.width=rect.width;d.height=rect.height;const ghost=document.createElement('div');ghost.className='drag-ghost'+($('panel-columns').classList.contains('compact')?' compact':'');ghost.setAttribute('aria-hidden','true');ghost.style.cssText=`left:${rect.left}px;top:0;width:${rect.width}px;height:${rect.height}px`;const table=document.createElement('table');table.className='coltable';table.style.minWidth='0';const body=document.createElement('tbody'),clone=d.row.cloneNode(true);clone.removeAttribute('data-id');clone.querySelectorAll('[id]').forEach(n=>n.removeAttribute('id'));[...clone.cells].forEach((c,i)=>c.style.width=d.row.cells[i].getBoundingClientRect().width+'px');clone.querySelectorAll('input,select,button').forEach(n=>{n.tabIndex=-1});body.append(clone);table.append(body);ghost.append(table);($('columns-dialog').open?$('columns-dialog'):root).append(ghost);d.ghost=ghost;d.row.classList.add('drag-placeholder');document.body.classList.add('dragging');$('columns-dialog').classList.add('dragging');dragTick()}
function dragTick(){if(!drag?.started)return;const d=drag,scroller=$('column-scroll'),rect=scroller.getBoundingClientRect(),top=rect.top+scroller.querySelector('thead').offsetHeight,bottom=Math.min(rect.bottom,innerHeight-12);d.ghost.style.transform=`translateY(${d.y-d.offset}px)`;let speed=0;if(d.y<top+52)speed=-Math.min(16,(top+52-d.y)*.25);else if(d.y>bottom-52)speed=Math.min(16,(d.y-bottom+52)*.25);scroller.scrollTop+=speed;
 const siblings=[...$('columns').children].filter(r=>r!==d.row);const contentY=d.y-rect.top+scroller.scrollTop;const next=siblings.find(r=>contentY<r.offsetTop+r.offsetHeight/2);if(d.row.nextElementSibling!==(next||null)){const before=positions();$('columns').insertBefore(d.row,next||null);animateRows(before)}d.frame=requestAnimationFrame(dragTick)}
listen(document,'pointermove',e=>{if(!drag||e.pointerId!==drag.pointer)return;drag.y=e.clientY;if(!drag.started&&Math.hypot(e.clientY-drag.startY,e.clientX-drag.startX)>5)startDrag()});
function finishDrag(commit){const d=drag;if(!d)return;drag=null;cancelAnimationFrame(d.frame);if(d.handle.hasPointerCapture(d.pointer))d.handle.releasePointerCapture(d.pointer);document.body.classList.remove('dragging');$('columns-dialog').classList.remove('dragging');d.row.classList.remove('drag-placeholder');if(!d.started)return;if(commit){const ids=[...$('columns').children].map(r=>r.dataset.id);applyVisibleOrder(ids);persist()}const end=d.row.getBoundingClientRect();if(d.ghost){if(commit&&!reducedMotion.matches){d.ghost.animate([{transform:d.ghost.style.transform},{transform:`translateY(${end.top}px)`,opacity:0}],{duration:150,easing:'ease-out'}).finished.then(()=>d.ghost.remove(),()=>d.ghost.remove())}else d.ghost.remove()}changed();const row=[...$('columns').children].find(r=>r.dataset.id===d.row.dataset.id);row?.querySelector('.drag-handle')?.focus({preventScroll:true});if(commit){row?.classList.add('drag-landing');$('order-status').textContent=`Колонка перемещена. Новый порядок отражён в предпросмотре и выгрузке.`}else $('order-status').textContent='Перетаскивание отменено'}
listen(document,'pointerup',e=>{if(drag?.pointer===e.pointerId)finishDrag(true)});
listen(document,'pointercancel',e=>{if(drag?.pointer===e.pointerId)finishDrag(false)});
listen(document,'keydown',e=>{if(e.key==='Escape'&&drag){e.preventDefault();finishDrag(false)}});
listen(window,'blur',()=>{if(drag)finishDrag(false)});
listen(window,'resize',()=>{if(drag)finishDrag(false)});

render();refreshPreview();

    document.addEventListener("seo:unload", () => {
      if (drag) finishDrag(false);
      if ($("columns-dialog").open) $("columns-dialog").close();
      clearTimeout(draftTimer); clearTimeout(previewTimer); clearTimeout(toastTimer);
      ++importRequest; previewController?.abort(); listeners.abort(); mounted.delete(root);
      document.body.classList.remove("columns-expanded", "dragging");
    }, {once:true});
  }
  document.addEventListener("seo:load", init);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, {once:true});
  else init();
})();
